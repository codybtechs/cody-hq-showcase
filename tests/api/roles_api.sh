#!/usr/bin/env bash
# HQ API role acceptance: codyhq_api can do the notebook write exception and NOTHING else. Run on the VPS AFTER
# `db/ensure-api-role.sh` and `db/migrate.sh apply` (migration 004), via `codyhq-test api` (or directly as root).
# Companion to tests/m1/roles_schema.sh. Prints PASS/FAIL per check only: no passwords, no query results.
#
# Two kinds of proof, so neither can hide behind the other:
#   catalog  has_table_privilege / has_column_privilege on EVERY public table, independent of session settings and of
#            whether a probe row happened to exist;
#   behaviour real statements as codyhq_api, each "cannot" paired with a same-shaped "can" so a broken probe shows up
#            as a FAIL there rather than a silent PASS here.
# Data: a few synthetic probe rows (collection 'apiprobe', mailbox source 'apiprobe') inserted as the roles under test and
# removed by codyhq_owner on exit. Identity counters advance (harmless). Nothing real is read or written.
set -uo pipefail

C=codyhq-postgres
FAILS=0; N=0
trap cleanup EXIT

# pg <role> <password-env-var-in-container> <db> <sql>  -> exit 0 if every statement succeeded.
pg() {
  printf '%s\n' "$4" | docker exec -i -e PW_VAR="$2" -e PGU="$1" -e PGD="$3" "$C" sh -c \
    'PGPASSWORD="$(printenv "$PW_VAR")" psql -X -q -v ON_ERROR_STOP=1 -h codyhq-postgres -U "$PGU" -d "$PGD" -f -' \
    >/dev/null 2>&1
}
OWN() { pg codyhq_owner CODYHQ_OWNER_PASSWORD codyhq "$1"; }
API() { pg codyhq_api   CODYHQ_API_DB_PASSWORD codyhq "$1"; }
RO()  { pg codyhq_ro    CODYHQ_RO_PASSWORD     codyhq "$1"; }
APP() { pg codyhq_app   CODYHQ_APP_PASSWORD    codyhq "$1"; }
pass() { N=$((N+1)); echo "PASS  $1"; }
fail() { N=$((N+1)); echo "FAIL  $1"; FAILS=$((FAILS+1)); }
ok() { local who="$1" label="$2" sql="$3"; if "$who" "$sql"; then pass "$label"; else fail "$label"; fi; }
no() { local who="$1" label="$2" sql="$3"; if "$who" "$sql"; then fail "$label"; else pass "$label"; fi; }
# yes/not for catalog assertions: the SQL raises when the claim is false.
claim() { ok OWN "$1" "SELECT 1/(CASE WHEN $2 THEN 1 ELSE 0 END)"; }

cleanup() {
  OWN "DELETE FROM notebook_audit WHERE collection = 'apiprobe';
DELETE FROM notebook_records WHERE collection = 'apiprobe';
DELETE FROM mailbox WHERE source = 'apiprobe';" || true
}

# ---- 0. the role and the schema are there -----------------------------------------------------------
ok OWN "migration 004 is recorded in schema_migrations" \
  "SELECT 1/(CASE WHEN (SELECT count(*) FROM public.schema_migrations WHERE version = 4) = 1 THEN 1 ELSE 0 END)"
ok API "codyhq_api can log in with its password from the container env" "SELECT 1"
cleanup   # leftovers from an interrupted run

# ---- 1. the role itself ----------------------------------------------------------------------------
claim "codyhq_api is a plain login: not superuser, no createdb, no createrole, no replication, no bypassrls" \
  "(SELECT NOT rolsuper AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication AND NOT rolbypassrls AND rolcanlogin FROM pg_roles WHERE rolname='codyhq_api')"
claim "codyhq_api is a member of no other role (nothing inherited)" \
  "NOT EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid = m.member WHERE r.rolname = 'codyhq_api')"
claim "codyhq_api owns nothing in the codyhq database" \
  "NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner WHERE r.rolname = 'codyhq_api')"
claim "codyhq_api has a statement timeout" \
  "EXISTS (SELECT 1 FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname='codyhq_api' AND s.setconfig::text LIKE '%statement_timeout%')"
claim "codyhq_api has no CREATE on the schema or the database and no TEMP" \
  "NOT has_schema_privilege('codyhq_api','public','CREATE') AND NOT has_database_privilege('codyhq_api','codyhq','CREATE') AND NOT has_database_privilege('codyhq_api','codyhq','TEMP')"
claim "codyhq_api can connect to codyhq and to no other database" \
  "has_database_privilege('codyhq_api','codyhq','CONNECT') AND NOT has_database_privilege('codyhq_api','n8n','CONNECT') AND NOT has_database_privilege('codyhq_api','postgres','CONNECT')"
if printf 'SELECT 1\n' | docker exec -i -e PGPASSWORD_VAR=CODYHQ_API_DB_PASSWORD "$C" sh -c 'PGPASSWORD="$(printenv "$PGPASSWORD_VAR")" psql -X -q -v ON_ERROR_STOP=1 -h codyhq-postgres -U codyhq_api -d n8n -f -' >/dev/null 2>&1; then
  fail "codyhq_api cannot open a session in the n8n database"; else pass "codyhq_api cannot open a session in the n8n database"; fi

# ---- 2. catalog: every public table other than the three is completely off limits ---------------------
ok OWN "codyhq_api holds NO privilege of any kind (table or column level) on any public table except notebook_records, notebook_audit and mailbox" \
  "DO \$\$ DECLARE r record; BEGIN
     FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
                AND c.relname NOT IN ('notebook_records','notebook_audit','mailbox') LOOP
       IF has_table_privilege('codyhq_api', 'public.'||r.relname, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
          OR has_any_column_privilege('codyhq_api', 'public.'||r.relname, 'SELECT,INSERT,UPDATE,REFERENCES') THEN
         RAISE EXCEPTION 'violation';
       END IF;
     END LOOP; END \$\$"
claim "that includes the money tables, by name (transactions, accounts, categories, merchant_rules, imports, statement_balances, payload_log, settings, agents, departments, incidents, category_suggestions, schema_migrations, homestead_features)" \
  "NOT (SELECT bool_or(has_any_column_privilege('codyhq_api', 'public.'||t, 'SELECT,INSERT,UPDATE,REFERENCES') OR has_table_privilege('codyhq_api', 'public.'||t, 'DELETE,TRUNCATE,TRIGGER'))
        FROM unnest(ARRAY['transactions','accounts','categories','merchant_rules','imports','statement_balances','payload_log','settings','agents','departments','incidents','category_suggestions','schema_migrations','homestead_features']) AS t)"
claim "codyhq_api has no privilege on any sequence" \
  "NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public' AND c.relkind='S'
               AND has_sequence_privilege('codyhq_api','public.'||c.relname,'USAGE,SELECT,UPDATE'))"
claim "PUBLIC has no privilege on any public table (so nothing is inherited that way)" \
  "NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace, aclexplode(c.relacl) a WHERE n.nspname='public' AND c.relkind='r' AND a.grantee = 0)"

# ---- 3. catalog: the exact privileges on the three tables --------------------------------------------
claim "notebook_records: SELECT and INSERT yes; DELETE, TRUNCATE, TRIGGER, REFERENCES no; no table-wide UPDATE" \
  "has_table_privilege('codyhq_api','public.notebook_records','SELECT') AND has_table_privilege('codyhq_api','public.notebook_records','INSERT')
   AND NOT has_table_privilege('codyhq_api','public.notebook_records','DELETE') AND NOT has_table_privilege('codyhq_api','public.notebook_records','TRUNCATE')
   AND NOT has_table_privilege('codyhq_api','public.notebook_records','TRIGGER') AND NOT has_table_privilege('codyhq_api','public.notebook_records','REFERENCES')
   AND NOT has_table_privilege('codyhq_api','public.notebook_records','UPDATE')"
claim "notebook_records: UPDATE only on data, search, updated_at, deleted_at (not id, collection, created_at)" \
  "has_column_privilege('codyhq_api','public.notebook_records','data','UPDATE') AND has_column_privilege('codyhq_api','public.notebook_records','search','UPDATE')
   AND has_column_privilege('codyhq_api','public.notebook_records','updated_at','UPDATE') AND has_column_privilege('codyhq_api','public.notebook_records','deleted_at','UPDATE')
   AND NOT has_column_privilege('codyhq_api','public.notebook_records','id','UPDATE') AND NOT has_column_privilege('codyhq_api','public.notebook_records','collection','UPDATE')
   AND NOT has_column_privilege('codyhq_api','public.notebook_records','created_at','UPDATE')"
claim "notebook_audit: INSERT and nothing else (no SELECT, UPDATE, DELETE, TRUNCATE)" \
  "has_table_privilege('codyhq_api','public.notebook_audit','INSERT') AND NOT has_any_column_privilege('codyhq_api','public.notebook_audit','SELECT,UPDATE,REFERENCES')
   AND NOT has_table_privilege('codyhq_api','public.notebook_audit','DELETE,TRUNCATE,TRIGGER')"
claim "mailbox: SELECT yes; INSERT, DELETE, TRUNCATE no; UPDATE only on read_at" \
  "has_table_privilege('codyhq_api','public.mailbox','SELECT') AND NOT has_table_privilege('codyhq_api','public.mailbox','INSERT')
   AND NOT has_table_privilege('codyhq_api','public.mailbox','DELETE,TRUNCATE,TRIGGER,REFERENCES') AND NOT has_table_privilege('codyhq_api','public.mailbox','UPDATE')
   AND has_column_privilege('codyhq_api','public.mailbox','read_at','UPDATE')
   AND NOT (has_column_privilege('codyhq_api','public.mailbox','ts','UPDATE') OR has_column_privilege('codyhq_api','public.mailbox','source','UPDATE')
         OR has_column_privilege('codyhq_api','public.mailbox','severity','UPDATE') OR has_column_privilege('codyhq_api','public.mailbox','title','UPDATE')
         OR has_column_privilege('codyhq_api','public.mailbox','body_scrubbed','UPDATE') OR has_column_privilege('codyhq_api','public.mailbox','link','UPDATE'))"
claim "the other roles: codyhq_app has nothing on the notebook tables; codyhq_ro can only SELECT them" \
  "NOT has_any_column_privilege('codyhq_app','public.notebook_records','SELECT,INSERT,UPDATE') AND NOT has_any_column_privilege('codyhq_app','public.notebook_audit','SELECT,INSERT,UPDATE')
   AND has_table_privilege('codyhq_ro','public.notebook_records','SELECT') AND NOT has_table_privilege('codyhq_ro','public.notebook_records','INSERT')
   AND NOT has_any_column_privilege('codyhq_ro','public.notebook_records','UPDATE') AND NOT has_any_column_privilege('codyhq_ro','public.notebook_audit','INSERT,UPDATE')"

# ---- 4. behaviour: what it can do ----------------------------------------------------------------------
REC="INSERT INTO notebook_records (collection, data, search) VALUES ('apiprobe', '{\"note\":\"synthetic\"}', to_tsvector('english','synthetic probe note'))"
ok API "api can insert a record, with a search vector computed in the statement" "$REC"
ok API "api can read it back, and search it" \
  "SELECT 1/(CASE WHEN (SELECT count(*) FROM notebook_records WHERE collection='apiprobe' AND search @@ websearch_to_tsquery('english','probe')) = 1 THEN 1 ELSE 0 END)"
ok API "api can update a record's data, search and updated_at" \
  "UPDATE notebook_records SET data = '{\"note\":\"changed\"}', search = to_tsvector('english','changed'), updated_at = now() WHERE collection='apiprobe'"
ok API "api can soft-delete (set deleted_at), and un-delete is just the same column" \
  "UPDATE notebook_records SET deleted_at = now(), updated_at = now() WHERE collection='apiprobe'"
ok API "api can append an audit row" \
  "INSERT INTO notebook_audit (collection, record_id, action) SELECT collection, id, 'create' FROM notebook_records WHERE collection='apiprobe'"
ok OWN "owner seeds a synthetic mailbox message" "INSERT INTO mailbox (source, severity, title, body_scrubbed) VALUES ('apiprobe','info','probe','body')"
ok API "api can read the mailbox" "SELECT count(*) FROM mailbox WHERE source='apiprobe'"
ok API "api can mark a mailbox message read" "UPDATE mailbox SET read_at = now() WHERE source='apiprobe'"

# ---- 5. behaviour: what it cannot do ---------------------------------------------------------------------
no API "api cannot DELETE a notebook record"                   "DELETE FROM notebook_records WHERE collection='apiprobe'"
no API "api cannot TRUNCATE notebook_records"                  "TRUNCATE notebook_records"
no API "api cannot change a record's collection"               "UPDATE notebook_records SET collection = 'apiprobe2' WHERE collection='apiprobe'"
no API "api cannot change a record's id"                       "UPDATE notebook_records SET id = gen_random_uuid() WHERE collection='apiprobe'"
no API "api cannot back-date created_at"                       "UPDATE notebook_records SET created_at = now() WHERE collection='apiprobe'"
no API "api cannot read the audit log"                         "SELECT count(*) FROM notebook_audit"
no API "api cannot rewrite or delete audit rows"               "UPDATE notebook_audit SET action = 'delete' WHERE collection='apiprobe'"
no API "api cannot delete audit rows"                          "DELETE FROM notebook_audit WHERE collection='apiprobe'"
no API "api cannot INSERT a mailbox message"                   "INSERT INTO mailbox (source, severity, title) VALUES ('apiprobe','info','x')"
no API "api cannot rewrite a mailbox message"                  "UPDATE mailbox SET title = 'x', body_scrubbed = 'y' WHERE source='apiprobe'"
no API "api cannot DELETE mailbox messages"                    "DELETE FROM mailbox WHERE source='apiprobe'"
no API "api cannot read transactions"                          "SELECT count(*) FROM transactions"
no API "api cannot read accounts"                              "SELECT count(*) FROM accounts"
no API "api cannot read categories or merchant_rules"          "SELECT count(*) FROM categories; SELECT count(*) FROM merchant_rules;"
no API "api cannot read imports or statement_balances"         "SELECT count(*) FROM imports; SELECT count(*) FROM statement_balances;"
no API "api cannot read payload_log"                           "SELECT count(*) FROM payload_log"
no API "api cannot read settings, agents or incidents"         "SELECT count(*) FROM settings; SELECT count(*) FROM agents; SELECT count(*) FROM incidents;"
no API "api cannot read schema_migrations"                     "SELECT count(*) FROM schema_migrations"
no API "api cannot write a transaction"                        "UPDATE transactions SET needs_review = true"
no API "api cannot write settings (kill switches)"             "INSERT INTO settings (key, value) VALUES ('apiprobe','x')"
no API "api cannot write payload_log"                          "INSERT INTO payload_log (purpose, payload, bytes, model) VALUES ('apiprobe','x',1,'x')"
no API "api cannot write incidents"                            "INSERT INTO incidents (agent, job, error_class, fingerprint) VALUES ('apiprobe','x','x','apiprobe-fp')"
no API "api cannot run DDL: CREATE TABLE"                      "CREATE TABLE public.api_probe_ddl (id int)"
no API "api cannot run DDL: CREATE TABLE in a temp schema"     "CREATE TEMP TABLE api_probe_tmp (id int)"
no API "api cannot ALTER a notebook table"                     "ALTER TABLE notebook_records ADD COLUMN x int"
no API "api cannot DROP a notebook table"                      "DROP TABLE notebook_audit"
no API "api cannot CREATE a role or a schema"                  "CREATE ROLE api_probe_role"
no API "api cannot GRANT itself anything"                      "GRANT SELECT ON transactions TO codyhq_api"
no API "api cannot become another role (SET ROLE codyhq_owner)" "SET ROLE codyhq_owner"
no API "api cannot become codyhq_app"                          "SET ROLE codyhq_app"
no API "api cannot become the bootstrap superuser"                    "SET ROLE codyhq_admin"
no API "api cannot read the password hashes"                   "SELECT rolpassword FROM pg_authid"

# constraints reject junk even from a role that may insert
no API "constraint: a collection name must be lower snake case" "INSERT INTO notebook_records (collection, data) VALUES ('Bad Name', '{}')"
no API "constraint: data must be a JSON object"                 "INSERT INTO notebook_records (collection, data) VALUES ('apiprobe', '[1,2]')"
no API "constraint: data over 16 KB is rejected"                "INSERT INTO notebook_records (collection, data) VALUES ('apiprobe', jsonb_build_object('x', repeat('a', 17000)))"
no API "constraint: audit action must be create, update or delete" "INSERT INTO notebook_audit (collection, record_id, action) VALUES ('apiprobe', gen_random_uuid(), 'purge')"

# the other roles cannot use the notebook either
ok RO  "ro (agents) can read notebook records"                  "SELECT count(*) FROM notebook_records"
no RO  "ro cannot write notebook records"                       "$REC"
no APP "app cannot read the notebook"                           "SELECT count(*) FROM notebook_records"
no APP "app cannot write the notebook"                          "$REC"

# ---- 6. no probe data left -----------------------------------------------------------------------------------
cleanup
ok OWN "cleanup left zero probe rows" \
  "SELECT 1/(CASE WHEN (SELECT count(*) FROM notebook_records WHERE collection='apiprobe')
                      + (SELECT count(*) FROM notebook_audit WHERE collection='apiprobe')
                      + (SELECT count(*) FROM mailbox WHERE source='apiprobe') = 0 THEN 1 ELSE 0 END)"

echo "----"
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED ($N checks)"; else echo "$FAILS FAILED of $N"; exit 1; fi
