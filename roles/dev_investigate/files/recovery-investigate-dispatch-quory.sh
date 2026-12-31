#!/bin/bash
# recovery-investigate-dispatch-quory.sh — deployed on quory
# Called via SSH forced command from dev-investigate@quory (R13c, Claude
# Code's read-only investigation key). This script is the sole authorization
# boundary (I-7 in the catalog below) — dev-investigate has no sudo and no
# other entry point, so nothing upstream of this script is a security
# control.
#
# Contract source: docs/ai/reviews/dev_prod_boundary/2026-08-03_008_phase3_check_catalog.md
# §1 (class Q, 20 checks: Q1-Q4 bundle/investigation, Q5-Q7 reports, Q-C
# common system (8), Q8-Q12 quory-specific) plus §6 (D6, 4 checks: X1
# acl-status is Q-only; X2/X3/X4 users/unit-files/forced-command-keys are
# shared with classes G/P) plus §7 (D7, 1 check: journal-ssh) — 25 total.
# §8 (D8) changed journal-unit's operands but added no check. §10 adds
# pkg-list and schedule-list, and §11 adds kernel-status / kmod-list under
# the requirements below. Do not add checks beyond those tables without
# Yoshinobu's approval.
#
# Operator Request Channel MVP (2026-08-08) added 4 more checks — contract:
# docs/ai/reviews/operator_request_channel/2026-08-08_001_requirement.md §5.2,
# plan: docs/ai/reviews/operator_request_channel/2026-08-08_002_plan.md §4.
# operator-request-submit / operator-outbound-list / operator-message-get /
# operator-request-status all `exec` into the fixed path
# /usr/local/libexec/operator-request-channel/oprc-receive (deployed by
# roles/operator_request_channel, not this role) — this dispatcher never
# reads or writes the channel's spool itself, and channel-specific
# processing (DLP, schema, request storage) lives entirely in oprc-receive
# and the oprc/ library it imports, not here. Total is now 31. None of the
# original 25 arms, their arity checks, or their denial text changed by one
# character to make room for these. §11 adds two checks, so the total is now
# 33. §12 adds help and apt-policy (total 35) and appends the IPv6 state to
# network.
#
# 2026-08-25 (docs/ai/reviews/investigate_acl_observation/
# 2026-08-25_001_requirement.md): acl-status's fixed name->path table grew
# from 4 entries to 6 (incident-inspect-root / incident-inspect-context
# added). This is a new item in an existing arm's enum, not a new arm — the
# total check count above (29) is unchanged, and none of the other 28 arms'
# arity checks or denial text changed by one character to make room for it.
#
# All checks are read-only (I-1): no pvesh create/set/delete, no systemctl
# start/stop/restart/enable, no qm start/stop, no redirection, no tee/rm/mv/cp.
# SSH_ORIGINAL_COMMAND is never eval'd or otherwise shell-reinterpreted (I-2,
# same AR-048/AR-088 discipline as recovery-investigate-dispatch.sh). Checks
# that read a specific file resolve it through a fixed name/enum table here,
# or hand the raw (already-validated) operand to a helper that re-validates
# and holds its own fixed BASE (incident-bundle-helper /
# recovery-reports-helper) — this script never concatenates operand text
# into a path itself (I-3).
set -euo pipefail

cmd="${SSH_ORIGINAL_COMMAND:-}"

if [[ "$cmd" == *$'\n'* || "$cmd" == *$'\r'* ]]; then
  echo "denied: command contains a line break" >&2
  exit 1
fi

# Fixed arity: at most 3 declared operands anywhere in the table below
# (report-show's playbook/target/file form is the widest). `read` captures
# any 4th+ token into `extra`, so it is rejected before dispatch (I-4).
read -r check p1 p2 p3 extra <<<"$cmd"
if [[ -n "$extra" ]]; then
  echo "denied: too many parameters for '${check:-unknown}'" >&2
  exit 1
fi

deny_count() {
  echo "denied: invalid parameter count for '$check'" >&2
  exit 1
}

deny_invalid() {
  local param_name="$1"
  echo "denied: invalid ${param_name} for ${check}" >&2
  exit 1
}

kernel_status() (
  # This is a subshell so enabling nullglob cannot affect later dispatch arms.
  # An unmatched glob (including an unreadable /boot directory) would make
  # the installed-kernel list ambiguous, so fail rather than reporting a
  # misleading success. The required observation is each file name, not its
  # contents; image files are commonly root-readable only.
  shopt -s nullglob
  local -a images=(/boot/vmlinuz-*)
  local image

  if [[ -z "${images[0]:-}" ]]; then
    echo "error: no installed kernel images found under /boot" >&2
    return 1
  fi
  printf 'running-kernel: %s\n' "$(uname -r)"
  for image in "${images[@]}"; do
    printf 'installed-kernel-image: %s\n' "${image##*/}"
  done
  if [[ -e /run/reboot-required ]]; then
    printf '%s\n' 'reboot-required: yes'
    if [[ -e /run/reboot-required.pkgs ]]; then
      if [[ ! -r /run/reboot-required.pkgs ]]; then
        echo 'error: reboot-required package list is not readable' >&2
        return 1
      fi
      printf '%s\n' 'reboot-required-packages:'
      cat /run/reboot-required.pkgs
    else
      printf '%s\n' 'reboot-required-packages: (not present)'
    fi
  else
    printf '%s\n' 'reboot-required: no'
  fi
)

# --- Shared validation constants (kept identical to the helpers they front,
# so a rejection here and a rejection inside the helper agree) ---
BUNDLE_ID_RE='^semaphore-[0-9]{1,9}$'
NAME_RE='^[a-zA-Z0-9_-]+$'
# See recovery-reports-helper's own comment: '+' is needed for JST timestamp
# names (20260803_053711+0900.json); '.' is deliberately NOT added so ".."
# stays structurally unspellable.
FILE_RE='^[a-zA-Z0-9_+-]+\.json$'
PKG_PATTERN_RE='^[A-Za-z0-9._+*-]{1,64}$'
APT_PACKAGE_RE='^[a-z0-9][a-z0-9+.-]{0,63}$'
# Operator Request Channel request_id / cursor (plan §2.5/§2.6). Kept
# identical to oprc/ids.py's REQUEST_ID_RE, which re-validates
# independently (same multilayer discipline as BUNDLE_ID_RE above). "." and
# "/" are structurally unspellable in this pattern, so no operand accepted
# here can encode a path.
OPRC_REQUEST_ID_RE='^req-[0-9]{8}T[0-9]{6}\+0900-[0-9a-f]{16}$'

# unit enum shared by status / journal-unit / unit-cat / deployed-hash's own
# self-entry. Fixed list only — never taken from an operand.
readonly VALID_UNITS=(
  recovery-probe.service
  recovery-probe-sandbox.service
  recovery-io.service
  homelab-incident-capture.service
  homelab-incident-capture.timer
  homelab-incident-investigate.service
  homelab-incident-investigate.timer
  semaphore.service
  ansible-cert-renew-quory.service
  ansible-cert-renew-quory.timer
  worktree-sync.service
  worktree-sync.timer
  ansible-authy-healthcheck.timer
  ansible-monitoring-healthcheck.timer
  ansible-proxmox-healthcheck.timer
  ansible-proxmox-hw-check.timer
  ansible-proxmox-patch-dryrun.timer
)

_is_valid_unit() {
  # An array + loop, not a multi-line `case` pattern: a `case` pattern list
  # split across lines with backslash-newline keeps each continued line's
  # leading whitespace as a literal character in the pattern (case patterns
  # are not word-split the way a `for ... in` list is), which would make
  # every entry after the first line silently unmatchable. See the implement
  # record for this file.
  local u="$1" valid
  for valid in "${VALID_UNITS[@]}"; do
    [[ "$u" == "$valid" ]] && return 0
  done
  return 1
}

ipv6_state() (
  # Catalog §12 (A1). States only: no address is printed. A failed route
  # lookup must not read as "absent", so it exits non-zero instead.
  shopt -s nullglob
  local -a flags=(/proc/sys/net/ipv6/conf/*/disable_ipv6)
  local flag name value routes

  if [[ -z "${flags[0]:-}" ]]; then
    if [[ -e /proc/sys/net/ipv6/conf ]]; then
      echo 'error: could not list the IPv6 settings' >&2
      return 1
    fi
    echo 'ipv6: not available in this kernel'
    return 0
  fi
  for flag in "${flags[@]}"; do
    name="${flag%/disable_ipv6}"
    value="$(cat "$flag")" || {
      echo 'error: could not read an IPv6 setting' >&2
      return 1
    }
    printf 'disable_ipv6 %s: %s\n' "${name##*/}" "$value"
  done
  routes="$(ip -6 route show default)" || {
    echo 'error: could not read the IPv6 default route' >&2
    return 1
  }
  if [[ -n "$routes" ]]; then
    echo 'ipv6-default-route: present'
  else
    echo 'ipv6-default-route: absent'
  fi
)

apt_policy() {
  # Catalog §12 (A2). apt-cache falls back to a regex search when no package
  # has this exact name, so only the first stanza headed "<package>:" (or
  # "<package>:<arch>:" for a foreign architecture) is read. Source URLs are
  # reduced to their host name: user info, port and path are never printed.
  # apt's own messages can quote a source URL with its credentials, so its
  # stderr is dropped and replaced by a fixed message.
  local package="$1" policy
  policy="$(LC_ALL=C apt-cache policy -- "$package" 2>/dev/null)" || {
    echo 'error: apt-cache policy failed' >&2
    return 1
  }
  LC_ALL=C awk -v package="$package" '
    function add_source(version, name) {
      if (index(", " sources[version] ", ", ", " name ", ") > 0) return
      sources[version] = sources[version] (sources[version] == "" ? "" : ", ") name
    }
    function shown(version) {
      return sources[version] == "" ? "(none)" : sources[version]
    }
    /^[^ ]/ {
      rest = substr($0, length(package) + 2)
      active = (! found && index($0, package ":") == 1 && rest ~ /^([a-z0-9-]+:)?$/)
      current = ""
      if (active) { found = 1; label = substr($0, 1, length($0) - 1) }
      next
    }
    ! active { next }
    $1 == "Installed:" { installed = $2; next }
    $1 == "Candidate:" { candidate = $2; next }
    /^ (\*\*\*|   ) [^ ]/ { current = ($1 == "***") ? $2 : $1; next }
    current != "" && $1 ~ /^-?[0-9]+$/ {
      if ($2 == "/var/lib/dpkg/status") next
      host = $2
      if (host !~ /^[a-z][a-z0-9+.-]*:\/\//) { add_source(current, "(not a network source)"); next }
      sub(/^[a-z][a-z0-9+.-]*:\/\//, "", host)
      sub(/\/.*$/, "", host)
      sub(/^.*@/, "", host)
      sub(/:[0-9]+$/, "", host)
      if (host !~ /^[A-Za-z0-9.-]+$/) host = "(not a network source)"
      add_source(current, host)
    }
    END {
      if (! found) {
        print "package: " package
        print "result: not known to apt on this host"
        exit 0
      }
      print "package: " label
      if (installed == "" || candidate == "") {
        print "error: unexpected apt-cache output" > "/dev/stderr"
        exit 1
      }
      print "installed: " installed
      print "installed-sources: " shown(installed)
      print "candidate: " candidate
      print "candidate-sources: " shown(candidate)
    }
  ' <<<"$policy"
}

show_help() {
  # Catalog §12 (A3): names and operands only. Keep in step with the case
  # statement below; the offline test compares the two.
  cat <<'HELP'
help
bundle-list
bundle-show <semaphore-N> <summary.json|semaphore-log.log|semaphore-hosts.log|semaphore-errors.log>
investigation-list
investigation-show <semaphore-N> <md|json>
report-playbooks
report-list <playbook> [target]
report-show <playbook> [target] <filename.json>
failed
disk
memory
load
network
ports
kernel-status
kmod-list
journal-system
dmesg
pkg-list [pattern]
apt-policy <package>
status
journal-unit <unit> <30m|1h|2h|6h|12h|24h> [lines 1-10000]
journal-ssh <30m|1h|2h|6h|12h|24h>
unit-cat <unit>
semaphore-query <recent-failed|running|task-errors|task-hosts|task-output|task-time|template-list|schedule-list> <n|id>
deployed-hash <recovery-probe|incident-capture-collector|incident-investigate|recovery-push-dispatch|reports-helper|bundle-helper|semaphore-query|worktree-sync|investigate-dispatch-quory>
acl-status <yoshi-home|semaphore-dir|semaphore-db|reports-root|incident-inspect-root|incident-inspect-context>
users
unit-files
forced-command-keys
operator-request-submit
operator-outbound-list [cursor]
operator-message-get <request-id>
operator-request-status <request-id>
HELP
  echo 'units:'
  printf '  %s\n' "${VALID_UNITS[@]}"
}

case "$check" in
  help)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    show_help
    ;;
  # --- Q-A: failure bundle reference (R14c) — delegates to
  # incident-bundle-helper, which holds its own fixed BASE and re-validates
  # independently (defense in depth; this dispatch does not trust its own
  # validation alone). bundle-grep is intentionally NOT present — excluded
  # from the initial release per the catalog. ---
  bundle-list)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    exec /usr/local/sbin/incident-bundle-helper list-bundles
    ;;
  bundle-show)
    [[ -n "$p1" && -n "$p2" && -z "$p3" ]] || deny_count
    [[ "$p1" =~ $BUNDLE_ID_RE ]] || deny_invalid id
    case "$p2" in
      summary.json|semaphore-log.log|semaphore-hosts.log|semaphore-errors.log) ;;
      *) deny_invalid file ;;
    esac
    exec /usr/local/sbin/incident-bundle-helper show-bundle "$p1" "$p2"
    ;;
  investigation-list)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    exec /usr/local/sbin/incident-bundle-helper list-investigations
    ;;
  investigation-show)
    [[ -n "$p1" && -n "$p2" && -z "$p3" ]] || deny_count
    [[ "$p1" =~ $BUNDLE_ID_RE ]] || deny_invalid id
    case "$p2" in
      md|json) ;;
      *) deny_invalid ext ;;
    esac
    exec /usr/local/sbin/incident-bundle-helper show-investigation "$p1" "$p2"
    ;;

  # --- Q-B: reports/ reference (R13b + deployed-artifact hashes) —
  # delegates to recovery-reports-helper, same defense-in-depth rationale as
  # above. ---
  report-playbooks)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    exec /usr/local/sbin/recovery-reports-helper list-playbooks
    ;;
  report-list)
    case "$p2" in
      '')
        [[ -n "$p1" && -z "$p3" ]] || deny_count
        [[ "$p1" =~ $NAME_RE ]] || deny_invalid playbook
        exec /usr/local/sbin/recovery-reports-helper list-reports "$p1"
        ;;
      *)
        [[ -n "$p1" && -n "$p2" && -z "$p3" ]] || deny_count
        [[ "$p1" =~ $NAME_RE ]] || deny_invalid playbook
        [[ "$p2" =~ $NAME_RE ]] || deny_invalid target
        exec /usr/local/sbin/recovery-reports-helper list-reports "$p1" "$p2"
        ;;
    esac
    ;;
  report-show)
    case "$p3" in
      '')
        [[ -n "$p1" && -n "$p2" ]] || deny_count
        [[ "$p1" =~ $NAME_RE ]] || deny_invalid playbook
        [[ "$p2" =~ $FILE_RE ]] || deny_invalid filename
        exec /usr/local/sbin/recovery-reports-helper show-report "$p1" "$p2"
        ;;
      *)
        [[ -n "$p1" && -n "$p2" && -n "$p3" ]] || deny_count
        [[ "$p1" =~ $NAME_RE ]] || deny_invalid playbook
        [[ "$p2" =~ $NAME_RE ]] || deny_invalid target
        [[ "$p3" =~ $FILE_RE ]] || deny_invalid filename
        exec /usr/local/sbin/recovery-reports-helper show-report "$p1" "$p2" "$p3"
        ;;
    esac
    ;;

  # --- Q-C: common system checks (9) — verbatim from
  # recovery-investigate-dispatch.sh.j2, unchanged content (R11: same
  # vocabulary across classes). Only the operand-count guard differs, since
  # this dispatch parses all commands through one fixed-arity `read` (I-4)
  # instead of matching the literal string per check. ---
  failed)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    systemctl --failed --no-pager
    ;;
  disk)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    df -h
    ;;
  memory)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    free -h
    echo "--- OOM (last 20 kernel messages) ---"
    journalctl -k -n 20 --no-pager | grep -i 'oom\|out of memory' || echo 'no OOM entries'
    ;;
  load)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    uptime
    ;;
  network)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    ip addr
    echo "---"
    ip route
    echo "---"
    resolvectl status 2>/dev/null || cat /etc/resolv.conf
    echo "---"
    ipv6_state
    ;;
  ports)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    ss -ltnup
    ;;
  kernel-status)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    kernel_status
    ;;
  kmod-list)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    awk '{ print $1 }' /proc/modules
    ;;
  journal-system)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    journalctl -p warning..err -n 50 --no-pager
    ;;
  dmesg)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    # journalctl -k reads the kernel ring buffer via journald, which
    # dev-investigate can read as a member of the systemd-journal group (no
    # sudo, no CAP_SYSLOG needed) — same rationale as
    # recovery-investigate-dispatch.sh.j2's dmesg arm.
    journalctl -k -n 50 --no-pager
    ;;
  pkg-list)
    [[ -z "$p2" && -z "$p3" ]] || deny_count
    if [[ -z "$p1" ]]; then
      dpkg-query -W -f='${binary:Package}\t${Version}\t${db:Status-Abbrev}\n'
    else
      [[ "$p1" =~ $PKG_PATTERN_RE ]] || deny_invalid pattern
      dpkg-query -W -f='${binary:Package}\t${Version}\t${db:Status-Abbrev}\n' -- "$p1" || {
        rc=$?
        [[ "$rc" -eq 1 ]] || exit "$rc"
      }
    fi
    ;;

  apt-policy)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    [[ "$p1" =~ $APT_PACKAGE_RE ]] || deny_invalid package
    apt_policy "$p1"
    ;;

  # --- Q-D: quory-specific (5) ---
  status)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    # Fixed list: the first 8 of the unit enum (recovery pipeline +
    # Semaphore). Never built from an operand.
    for unit in recovery-probe.service recovery-probe-sandbox.service recovery-io.service \
      homelab-incident-capture.service homelab-incident-capture.timer \
      homelab-incident-investigate.service homelab-incident-investigate.timer \
      semaphore.service; do
      echo "=== ${unit} ==="
      systemctl status "${unit}" --no-pager -l || true
    done
    ;;
  journal-unit)
    # p3 (lines) is optional (catalog §8, D8) — arity only requires p1/p2
    # here; the 4-operand case (a non-empty `extra`) is still rejected by the
    # fixed-arity `read` guard above, before this case statement runs.
    [[ -n "$p1" && -n "$p2" ]] || deny_count
    _is_valid_unit "$p1" || deny_invalid unit
    case "$p2" in
      30m) since_value="-30 min" ;;
      1h) since_value="-1 hours" ;;
      2h) since_value="-2 hours" ;;
      6h) since_value="-6 hours" ;;
      12h) since_value="-12 hours" ;;
      24h) since_value="-24 hours" ;;
      *) deny_invalid window ;;
    esac
    # Optional 3rd operand: number of lines (default 300, preserving prior
    # behavior). Range 1-10000: upper bound covers the noisiest 24h unit
    # observed (homelab-incident-investigate.service, ~3 lines/min * 1440min
    # = ~4320 lines/day) while keeping a single response bounded (see
    # docs/ai/reviews/dev_prod_boundary/2026-08-07_001_requirement.md §5).
    # `10#` forces base-10 arithmetic so a leading zero (e.g. "0300") is
    # never read as octal.
    if [[ -z "$p3" ]]; then
      lines_value=300
    else
      [[ "$p3" =~ ^[0-9]{1,5}$ ]] && (( 10#$p3 >= 1 && 10#$p3 <= 10000 )) || deny_invalid lines
      lines_value=$((10#$p3))
    fi
    journalctl -u "$p1" --since "$since_value" -n "$lines_value" --no-pager
    ;;
  # --- journal-ssh (catalog §7, D7, 2026-08-03) ---
  # Deliberately NOT an entry in the unit enum above. Three reasons:
  #   1. `sshd.service` on this host is an *alias*; the real unit is
  #      `ssh.service`. Asking for "sshd" and getting nothing back would look
  #      like "no SSH problems" when it means "wrong unit name".
  #   2. `ssh.socket` is enabled here, so per-connection sessions are logged
  #      under `sshd@<N>.service` instances, not under `ssh.service`. Querying
  #      only one of the three returns an empty result that proves nothing —
  #      the same trap `journal-system -p warning..err` already fell into.
  #   3. The unit enum is shared with `unit-cat`, and `systemctl cat 'sshd@*'`
  #      is not a thing. A glob cannot live in that enum.
  # All three unit selectors are literals in this file; the only operand is
  # the window, validated against the same fixed enum as journal-unit.
  journal-ssh)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    case "$p1" in
      30m) since_value="-30 min" ;;
      1h) since_value="-1 hours" ;;
      2h) since_value="-2 hours" ;;
      6h) since_value="-6 hours" ;;
      12h) since_value="-12 hours" ;;
      24h) since_value="-24 hours" ;;
      *) deny_invalid window ;;
    esac
    journalctl -u ssh.service -u ssh.socket -u 'sshd@*' \
      --since "$since_value" -n 300 --no-pager
    ;;
  unit-cat)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    _is_valid_unit "$p1" || deny_invalid unit
    systemctl cat "$p1"
    ;;
  semaphore-query)
    [[ -n "$p1" && -n "$p2" && -z "$p3" ]] || deny_count
    case "$p1" in
      recent-failed|running|task-errors|task-hosts|task-output|task-time|template-list|schedule-list) ;;
      *) deny_invalid query ;;
    esac
    [[ "$p2" =~ ^[0-9]+$ ]] || deny_invalid n
    exec /usr/local/bin/homelab-semaphore-query "$p1" "$p2"
    ;;
  deployed-hash)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    case "$p1" in
      recovery-probe) target_path=/usr/local/sbin/recovery-probe.py ;;
      incident-capture-collector) target_path=/usr/local/sbin/incident-capture-collector.py ;;
      incident-investigate) target_path=/usr/local/sbin/incident-investigate.py ;;
      recovery-push-dispatch) target_path=/usr/local/sbin/recovery-push-dispatch.sh ;;
      reports-helper) target_path=/usr/local/sbin/recovery-reports-helper ;;
      bundle-helper) target_path=/usr/local/sbin/incident-bundle-helper ;;
      semaphore-query) target_path=/usr/local/bin/homelab-semaphore-query ;;
      # Added 2026-08-03 (catalog §7). The timer's liveness is covered by the
      # daily drift check, but the script's *contents* are template-derived
      # and have no repo-side expected value (Tier 2) — this hash is the only
      # way to tell "the deployed copy changed" from "it did not".
      worktree-sync) target_path=/usr/local/sbin/worktree-sync.sh ;;
      investigate-dispatch-quory) target_path=/usr/local/sbin/recovery-investigate-dispatch-quory.sh ;;
      *) deny_invalid name ;;
    esac
    sha256sum -- "$target_path"
    ;;

  # --- §6 additions (D6, 2026-08-03): X1 is Q-only; X2-X4 are the same
  # contract on classes G/P (recovery-investigate-dispatch.sh.j2 /
  # recovery-investigate-dispatch-pve.sh.j2). No new write vocabulary here —
  # only getfacl / getent / systemctl list-unit-files / this identity's own
  # authorized_keys, all read. ---
  acl-status)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    # Fixed name->path table, never built from the operand (I-3). Reading a
    # path's ACL only requires traverse (x) on its parents, not any
    # permission on the path itself (verified locally: getfacl on a 0700
    # directory succeeds for another user who can only reach its parent) —
    # so this works under the same traverse-only grants Q1-Q7/Q11 already
    # rely on, with no sudo.
    case "$p1" in
      yoshi-home) target_path=/home/yoshi ;;
      semaphore-dir) target_path=/var/lib/semaphore ;;
      semaphore-db) target_path=/var/lib/semaphore/semaphore.db ;;
      reports-root) target_path=/home/yoshi/homelab-ansible/reports ;;
      # Added 2026-08-25 (docs/ai/reviews/investigate_acl_observation/
      # 2026-08-25_001_requirement.md) to observe the directory the
      # pre-fetch writer (homelab-incident-investigate.service, User=yoshi)
      # failed to write into (job #802, EACCES) even though the role that
      # creates it (incident_investigate) runs become:true and reported `ok`
      # rather than `changed` on redeploy (job #838) — i.e. the owner/mode
      # were already as intended from root's view, but that view does not
      # tell us what `yoshi` can do.
      # incident-inspect-root is decisive either way: getfacl only needs
      # traverse on /var/lib, which is open to everyone, so this entry
      # always reads. Its owner/mode is what determines whether `yoshi` can
      # get past it.
      incident-inspect-root) target_path=/var/lib/incident-inspect ;;
      # incident-inspect-context additionally needs traverse on the
      # directory above. If that traverse is denied to this identity
      # (dev-investigate), getfacl fails with Permission denied instead of
      # returning ACL text — and that failure is itself the observation,
      # not an error to work around (requirement AC2: either outcome
      # satisfies the check).
      incident-inspect-context) target_path=/var/lib/incident-inspect/semaphore-context ;;
      *) deny_invalid path ;;
    esac
    getfacl -p -- "$target_path"
    ;;
  users)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    # uid bounds are fixed script constants (catalog §6.2 X2) — there is no
    # operand to take them from. /etc/shadow is never touched.
    while IFS=: read -r u_name _ u_uid _ _ _ u_shell; do
      if (( u_uid >= 1000 && u_uid <= 64999 )); then
        echo "${u_name}:${u_uid}:${u_shell}"
      fi
    done < <(getent passwd)
    ;;
  unit-files)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    systemctl list-unit-files --no-pager
    ;;
  forced-command-keys)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    # Self only: dev-investigate's own authorized_keys (catalog §6.2 X4 —
    # never another identity's file). Key material (key type + base64 blob)
    # is never printed, only the forced command path and comment field.
    entry_count=0
    while IFS= read -r keyline; do
      [[ -z "$keyline" || "$keyline" == \#* ]] && continue
      entry_count=$((entry_count + 1))
      read -r opts _ _ comment <<<"$keyline"
      if [[ "$opts" =~ command=\"([^\"]*)\" ]]; then
        cmd_path="${BASH_REMATCH[1]}"
      else
        cmd_path="(none)"
      fi
      echo "${entry_count}: command=${cmd_path} comment=${comment:-(none)}"
    done < /home/dev-investigate/.ssh/authorized_keys
    echo "total: ${entry_count} entries"
    ;;

  # --- Operator Request Channel MVP (2026-08-08, requirement §5.2) -----------
  # Fixed vocabulary of 4 operations, none of which take a free-form
  # argument: submit takes none (payload is stdin only, I-1's "no arbitrary
  # command/path" holds because this dispatcher never even looks at the
  # payload — oprc-receive does, after its own DLP/schema gate); the other
  # three take at most one operand, which must already match
  # OPRC_REQUEST_ID_RE before this script will exec anything (oprc-receive
  # re-validates the same operand independently, matching the
  # BUNDLE_ID_RE/FILE_RE double-check pattern above). All four `exec` into a
  # single fixed path — never eval, never re-enter this script, never touch
  # the spool from here.
  operator-request-submit)
    [[ -z "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    exec /usr/local/libexec/operator-request-channel/oprc-receive submit
    ;;
  operator-outbound-list)
    case "$p1" in
      '')
        [[ -z "$p2" && -z "$p3" ]] || deny_count
        exec /usr/local/libexec/operator-request-channel/oprc-receive outbound-list
        ;;
      *)
        [[ -z "$p2" && -z "$p3" ]] || deny_count
        [[ "$p1" =~ $OPRC_REQUEST_ID_RE ]] || deny_invalid cursor
        exec /usr/local/libexec/operator-request-channel/oprc-receive outbound-list "$p1"
        ;;
    esac
    ;;
  operator-message-get)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    [[ "$p1" =~ $OPRC_REQUEST_ID_RE ]] || deny_invalid request-id
    exec /usr/local/libexec/operator-request-channel/oprc-receive message-get "$p1"
    ;;
  operator-request-status)
    [[ -n "$p1" && -z "$p2" && -z "$p3" ]] || deny_count
    [[ "$p1" =~ $OPRC_REQUEST_ID_RE ]] || deny_invalid request-id
    exec /usr/local/libexec/operator-request-channel/oprc-receive request-status "$p1"
    ;;

  *)
    echo "denied: unknown command '${check:-}'" >&2
    exit 1
    ;;
esac
