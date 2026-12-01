#!/bin/bash
# ops/install.sh --check
# ops/install.sh --apply --pubkey-file FILE     (first install: user, key, wrappers, sudoers, log file)
# ops/install.sh --apply-wrappers               (re-install wrappers + sudoers only; used by codyhq-apply)
#
# --check changes nothing: it reports what --apply would do and shows diffs.
# This script NEVER touches /root/.ssh, sshd_config, the firewall, the hosting panel, or any existing unit.
set -euo pipefail
umask 077
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
export LC_ALL=C
unset BASH_ENV ENV CDPATH GLOBIGNORE IFS

OPS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME=codyhq-deploy
SBIN=/usr/local/sbin
SUDOERS_DST=/etc/sudoers.d/codyhq-deploy
HOME_DIR=/home/codyhq-deploy
APPLY_LOG=/var/log/codyhq-apply.log
WRAPPERS=(codyhq-status codyhq-logs codyhq-test codyhq-fetch codyhq-backup-now codyhq-health-test codyhq-apply)
# Groups the deploy user must never belong to (each is root-equivalent or exposes logs/disks).
FORBIDDEN_GROUPS=(root sudo admin wheel docker lxd adm disk shadow)
# Key restriction written in front of the public key: tailnet source addresses only, no forwarding.
KEY_OPTS='from="100.64.0.0/10,fd7a:115c:a1e0::/48",restrict,pty'

die() { echo "ops/install.sh: $*" >&2; exit 1; }
need_root() { [ "$(id -u)" -eq 0 ] || die "must run as root"; }

MODE="${1:-}"; shift || true
PUBKEY_FILE=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --pubkey-file) PUBKEY_FILE="${2:-}"; shift 2 || die "--pubkey-file needs a value" ;;
    *) die "unknown argument: $1" ;;
  esac
done

check_sources() {
  for w in "${WRAPPERS[@]}"; do
    [ -f "$OPS/sbin/$w" ] || die "missing $OPS/sbin/$w"
    bash -n "$OPS/sbin/$w" || die "syntax error in $w"
    [ "$(head -c 2 "$OPS/sbin/$w")" = "#!" ] || die "$w does not start with a shebang"
    if tr -cd '\r' < "$OPS/sbin/$w" | grep -q .; then die "$w contains CR characters"; fi
  done
  [ -f "$OPS/sudoers.d/codyhq-deploy" ] || die "missing sudoers template"
  if tr -cd '\r' < "$OPS/sudoers.d/codyhq-deploy" | grep -q .; then die "sudoers template contains CR characters"; fi
}

validate_sudoers_file() { # validate_sudoers_file <file>
  command -v visudo >/dev/null || die "visudo not found; refusing to install sudoers"
  visudo -cf "$1" >/dev/null || die "visudo rejected $1; nothing installed"
}

key_line_from_file() { # prints the authorized_keys line for the public key in $1
  local f="$1" n type blob
  [ -f "$f" ] || die "public key file not found"
  n="$(grep -c . "$f")"; [ "$n" -eq 1 ] || die "public key file must contain exactly one key"
  grep -q 'PRIVATE' "$f" && die "that file looks like a PRIVATE key; refusing"
  read -r type blob _ < "$f"
  [ "$type" = "ssh-ed25519" ] || die "key must be ssh-ed25519 (got: $type)"
  ssh-keygen -l -f "$f" >/dev/null 2>&1 || die "not a valid public key"
  printf '%s %s %s codyhq-deploy\n' "$KEY_OPTS" "$type" "$blob"
}

do_check() {
  check_sources
  echo "== sources: wrappers pass bash -n, start with a shebang, contain no CR"
  if id "$USER_NAME" >/dev/null 2>&1; then
    echo "user $USER_NAME: exists (groups: $(id -nG "$USER_NAME"))"
    for g in "${FORBIDDEN_GROUPS[@]}"; do
      case " $(id -nG "$USER_NAME") " in *" $g "*) echo "!! member of forbidden group: $g";; esac
    done
  else
    echo "user $USER_NAME: would be created (no password, own group, no other groups, home 700)"
  fi
  for w in "${WRAPPERS[@]}"; do
    if [ ! -e "$SBIN/$w" ]; then echo "wrapper $w: NEW"
    elif cmp -s "$OPS/sbin/$w" "$SBIN/$w"; then echo "wrapper $w: unchanged"
    else echo "wrapper $w: CHANGED"; diff -u "$SBIN/$w" "$OPS/sbin/$w" || true; fi
  done
  if [ ! -e "$SUDOERS_DST" ]; then echo "sudoers: NEW"
  elif cmp -s "$OPS/sudoers.d/codyhq-deploy" "$SUDOERS_DST"; then echo "sudoers: unchanged"
  else echo "sudoers: CHANGED"; diff -u "$SUDOERS_DST" "$OPS/sudoers.d/codyhq-deploy" || true; fi
  if command -v visudo >/dev/null; then
    if visudo -cf "$OPS/sudoers.d/codyhq-deploy" >/dev/null; then echo "visudo -cf template: OK"; else echo "!! visudo -cf template: REJECTED"; fi
  else
    echo "visudo: not available here (install would refuse)"
  fi
  [ -z "$PUBKEY_FILE" ] || { key_line_from_file "$PUBKEY_FILE" | sed -E 's/(ssh-ed25519 )[A-Za-z0-9+\/=]+/\1<key>/'; ssh-keygen -l -f "$PUBKEY_FILE"; }
  echo "never touched: /root/.ssh, sshd_config, firewall, the hosting panel, existing systemd units"
}

install_wrappers_and_sudoers() {
  check_sources
  for w in "${WRAPPERS[@]}"; do
    install -o root -g root -m 0755 "$OPS/sbin/$w" "$SBIN/$w"
  done
  local tmp; tmp="$(mktemp)"
  install -m 0440 "$OPS/sudoers.d/codyhq-deploy" "$tmp"
  validate_sudoers_file "$tmp"
  install -o root -g root -m 0440 "$tmp" "$SUDOERS_DST"
  rm -f "$tmp"
  # Last line of defence: if the full sudoers set no longer parses, remove OUR file at once.
  if ! visudo -c >/dev/null; then
    rm -f "$SUDOERS_DST"
    die "visudo -c failed after install; $SUDOERS_DST was removed"
  fi
  echo "installed: ${#WRAPPERS[@]} wrappers in $SBIN, sudoers validated and installed"
}

do_apply() {
  need_root
  check_sources
  local line=""
  if [ -n "$PUBKEY_FILE" ]; then line="$(key_line_from_file "$PUBKEY_FILE")"; fi

  if id "$USER_NAME" >/dev/null 2>&1; then
    for g in "${FORBIDDEN_GROUPS[@]}"; do
      case " $(id -nG "$USER_NAME") " in *" $g "*) die "$USER_NAME is in forbidden group $g";; esac
    done
  else
    [ -n "$line" ] || die "first install needs --pubkey-file"
    useradd --create-home --home-dir "$HOME_DIR" --shell /bin/bash --user-group "$USER_NAME"
    passwd -l "$USER_NAME" >/dev/null
  fi
  chmod 700 "$HOME_DIR"
  install -d -m 700 -o "$USER_NAME" -g "$USER_NAME" "$HOME_DIR/.ssh"
  if [ -n "$line" ]; then
    printf '%s\n' "$line" > "$HOME_DIR/.ssh/authorized_keys"
    chown "$USER_NAME:$USER_NAME" "$HOME_DIR/.ssh/authorized_keys"; chmod 600 "$HOME_DIR/.ssh/authorized_keys"
  fi

  install_wrappers_and_sudoers

  if [ ! -e "$APPLY_LOG" ]; then : > "$APPLY_LOG"; chmod 600 "$APPLY_LOG"; fi
  chattr +a "$APPLY_LOG" 2>/dev/null || echo "note: could not set append-only on $APPLY_LOG"

  echo "user: $(id "$USER_NAME")"
  echo "locked password: $(passwd -S "$USER_NAME" | awk '{print $2}') (L = locked)"
  [ -f "$HOME_DIR/.ssh/authorized_keys" ] && ssh-keygen -l -f "$HOME_DIR/.ssh/authorized_keys" 2>/dev/null | awk '{print "authorized key fingerprint: " $2}'
  echo "Next: open a SECOND session as $USER_NAME and run the checks before closing this one."
}

case "$MODE" in
  --check) do_check ;;
  --apply) do_apply ;;
  --apply-wrappers) need_root; install_wrappers_and_sudoers ;;
  *) die "usage: install.sh --check | --apply --pubkey-file FILE | --apply-wrappers" ;;
esac
