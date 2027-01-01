#!/bin/bash
# Changes one sshd drop-in, and puts the old one back unless the change is
# committed in time. Runs as root on the target.
#   apply <dropin> <seconds> <expected kex list>   install <state>/candidate
#   remove <dropin> <seconds>                      delete the drop-in
#   commit <dropin>                                keep the change
#   restore <dropin>                               put the old file back now
#   boot-restore <dropin>                          the same, before sshd starts
set -euo pipefail

STATE="$(dirname "$(readlink -f "$0")")"
UNIT=ubuntu-sshd-kex-restore
BOOT_UNIT=ubuntu-sshd-kex-boot-restore.service
UNIT_DIR="${UBUNTU_SSHD_KEX_UNIT_DIR:-/etc/systemd/system}"
action="$1"
dropin="$2"

exec 9>"$STATE/lock"
flock -w 60 9

# A reload is silent when sshd is not running, so look at the result as well.
reload_sshd() {
  systemctl try-reload-or-restart ssh.service || return 1
  sleep 1
  systemctl is-active --quiet ssh.service ssh.socket
}

# The timer is gone after a reboot. This unit then undoes an unfinished change.
arm_boot_restore() {
  cat > "$UNIT_DIR/$BOOT_UNIT" <<EOF || return 1
[Unit]
Description=Undo an unfinished sshd key exchange change
ConditionPathExists=$STATE/pending
Before=ssh.service
[Service]
Type=oneshot
ExecStart=/bin/bash $STATE/transaction.sh boot-restore $dropin
[Install]
WantedBy=multi-user.target
EOF
  systemctl enable --quiet "$BOOT_UNIT" && sync -f "$STATE" "$UNIT_DIR"
}

disarm() {
  # A timer left behind would clash with, or cut short, the next change.
  systemctl stop "$UNIT.timer" 2>/dev/null || true
  if [[ -e "$UNIT_DIR/$BOOT_UNIT" ]]; then
    systemctl disable --quiet "$BOOT_UNIT" || true
    rm -f "$UNIT_DIR/$BOOT_UNIT"
  fi
}

put_back_file() {
  if [[ -e "$STATE/previous" ]]; then
    install -o root -g root -m 0644 "$STATE/previous" "$dropin"
  else
    rm -f "$dropin"
  fi
}

restore() {
  if [[ ! -e "$STATE/pending" ]]; then
    disarm
    echo 'the old configuration is already in place'
    return 0
  fi
  put_back_file || return 1
  sshd -t || return 1
  reload_sshd || systemctl restart ssh.service || return 1
  rm -f "$STATE/pending"
  disarm
  echo 'restored'
}

fail() {
  echo "error: $1" >&2
  restore >&2 || echo 'error: restore failed; the timer, if armed, will keep trying' >&2
  exit 1
}

case "$action" in
  apply | remove)
    if [[ -e "$STATE/pending" ]]; then
      if systemctl is-active --quiet "$UNIT.timer"; then
        echo 'error: an earlier change still awaits commit or restoration' >&2
        exit 1
      fi
      # Neither the timer nor the boot unit got to it.
      restore || exit 1
    fi
    rm -f "$STATE/previous"
    if [[ -e "$dropin" ]]; then cp -p "$dropin" "$STATE/previous"; fi
    touch "$STATE/pending"
    systemd-run --quiet --collect --unit="$UNIT" --on-active="${3}s" \
      --on-unit-active=60s \
      --timer-property=AccuracySec=1s \
      /bin/bash "$STATE/transaction.sh" restore "$dropin" 9>&- ||
      fail 'could not arm the restore timer'
    arm_boot_restore || fail 'could not arm the restore at boot'
    if [[ "$action" == apply ]]; then
      install -o root -g root -m 0644 "$STATE/candidate" "$dropin" || fail 'could not install the drop-in'
    else
      rm -f "$dropin" || fail 'could not remove the drop-in'
    fi
    sshd -t || fail 'sshd rejected the configuration'
    if [[ "$action" == apply ]]; then
      effective="$(sshd -T | awk '$1 == "kexalgorithms" { print $2 }')" || fail 'could not read the effective value'
      [[ "$effective" == "$4" ]] || fail 'another setting overrides the drop-in'
    fi
    reload_sshd || fail 'sshd did not survive the reload'
    echo 'awaiting commit'
    ;;
  commit)
    [[ -e "$STATE/pending" ]] || { echo 'error: already restored' >&2; exit 1; }
    rm -f "$STATE/pending"
    # Otherwise a power loss just after this could still undo the change at boot.
    sync -f "$STATE"
    disarm
    echo 'committed'
    ;;
  restore)
    restore
    ;;
  boot-restore)
    # sshd is not up yet: its own start checks the file.
    [[ -e "$STATE/pending" ]] || exit 0
    put_back_file
    rm -f "$STATE/pending"
    disarm
    echo 'restored at boot'
    ;;
  *)
    echo 'error: unknown action' >&2
    exit 2
    ;;
esac
