#!/usr/bin/env bash
# Offline test of db/migrate.sh: lint rules, ordering, drift detection, atomic apply composition.
# `docker` is stubbed; no database is touched and nothing is sent anywhere. Runs on any host with bash.
# This does NOT prove the SQL itself is valid; that needs the VPS (tests/m1/roles_schema.sh).
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
FAILS=0; N=0
check() { N=$((N+1)); local label="$1"; shift; if "$@" >/dev/null 2>&1; then echo "PASS  $label"; else echo "FAIL  $label"; FAILS=$((FAILS+1)); fi; }
nocheck() { N=$((N+1)); local label="$1"; shift; if "$@" >/dev/null 2>&1; then echo "FAIL  $label"; FAILS=$((FAILS+1)); else echo "PASS  $label"; fi; }

# ---- docker stub ----------------------------------------------------------------------------------
mkdir -p "$T/bin"
cat > "$T/bin/docker" <<'STUB'
#!/bin/bash
# Behaviour is driven by env: STUB_EXISTS (t|f), STUB_APPLIED (file of "ver|sha" lines),
# STUB_CONN_FAIL (1 = every exec fails), STUB_FAIL_ON (substring of a migration name whose apply fails),
# STUB_DIR (where applied SQL streams are saved).
case "$1" in
  inspect) echo true; exit 0 ;;
  exec)
    in="$(cat)"
    [ "${STUB_CONN_FAIL:-0}" = 1 ] && exit 2
    case "$in" in
      *"to_regclass('public.schema_migrations') IS NOT NULL"*) echo "${STUB_EXISTS:-t}"; exit 0 ;;
      *"SELECT version, sha256"*) [ -f "${STUB_APPLIED:-/nonexistent}" ] && cat "$STUB_APPLIED"; exit 0 ;;
      *"CREATE TABLE IF NOT EXISTS public.schema_migrations"*) exit 0 ;;
      *"pg_advisory_xact_lock"*)
        n=$(ls "$STUB_DIR"/*.sql 2>/dev/null | wc -l); printf '%s\n' "$in" > "$STUB_DIR/apply_$((n+1)).sql"
        echo "$@" > "$STUB_DIR/apply_$((n+1)).args"
        if [ -n "${STUB_FAIL_ON:-}" ] && [[ "$in" == *"$STUB_FAIL_ON"* ]]; then exit 3; fi
        exit 0 ;;
    esac
    exit 9 ;;
esac
exit 9
STUB
chmod +x "$T/bin/docker"
export PATH="$T/bin:$PATH"

mk() { # mk <dir> <name> <sql>
  mkdir -p "$1"; printf '%s\n' "$3" > "$1/$2"
}
run() { # run <migrations-dir> <subcommand>  -> output in $T/out, rc in $RC
  MIGRATIONS_DIR="$1" bash "$REPO/db/migrate.sh" "$2" >"$T/out" 2>&1; RC=$?
}
sha() { sha256sum "$1" | cut -d' ' -f1; }
has() { grep -q -F -- "$1" "$T/out"; }
rc_is() { [ "$RC" -eq "$1" ]; }

# ---- the real migrations lint clean -----------------------------------------------------------------
run "$REPO/db/migrations" check; check "real migrations lint clean" rc_is 0

# ---- lint: each forbidden thing is refused, comments are ignored ------------------------------------
G="$T/good"; mk "$G" 001_a.sql "CREATE TABLE a (id int); GRANT SELECT ON a TO codyhq_app;"
run "$G" check; check "good dir passes" rc_is 0

lintbad() { # lintbad <label> <sql>
  local d="$T/bad_$N"; mk "$d" 001_x.sql "$2"; run "$d" check
  N=$((N+1)); if [ "$RC" -ne 0 ] && has FORBIDDEN; then echo "PASS  refused: $1"; else echo "FAIL  refused: $1"; FAILS=$((FAILS+1)); fi
}
lintbad "BEGIN/COMMIT inside file"      $'BEGIN;\nCREATE TABLE a (id int);\nCOMMIT;'
lintbad "psql meta-command"             $'\\! id'
lintbad "psql \\copy"                    $'  \\copy a from \'/x\''
lintbad "CREATE ROLE"                   "CREATE ROLE evil LOGIN;"
lintbad "ALTER SYSTEM"                  "ALTER SYSTEM SET log_statement = 'all';"
lintbad "password literal"              "ALTER TABLE a ADD COLUMN x text DEFAULT 'y'; SELECT 1 PASSWORD 'z';"
lintbad "TRUNCATE"                      "TRUNCATE a;"
lintbad "CREATE EXTENSION"              "CREATE EXTENSION pg_stat_statements;"
lintbad "COPY ... PROGRAM"              "COPY a FROM PROGRAM 'id';"
lintbad "grant to PUBLIC"               "GRANT SELECT ON a TO PUBLIC;"
lintbad "DELETE grant"                  "GRANT SELECT, DELETE ON a TO codyhq_app;"
lintbad "DELETE grant on wrapped line"  $'GRANT SELECT,\n  DELETE\n  ON a TO codyhq_app;'
lintbad "GRANT ALL"                     "GRANT ALL ON a TO codyhq_app;"
lintbad "GRANT ALL PRIVILEGES"          "GRANT ALL PRIVILEGES ON a TO codyhq_ro;"
lintbad "DROP SCHEMA"                   "DROP SCHEMA public CASCADE;"

# a column named like a keyword or prose in comments must not trip the lint
C="$T/comments"; mk "$C" 001_c.sql $'-- there is no DELETE or TRUNCATE grant, no COMMIT here, and no PASSWORD\nCREATE TABLE a (deleted_at timestamptz, truncated boolean, allowed int);\nGRANT UPDATE (deleted_at) ON a TO codyhq_app;'
run "$C" check; check "keywords in comments and column names are not false positives" rc_is 0

nm="$T/names"; mk "$nm" 001_ok.sql "SELECT 1;"; mk "$nm" 003_gap.sql "SELECT 1;"
run "$nm" check; nocheck "gap in numbering refused" rc_is 0
nm2="$T/names2"; mk "$nm2" 001_ok.sql "SELECT 1;"; mk "$nm2" 002_Bad-Name.sql "SELECT 1;"
run "$nm2" check; nocheck "bad file name refused" rc_is 0
nm3="$T/names3"; mkdir -p "$nm3"
run "$nm3" check; nocheck "empty dir refused" rc_is 0

# ---- status / apply against the stub ---------------------------------------------------------------
M="$T/mig"; mk "$M" 001_first.sql "CREATE TABLE a (id int);"; mk "$M" 002_second.sql "CREATE TABLE b (id int);"
export STUB_DIR="$T/applied_sql"; mkdir -p "$STUB_DIR"
resetstub() { rm -rf "$STUB_DIR"; mkdir -p "$STUB_DIR"; unset STUB_FAIL_ON STUB_CONN_FAIL; export STUB_EXISTS=t; }

resetstub; : > "$T/applied.txt"; export STUB_APPLIED="$T/applied.txt"
run "$M" status; check "status: 2 pending, rc 0" bash -c "grep -q 'OK  2 pending' '$T/out'"

resetstub; export STUB_EXISTS=f
run "$M" status; check "status: no bookkeeping table yet means all pending" bash -c "grep -q 'OK  2 pending' '$T/out'"

resetstub; export STUB_CONN_FAIL=1
run "$M" status; nocheck "status: unreachable database is NOT read as 'nothing applied'" rc_is 0
has "cannot query" && echo "PASS  unreachable message shown" || { echo "FAIL  unreachable message shown"; FAILS=$((FAILS+1)); }

resetstub; export STUB_CONN_FAIL=1
run "$M" apply; nocheck "apply: unreachable database applies nothing" rc_is 0
check "  and no migration SQL was sent" bash -c "[ -z \"\$(ls '$STUB_DIR')\" ]"

resetstub; printf '1|%s\n' "$(sha "$M/001_first.sql")" > "$T/applied.txt"
run "$M" status; check "status: one applied, one pending" bash -c "grep -q 'applied  001_first.sql' '$T/out' && grep -q 'pending  002_second.sql' '$T/out' && grep -q 'OK  1 pending' '$T/out'"

resetstub; printf '1|%s\n' "$(printf 'x%.0s' {1..64})" > "$T/applied.txt"
run "$M" apply; nocheck "apply: drift (applied file changed) aborts" rc_is 0
has DRIFT && echo "PASS  drift reported" || { echo "FAIL  drift reported"; FAILS=$((FAILS+1)); }
check "  and nothing was applied" bash -c "[ -z \"\$(ls '$STUB_DIR')\" ]"

resetstub; printf '2|%s\n' "$(sha "$M/002_second.sql")" > "$T/applied.txt"
run "$M" apply; nocheck "apply: later applied but earlier pending (gap) aborts" rc_is 0

resetstub; printf '1|%s\n2|%s\n3|%s\n' "$(sha "$M/001_first.sql")" "$(sha "$M/002_second.sql")" "$(printf 'a%.0s' {1..64})" > "$T/applied.txt"
run "$M" status; nocheck "status: applied version with no file on disk is flagged" rc_is 0

resetstub; : > "$T/applied.txt"
run "$M" apply; check "apply: both applied, rc 0" rc_is 0
check "  one stream per migration, in order" bash -c "[ \"\$(ls '$STUB_DIR'/*.sql | wc -l)\" -eq 2 ] && grep -q 'CREATE TABLE a' '$STUB_DIR/apply_1.sql' && grep -q 'CREATE TABLE b' '$STUB_DIR/apply_2.sql'"
check "  each stream starts with the advisory lock" bash -c "head -1 '$STUB_DIR/apply_1.sql' | grep -q pg_advisory_xact_lock"
check "  bookkeeping INSERT is in the same stream as the DDL" bash -c "grep -q \"INSERT INTO public.schema_migrations (version, name, sha256) VALUES (1, '001_first', '$(sha "$M/001_first.sql")')\" '$STUB_DIR/apply_1.sql'"
check "  psql runs with --single-transaction" bash -c "grep -q -- '--single-transaction' '$STUB_DIR/apply_1.args'"
check "  runs as codyhq_owner with the password read in-container" bash -c "grep -q 'PGU=codyhq_owner' '$STUB_DIR/apply_1.args'"

resetstub; : > "$T/applied.txt"; export STUB_FAIL_ON="CREATE TABLE a"
run "$M" apply; nocheck "apply: failing first migration exits non-zero" rc_is 0
check "  second migration was not attempted" bash -c "[ \"\$(ls '$STUB_DIR'/*.sql | wc -l)\" -eq 1 ]"

resetstub; : > "$T/applied.txt"
run "$M" apply; has "$(sha "$M/001_first.sql")" && { echo "FAIL  output never echoes migration content/hash"; FAILS=$((FAILS+1)); } || echo "PASS  output never echoes migration content/hash"

echo "----"
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED ($N checks)"; else echo "$FAILS FAILED"; exit 1; fi
