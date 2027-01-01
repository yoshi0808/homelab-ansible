#!/bin/bash
# Changes one sshd drop-in, and puts the old one back unless the change is
# committed in time. Runs as root on the target.
#   apply <dropin> <seconds> <expected kex list>   install <state>/candidate
#   remove <dropin> <seconds>                      delete the drop-in
#   commit <dropin>                                keep the change
#   restore <dropin>                               put the old file back now
set -euo pipefail

STATE="$(dirname "$(readlink -f "$0")")"
UNIT=ubuntu-sshd-kex-restore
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

restore() {
  if [[ ! -e "$STATE/pending" ]]; then
    systemctl stop "$UNIT.timer" 2>/dev/null || true
    echo 'the old configuration is already in place'
    return 0
  fi
  if [[ -e "$STATE/previous" ]]; then
    install -o root -g root -m 0644 "$STATE/previous" "$dropin" || return 1
  else
    rm -f "$dropin" || return 1
  fi
  sshd -t || return 1
  reload_sshd || systemctl restart ssh.service || return 1
  rm -f "$STATE/pending"
  # A timer left behind would clash with, or cut short, the next change.
  systemctl stop "$UNIT.timer" || true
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
      # The timer does not survive a reboot, so an unfinished change can be left.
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
    systemctl stop "$UNIT.timer" || true
    echo 'committed'
    ;;
  restore)
    restore
    ;;
  *)
    echo 'error: unknown action' >&2
    exit 2
    ;;
esac
