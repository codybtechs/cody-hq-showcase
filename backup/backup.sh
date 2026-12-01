#!/usr/bin/env bash
# Nightly encrypted backup of the codyhq stack. Output: /opt/codyhq/backup/out/*.age
# Encrypts to the PUBLIC key in backup/age.pub. The private key is never on this box,
# so nothing here can decrypt. Prints file names and sizes only, never data or secrets.
set -euo pipefail
umask 077

ROOT="${CODYHQ_ROOT:-/opt/codyhq}"
OUT="$ROOT/backup/out"
RECIPIENT_FILE="$ROOT/backup/age.pub"
PG=codyhq-postgres
KEEP_DAYS=14
KEEP_MIN=3          # never delete the newest N of each kind, even if old (guards against clock jumps)
TS="$(date +%Y%m%d-%H%M%S)"

command -v age >/dev/null || { echo "age not installed" >&2; exit 1; }
[ -s "$RECIPIENT_FILE" ] || { echo "missing $RECIPIENT_FILE" >&2; exit 1; }
grep -q '^age1' "$RECIPIENT_FILE" || { echo "age.pub is not an age recipient" >&2; exit 1; }
[ "$(docker inspect -f '{{.State.Health.Status}}' "$PG" 2>/dev/null)" = "healthy" ] \
  || { echo "$PG is not healthy; refusing to back up" >&2; exit 1; }
install -d -m 700 "$OUT"

tmp_files=()
cleanup() { [ "${#tmp_files[@]}" -eq 0 ] || rm -f "${tmp_files[@]}"; }
trap cleanup EXIT

# encrypt_stream <final-name>: stdin -> age -> OUT/<final-name>; refuses empty output.
finish() { # finish <tmp> <final>
  [ -s "$1" ] || { echo "empty backup for $2" >&2; exit 1; }
  mv "$1" "$OUT/$2"
  tmp_files=()
  printf '%s  %s bytes\n' "$2" "$(stat -c %s "$OUT/$2")"
}

dump_db() { # dump_db <db>
  local f="$OUT/.tmp-$1-$TS"; tmp_files=("$f")
  docker exec "$PG" sh -c "pg_dump -U \"\$POSTGRES_USER\" -d $1 --format=custom --create" \
    | age -R "$RECIPIENT_FILE" > "$f"
  finish "$f" "$1-$TS.dump.age"
}

dump_db codyhq
dump_db n8n

# Roles (includes password hashes; safe because it is age-encrypted like the rest).
f="$OUT/.tmp-globals-$TS"; tmp_files=("$f")
docker exec "$PG" sh -c 'pg_dumpall -U "$POSTGRES_USER" --globals-only' \
  | age -R "$RECIPIENT_FILE" > "$f"
finish "$f" "globals-$TS.sql.age"

# Retention: delete files older than KEEP_DAYS, but always keep the newest KEEP_MIN per kind.
for kind in codyhq n8n globals; do
  mapfile -t files < <(ls -1t "$OUT"/"$kind"-*.age 2>/dev/null || true)
  idx=0
  for f in "${files[@]}"; do
    idx=$((idx+1))
    [ "$idx" -le "$KEEP_MIN" ] && continue
    if [ -n "$(find "$f" -mtime +"$KEEP_DAYS" -print -quit)" ]; then rm -f -- "$f"; echo "pruned $(basename "$f")"; fi
  done
done

# Freshness marker for the out-of-band health check. Written only after everything succeeded.
date +%s > "$OUT/.last_success"
echo "backup OK $TS"
