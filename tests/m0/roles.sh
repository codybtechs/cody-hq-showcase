#!/usr/bin/env bash
# M0 acceptance: database role enforcement. Run on the VPS after `docker compose up`.
# Connects over the container's network name (scram auth, not the image's localhost "trust" rule).
# Prints PASS/FAIL per check only. No passwords and no query results are ever shown.
set -uo pipefail

C=codyhq-postgres
FAILS=0

# pg <role> <password-env-var-in-container> <db> <sql>  -> exit 0 if the statement succeeded
# SQL goes in on stdin (psql -f -) so each statement is its own transaction; that is what lets
# the "disable read-only then INSERT" check reach the privilege check instead of failing on
# the already-open read-only transaction. Own stdin pipe also keeps docker from eating ours.
pg() {
  printf '%s\n' "$4" | docker exec -i -e PW_VAR="$2" -e PGU="$1" -e PGD="$3" "$C" sh -c \
    'PGPASSWORD="$(printenv "$PW_VAR")" psql -X -q -v ON_ERROR_STOP=1 -h codyhq-postgres -U "$PGU" -d "$PGD" -f -' \
    >/dev/null 2>&1
}
expect_ok()   { if pg "$@"; then echo "PASS  $LABEL"; else echo "FAIL  $LABEL"; FAILS=$((FAILS+1)); fi; }
expect_fail() { if pg "$@"; then echo "FAIL  $LABEL"; FAILS=$((FAILS+1)); else echo "PASS  $LABEL"; fi; }

cleanup() { pg codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "DROP TABLE IF EXISTS public.m0_probe" || true; }
trap cleanup EXIT
cleanup

LABEL="owner can create a table (DDL)"
expect_ok   codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "CREATE TABLE public.m0_probe (id int, note text)"

LABEL="ro can SELECT a table created later by owner (default privileges)"
expect_ok   codyhq_ro CODYHQ_RO_PASSWORD codyhq "SELECT count(*) FROM public.m0_probe"

LABEL="ro cannot INSERT"
expect_fail codyhq_ro CODYHQ_RO_PASSWORD codyhq "INSERT INTO public.m0_probe VALUES (1,'x')"

LABEL="ro cannot INSERT even after disabling read-only mode in-session"
expect_fail codyhq_ro CODYHQ_RO_PASSWORD codyhq "SET default_transaction_read_only = off;
INSERT INTO public.m0_probe VALUES (1,'x');"

LABEL="ro holds no write privilege on the table (catalog check, independent of read-only mode)"
expect_ok   codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "SELECT 1/(CASE WHEN has_table_privilege('codyhq_ro','public.m0_probe','INSERT') OR has_table_privilege('codyhq_ro','public.m0_probe','UPDATE') OR has_table_privilege('codyhq_ro','public.m0_probe','DELETE') THEN 0 ELSE 1 END)"

LABEL="ro cannot run DDL"
expect_fail codyhq_ro CODYHQ_RO_PASSWORD codyhq "CREATE TABLE public.m0_ro_ddl (id int)"

LABEL="app cannot run DDL"
expect_fail codyhq_app CODYHQ_APP_PASSWORD codyhq "CREATE TABLE public.m0_app_ddl (id int)"

LABEL="app has no implicit access to new tables (grants are per-table in migrations)"
expect_fail codyhq_app CODYHQ_APP_PASSWORD codyhq "SELECT count(*) FROM public.m0_probe"

LABEL="owner can grant app exactly one DML right, and app can then use it"
expect_ok   codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "GRANT SELECT, INSERT ON public.m0_probe TO codyhq_app"
LABEL="app INSERT works after explicit grant"
expect_ok   codyhq_app CODYHQ_APP_PASSWORD codyhq "INSERT INTO public.m0_probe VALUES (1,'x')"
LABEL="app still cannot DELETE (not granted)"
expect_fail codyhq_app CODYHQ_APP_PASSWORD codyhq "DELETE FROM public.m0_probe"

LABEL="ro cannot read n8n database"
expect_fail codyhq_ro CODYHQ_RO_PASSWORD n8n "SELECT 1"
LABEL="owner cannot connect to n8n database"
expect_fail codyhq_owner CODYHQ_OWNER_PASSWORD n8n "SELECT 1"
LABEL="app cannot connect to n8n database"
expect_fail codyhq_app CODYHQ_APP_PASSWORD n8n "SELECT 1"
LABEL="n8n_app cannot connect to codyhq database"
expect_fail n8n_app N8N_DB_PASSWORD codyhq "SELECT 1"
LABEL="n8n_app can use its own database"
expect_ok   n8n_app N8N_DB_PASSWORD n8n "SELECT 1"

LABEL="app cannot create roles"
expect_fail codyhq_app CODYHQ_APP_PASSWORD codyhq "CREATE ROLE m0_evil LOGIN"
LABEL="owner cannot create roles"
expect_fail codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "CREATE ROLE m0_evil LOGIN"

echo "----"
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; exit 1; fi
