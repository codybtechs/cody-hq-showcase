#!/bin/bash
# ops/rollback.sh --check | --apply
# Removes everything ops/install.sh created: sudoers entry, wrappers, the codyhq-deploy user and its
# home. Keeps /var/log/codyhq-apply.log. NEVER touches /root/.ssh, sshd, firewall, containers or data.
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
unset BASH_ENV ENV CDPATH GLOBIGNORE IFS

USER_NAME=codyhq-deploy
SBIN=/usr/local/sbin
SUDOERS_DST=/etc/sudoers.d/codyhq-deploy
WRAPPERS=(codyhq-status codyhq-logs codyhq-test codyhq-fetch codyhq-backup-now codyhq-health-test codyhq-apply)

die() { echo "ops/rollback.sh: $*" >&2; exit 1; }

show() {
  [ ! -e "$SUDOERS_DST" ] || echo "would remove $SUDOERS_DST"
  for w in "${WRAPPERS[@]}"; do [ ! -e "$SBIN/$w" ] || echo "would remove $SBIN/$w"; done
  if id "$USER_NAME" >/dev/null 2>&1; then echo "would end sessions of and delete user $USER_NAME (with home)"; else echo "user $USER_NAME: not present"; fi
  echo "kept: /var/log/codyhq-apply.log, /root/.ssh, sshd, firewall, containers, data"
}

case "${1:-}" in
  --check) show ;;
  --apply)
    [ "$(id -u)" -eq 0 ] || die "must run as root"
    rm -f "$SUDOERS_DST"
    visudo -c >/dev/null || die "visudo -c fails after removing our sudoers file; investigate before continuing"
    for w in "${WRAPPERS[@]}"; do rm -f "$SBIN/$w"; done
    if id "$USER_NAME" >/dev/null 2>&1; then
      pkill -KILL -u "$USER_NAME" 2>/dev/null || true
      userdel -r "$USER_NAME" 2>/dev/null || userdel "$USER_NAME"
    fi
    echo "rolled back."; show ;;
  *) die "usage: rollback.sh --check | --apply" ;;
esac
