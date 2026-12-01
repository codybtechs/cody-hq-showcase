#!/usr/bin/env bash
# Restore drill. Restores the newest backup into a THROWAWAY postgres container (no network,
# RAM-backed storage, random name, random password) and runs sanity checks. It never connects to
# codyhq-postgres or any live database.
#
# Needs the age PRIVATE key, which does not live on this box. Two ways to supply it:
#   AGE_IDENTITY=/path/to/key ./restore-drill.sh        (key file you placed yourself)
#   ./restore-drill.sh --identity-stdin < key.txt       (key goes to RAM-only tmpfs, wiped on exit)
# Prints pass/fail and counts only. No row data.
set -euo pipefail
umask 077

ROOT="${CODYHQ_ROOT:-/opt/codyhq}"
OUT="$ROOT/backup/out"
SQL_CHECKS="$ROOT/backup/drill-checks.sql"
NAME="codyhq-drill-$$"
LIVE=codyhq-postgres
WORK=""
KEYTMP=""

cleanup() {
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  [ -z "$KEYTMP" ] || { shred -u "$KEYTMP" 2>/dev/null || rm -f "$KEYTMP"; }
  [ -z "$WORK" ] || rm -rf "$WORK"
}
trap cleanup EXIT

[ "$NAME" != "$LIVE" ] || { echo "refusing: would target live container" >&2; exit 1; }
for v in PGHOST PGPORT PGDATABASE; do
  [ -z "${!v:-}" ] || { echo "refusing: $v is set; this script must not use ambient connection settings" >&2; exit 1; }
done

if [ "${1:-}" = "--identity-stdin" ]; then
  KEYTMP="$(mktemp -p /dev/shm drill-key.XXXXXX)"
  cat > "$KEYTMP"
  AGE_IDENTITY="$KEYTMP"
fi
[ -n "${AGE_IDENTITY:-}" ] && [ -s "$AGE_IDENTITY" ] || { echo "no age identity supplied" >&2; exit 1; }

latest() { ls -1t "$OUT"/"$1"-*.age 2>/dev/null | head -1; }
F_CODYHQ="$(latest codyhq)"; F_N8N="$(latest n8n)"; F_GLOB="$(latest globals)"
for f in "$F_CODYHQ" "$F_N8N" "$F_GLOB"; do [ -n "$f" ] || { echo "missing a backup file" >&2; exit 1; }; done
echo "using: $(basename "$F_GLOB") $(basename "$F_CODYHQ") $(basename "$F_N8N")"

WORK="$(mktemp -d -p /dev/shm drill.XXXXXX)"
dec() { age -d -i "$AGE_IDENTITY" -o "$WORK/$2" "$1" || { echo "FAIL decrypt $(basename "$1")" >&2; exit 1; }; }
dec "$F_GLOB" globals.sql
dec "$F_CODYHQ" codyhq.dump
dec "$F_N8N" n8n.dump
echo "PASS decrypt (3 files)"

PW="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
docker run -d --rm --name "$NAME" --network none --tmpfs /var/lib/postgresql/data \
  -e POSTGRES_PASSWORD="$PW" postgres:16-alpine >/dev/null
# The image starts a temporary server, then restarts it: wait for the SECOND "ready" line.
for _ in $(seq 1 60); do
  [ "$(docker logs "$NAME" 2>&1 | grep -c 'ready to accept connections')" -ge 2 ] && break; sleep 1
done
docker exec "$NAME" pg_isready -U postgres -h /var/run/postgresql >/dev/null || { echo "FAIL throwaway not ready" >&2; exit 1; }

dexec() { docker exec -i "$NAME" "$@"; }
dexec psql -X -q -v ON_ERROR_STOP=1 -U postgres -d postgres -f - < "$WORK/globals.sql" >/dev/null 2>&1 \
  && echo "PASS restore roles" || { echo "FAIL restore roles" >&2; exit 1; }
# --create: the dump carries CREATE DATABASE, database owner and database-level ACLs (CONNECT).
for db in codyhq n8n; do
  dexec pg_restore -U postgres -d postgres --create --exit-on-error < "$WORK/$db.dump" \
    && echo "PASS restore $db (with --create)" || { echo "FAIL restore $db" >&2; exit 1; }
done

echo "== sanity checks"
FAILS=0
chk() { # chk <db> <label> <sql returning t/f>
  r="$(dexec psql -X -At -U postgres -d "$1" -c "$3" 2>/dev/null || echo ERR)"
  if [ "$r" = "t" ]; then echo "PASS  $2"; else echo "FAIL  $2"; FAILS=$((FAILS+1)); fi
}
chk postgres "role codyhq_owner exists" "select exists(select 1 from pg_roles where rolname='codyhq_owner')"
chk postgres "role codyhq_ro exists"    "select exists(select 1 from pg_roles where rolname='codyhq_ro')"
chk postgres "role codyhq_app exists"   "select exists(select 1 from pg_roles where rolname='codyhq_app')"
chk postgres "role n8n_app exists"      "select exists(select 1 from pg_roles where rolname='n8n_app')"
chk postgres "codyhq_ro keeps read-only session default" "select exists(select 1 from pg_db_role_setting s join pg_roles r on r.oid=s.setrole where r.rolname='codyhq_ro' and s.setconfig::text like '%default_transaction_read_only=on%')"
chk postgres "database codyhq owned by codyhq_owner" "select pg_get_userbyid(datdba)='codyhq_owner' from pg_database where datname='codyhq'"
chk postgres "database n8n owned by n8n_app"         "select pg_get_userbyid(datdba)='n8n_app' from pg_database where datname='n8n'"
chk postgres "CONNECT codyhq: owner yes"  "select has_database_privilege('codyhq_owner','codyhq','CONNECT')"
chk postgres "CONNECT codyhq: app yes"    "select has_database_privilege('codyhq_app','codyhq','CONNECT')"
chk postgres "CONNECT codyhq: ro yes"     "select has_database_privilege('codyhq_ro','codyhq','CONNECT')"
chk postgres "CONNECT codyhq: n8n_app NO" "select not has_database_privilege('n8n_app','codyhq','CONNECT')"
chk postgres "CONNECT n8n: n8n_app yes"   "select has_database_privilege('n8n_app','n8n','CONNECT')"
chk postgres "CONNECT n8n: owner NO"      "select not has_database_privilege('codyhq_owner','n8n','CONNECT')"
chk postgres "CONNECT n8n: app NO"        "select not has_database_privilege('codyhq_app','n8n','CONNECT')"
chk postgres "CONNECT n8n: ro NO"         "select not has_database_privilege('codyhq_ro','n8n','CONNECT')"
chk postgres "PUBLIC has no CONNECT on codyhq or n8n" "select not exists(select 1 from pg_database d, aclexplode(coalesce(d.datacl,acldefault('d',d.datdba))) a where d.datname in ('codyhq','n8n') and a.grantee=0 and a.privilege_type='CONNECT')"
chk codyhq "public schema owned by codyhq_owner" "select nspowner::regrole::text='codyhq_owner' from pg_namespace where nspname='public'"
chk n8n "n8n tables owned by n8n_app" "select count(*)>0 and bool_and(tableowner='n8n_app') from pg_tables where schemaname='public'"
chk n8n "n8n has tables"                "select count(*) > 0 from pg_tables where schemaname='public'"
chk n8n "n8n workflow_entity present"   "select to_regclass('public.workflow_entity') is not null"
chk codyhq "codyhq restored (connect ok)" "select true"
# Project-specific checks (row counts of Phase 1 tables etc.) live in drill-checks.sql, added in M1.
if [ -f "$SQL_CHECKS" ]; then
  dexec psql -X -q -v ON_ERROR_STOP=1 -U postgres -d codyhq -f - < "$SQL_CHECKS" >/dev/null 2>&1 \
    && echo "PASS  drill-checks.sql" || { echo "FAIL  drill-checks.sql"; FAILS=$((FAILS+1)); }
fi
echo "----"
[ "$FAILS" -eq 0 ] && echo "DRILL PASSED" || { echo "DRILL: $FAILS FAILED"; exit 1; }
