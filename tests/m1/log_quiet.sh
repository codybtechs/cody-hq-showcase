#!/usr/bin/env bash
# M1 commit 1 acceptance: Postgres must not write row data into its log, even when a statement fails.
# Run on the VPS after `docker compose up -d`. Prints PASS/FAIL per check only: never the canary values,
# never log lines, never query results. The canaries are generated at run time and exist only in memory.
set -uo pipefail

C=codyhq-postgres
FAILS=0
TMP="$(mktemp -d)"; trap 'cleanup; rm -rf "$TMP"' EXIT

# pg <role> <password-env-var-in-container> <db> <sql>: runs the SQL on stdin, stdout to $TMP/out, exit 0 on success.
# stderr is discarded here; what matters is what the SERVER logged, which is read from `docker logs` below.
pg() {
  printf '%s\n' "$4" | docker exec -i -e PW_VAR="$2" -e PGU="$1" -e PGD="$3" "$C" sh -c \
    'PGPASSWORD="$(printenv "$PW_VAR")" psql -X -q -tA -v ON_ERROR_STOP=1 -h codyhq-postgres -U "$PGU" -d "$PGD" -f -' \
    >"$TMP/out" 2>/dev/null
}
admin() { # the superuser name is itself an env var in the container
  printf '%s\n' "$1" | docker exec -i "$C" sh -c \
    'PGPASSWORD="$POSTGRES_PASSWORD" psql -X -q -tA -v ON_ERROR_STOP=1 -h codyhq-postgres -U "$POSTGRES_USER" -d codyhq -f -' \
    >"$TMP/out" 2>/dev/null
}
owner() { pg codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "$1"; }
ok()   { echo "PASS  $1"; }
bad()  { echo "FAIL  $1"; FAILS=$((FAILS+1)); }
cleanup() { owner "DROP TABLE IF EXISTS public.m1_logprobe" || true; }

rnd() { head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
CAN1="canary$(rnd)"; CAN2="canary$(rnd)"; CAN3="canary$(rnd)"

# ---- 1. settings -------------------------------------------------------------------------------
admin "SHOW log_min_error_statement"; [ "$(cat "$TMP/out")" = "panic" ] && ok "log_min_error_statement = panic" || bad "log_min_error_statement = panic"
admin "SHOW log_error_verbosity";     [ "$(cat "$TMP/out")" = "terse" ] && ok "log_error_verbosity = terse"     || bad "log_error_verbosity = terse"
admin "SHOW shared_preload_libraries"; [ -z "$(cat "$TMP/out")" ] && ok "shared_preload_libraries is empty (no pg_stat_statements)" || bad "shared_preload_libraries is empty (no pg_stat_statements)"
admin "SHOW log_statement";           [ "$(cat "$TMP/out")" = "none" ]  && ok "log_statement = none"            || bad "log_statement = none"

# ---- 2. canary: provoke a unique violation and a not-null violation with run-time values --------------
cleanup
T0="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 1
owner "CREATE TABLE public.m1_logprobe (id int, k text UNIQUE, n text NOT NULL)" && ok "owner created probe table" || bad "owner created probe table"
owner "INSERT INTO public.m1_logprobe VALUES (1, '$CAN1', 'x')"                  && ok "first insert succeeded"   || bad "first insert succeeded"
owner "INSERT INTO public.m1_logprobe VALUES (2, '$CAN1', 'x')"                  && bad "duplicate insert was rejected" || ok "duplicate insert was rejected"
owner "INSERT INTO public.m1_logprobe VALUES (3, '$CAN2', NULL)"                 && bad "NULL insert was rejected"      || ok "NULL insert was rejected"
sleep 1
docker logs --since "$T0" "$C" >"$TMP/log" 2>&1

grep -q 'duplicate key value violates unique constraint' "$TMP/log" && ok "log still records the unique violation (not blind)" || bad "log still records the unique violation (not blind)"
grep -q 'violates not-null constraint' "$TMP/log"                   && ok "log still records the not-null violation (not blind)" || bad "log still records the not-null violation (not blind)"
grep -q -F -e "$CAN1" -e "$CAN2" "$TMP/log" && bad "no canary value appears in the log" || ok "no canary value appears in the log"
grep -q -E 'DETAIL|CONTEXT|STATEMENT' "$TMP/log" && bad "no DETAIL/CONTEXT/STATEMENT lines in the log" || ok "no DETAIL/CONTEXT/STATEMENT lines in the log"

# ---- 3. detector sanity: with verbose settings forced for ONE superuser session, the same test MUST see the leak.
# Session-scoped SET only; nothing persistent changes. If this check fails, the "no leak" results above prove nothing.
T1="$(date -u +%Y-%m-%dT%H:%M:%SZ)"; sleep 1
admin "SET log_min_error_statement = error; SET log_error_verbosity = default;
INSERT INTO public.m1_logprobe VALUES (4, '$CAN1', '$CAN3');" || true
sleep 1
docker logs --since "$T1" "$C" >"$TMP/log2" 2>&1
grep -q -F -e "$CAN1" -e "$CAN3" "$TMP/log2" && ok "detector sanity: verbose session DOES leak the canary (test can see leaks)" || bad "detector sanity: verbose session DOES leak the canary (test can see leaks)"

echo
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; exit 1; fi
