#!/usr/bin/env bash
# M1 acceptance: grants and constraints on the MIGRATED schema (001 core, 002 platform, 003 suggestions, 004 notebook).
# The API role's own proof is tests/api/roles_api.sh (`codyhq-test api`).
# Run on the VPS AFTER `db/migrate.sh apply`, via `codyhq-test schema` (or directly as root).
# Companion to tests/m0/roles.sh (which proves the roles themselves); this proves what each role can do
# to each real table. Prints PASS/FAIL per check only: no passwords, no query results.
#
# Caveat: a "cannot" check passes on ANY error, so each is paired with a same-shaped "can" check above it;
# a probe row that failed to seed shows up as a FAIL there, not as a silent PASS here.
# Data: a handful of synthetic probe rows, all tagged 'm1probe', inserted as the roles under test and
# removed by codyhq_owner on exit. Identity counters advance (harmless). Nothing real is read or written.
set -uo pipefail

C=codyhq-postgres
FAILS=0; N=0
trap cleanup EXIT

# pg <role> <password-env-var-in-container> <sql>  -> exit 0 if every statement succeeded.
# One psql session per call, SQL on stdin; stdout and stderr discarded (we only want the verdict).
pg() {
  printf '%s\n' "$3" | docker exec -i -e PW_VAR="$2" -e PGU="$1" "$C" sh -c \
    'PGPASSWORD="$(printenv "$PW_VAR")" psql -X -q -v ON_ERROR_STOP=1 -h codyhq-postgres -U "$PGU" -d codyhq -f -' \
    >/dev/null 2>&1
}
OWN()  { pg codyhq_owner CODYHQ_OWNER_PASSWORD "$1"; }
APP()  { pg codyhq_app   CODYHQ_APP_PASSWORD   "$1"; }
RO()   { pg codyhq_ro    CODYHQ_RO_PASSWORD    "$1"; }
pass() { N=$((N+1)); echo "PASS  $1"; }
fail() { N=$((N+1)); echo "FAIL  $1"; FAILS=$((FAILS+1)); }
ok()   { local who="$1" label="$2" sql="$3"; if "$who" "$sql"; then pass "$label"; else fail "$label"; fi; }
no()   { local who="$1" label="$2" sql="$3"; if "$who" "$sql"; then fail "$label"; else pass "$label"; fi; }

cleanup() {
  OWN "DELETE FROM category_suggestions WHERE model = 'm1probe';
DELETE FROM transactions WHERE dedupe_key LIKE 'm1probe-%';
DELETE FROM statement_balances WHERE account_id IN (SELECT id FROM accounts WHERE institution = 'm1probe');
DELETE FROM merchant_rules WHERE pattern = 'm1probe-pattern';
DELETE FROM imports WHERE adapter = 'm1probe';
DELETE FROM accounts WHERE institution = 'm1probe';
DELETE FROM categories WHERE name = 'm1probe';
DELETE FROM payload_log WHERE purpose = 'm1probe';
DELETE FROM agents WHERE slug = 'm1probe';
DELETE FROM departments WHERE slug = 'm1probe';
DELETE FROM settings WHERE key = 'm1probe';
DELETE FROM mailbox WHERE source = 'm1probe';
DELETE FROM incidents WHERE agent = 'm1probe';" || true
}

# ---- 0. the schema is there ----------------------------------------------------------------------
ok OWN "migrations 001 to 004 are recorded in schema_migrations" \
  "SELECT 1/(CASE WHEN (SELECT count(*) FROM public.schema_migrations WHERE version IN (1,2,3,4)) = 4 THEN 1 ELSE 0 END)"
ok OWN "all 16 expected tables exist" \
  "SELECT 1/(CASE WHEN (SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename IN
     ('accounts','imports','categories','transactions','merchant_rules','statement_balances',
      'payload_log','departments','agents','settings','mailbox','incidents','homestead_features',
      'category_suggestions','notebook_records','notebook_audit')) = 16 THEN 1 ELSE 0 END)"
cleanup   # leftovers from an interrupted run

# ---- 1. catalog: privileges as they actually are (independent of read-only session settings) ---------
ok OWN "no role but the owner holds DELETE, TRUNCATE, TRIGGER or REFERENCES on any public table" \
  "DO \$\$ DECLARE r record; BEGIN
     FOR r IN SELECT c.relname, x.rolname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              CROSS JOIN (VALUES ('codyhq_app'),('codyhq_ro')) AS x(rolname)
              WHERE n.nspname='public' AND c.relkind='r' LOOP
       IF has_table_privilege(r.rolname, 'public.'||r.relname, 'DELETE')
          OR has_table_privilege(r.rolname, 'public.'||r.relname, 'TRUNCATE')
          OR has_table_privilege(r.rolname, 'public.'||r.relname, 'TRIGGER')
          OR has_table_privilege(r.rolname, 'public.'||r.relname, 'REFERENCES') THEN
         RAISE EXCEPTION 'violation';
       END IF;
     END LOOP; END \$\$"
ok OWN "codyhq_ro holds no INSERT/UPDATE (table or column level) on any public table" \
  "DO \$\$ DECLARE r record; BEGIN
     FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='public' AND c.relkind='r' LOOP
       IF has_table_privilege('codyhq_ro', 'public.'||r.relname, 'INSERT')
          OR has_any_column_privilege('codyhq_ro', 'public.'||r.relname, 'UPDATE') THEN
         RAISE EXCEPTION 'violation';
       END IF;
     END LOOP; END \$\$"
ok OWN "codyhq_app holds no table-wide UPDATE anywhere (column-level only)" \
  "DO \$\$ DECLARE r record; BEGIN
     FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='public' AND c.relkind='r' LOOP
       IF has_table_privilege('codyhq_app', 'public.'||r.relname, 'UPDATE') THEN RAISE EXCEPTION 'violation'; END IF;
     END LOOP; END \$\$"
ok OWN "codyhq_ro can SELECT every table except payload_log" \
  "DO \$\$ DECLARE r record; BEGIN
     FOR r IN SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
              WHERE n.nspname='public' AND c.relkind='r' AND c.relname <> 'payload_log' LOOP
       IF NOT has_table_privilege('codyhq_ro', 'public.'||r.relname, 'SELECT') THEN RAISE EXCEPTION 'violation'; END IF;
     END LOOP;
     IF has_table_privilege('codyhq_ro', 'public.payload_log', 'SELECT')
        OR has_any_column_privilege('codyhq_ro', 'public.payload_log', 'SELECT') THEN RAISE EXCEPTION 'violation'; END IF;
   END \$\$"
ok OWN "codyhq_app has no privilege at all on schema_migrations" \
  "SELECT 1/(CASE WHEN has_any_column_privilege('codyhq_app','public.schema_migrations','SELECT,INSERT,UPDATE,REFERENCES') THEN 0 ELSE 1 END)"
ok OWN "immutable columns are not app-updatable (raw_description, dedupe_key, payload, budget_cents_month)" \
  "SELECT 1/(CASE WHEN has_column_privilege('codyhq_app','public.transactions','raw_description','UPDATE')
                    OR has_column_privilege('codyhq_app','public.transactions','dedupe_key','UPDATE')
                    OR has_column_privilege('codyhq_app','public.transactions','account_id','UPDATE')
                    OR has_column_privilege('codyhq_app','public.transactions','amount_cents','UPDATE')
                    OR has_column_privilege('codyhq_app','public.transactions','posted_date','UPDATE')
                    OR has_column_privilege('codyhq_app','public.transactions','status','UPDATE')
                    OR has_column_privilege('codyhq_app','public.payload_log','payload','UPDATE')
                    OR has_column_privilege('codyhq_app','public.agents','budget_cents_month','UPDATE') THEN 0 ELSE 1 END)"
ok OWN "no DELETE-capable path: PUBLIC has no privileges on any public table" \
  "SELECT 1/(CASE WHEN EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace,
                               aclexplode(c.relacl) a
                               WHERE n.nspname='public' AND c.relkind='r' AND a.grantee = 0) THEN 0 ELSE 1 END)"

# ---- 2. behaviour, synthetic probe rows -------------------------------------------------------------
ok OWN "owner seeds probe account, import, category" \
  "INSERT INTO accounts (name, institution, kind, owner, adapter) VALUES ('probe','m1probe','checking','cody','probe');
   INSERT INTO imports (account_id, adapter, file_sha256, filename) SELECT id,'m1probe',repeat('0',64),'probe' FROM accounts WHERE institution='m1probe';
   INSERT INTO categories (name, grp, is_spend) VALUES ('m1probe','variable',true);"

TX() { echo "INSERT INTO transactions (account_id, import_id, posted_date, status, amount_cents, raw_description, owner, dedupe_key, occurrence_idx)
   SELECT a.id, i.id, DATE '2000-01-02', 'posted', -1234, 'M1PROBE SYNTHETIC', 'cody', 'm1probe-k1', $1
   FROM accounts a JOIN imports i ON i.account_id = a.id WHERE a.institution='m1probe'"; }

ok RO "ro can read ledger tables"                        "SELECT count(*) FROM transactions; SELECT count(*) FROM accounts;"
no RO "ro cannot INSERT a transaction"                   "$(TX 1)"
ok APP "app can INSERT a transaction"                    "$(TX 1)"
no APP "app cannot repeat the same dedupe key + occurrence (DB-enforced idempotency)" "$(TX 1)"
ok APP "app can add occurrence 2 of the same key (same-day identical rows are real)" "$(TX 2)"
ok APP "app can recategorize and flag a transaction" \
  "UPDATE transactions SET category_id = (SELECT id FROM categories WHERE name='m1probe'), needs_review = true, review_reason = 'probe' WHERE dedupe_key = 'm1probe-k1' AND occurrence_idx = 1"
ok APP "app can update the other classification columns (merchant_norm, kind, owner, tags)" \
  "UPDATE transactions SET merchant_norm = 'probe', kind = 'spend', owner = 'joint', tags = ARRAY['probe'], needs_review = false, review_reason = NULL WHERE dedupe_key = 'm1probe-k1' AND occurrence_idx = 1"
no APP "app cannot change amount_cents (would freeze dedupe_key)"  "UPDATE transactions SET amount_cents = -1300 WHERE dedupe_key = 'm1probe-k1'"
no APP "app cannot change posted_date (would freeze dedupe_key)"  "UPDATE transactions SET posted_date = DATE '2000-01-03' WHERE dedupe_key = 'm1probe-k1'"
no APP "app cannot change status (no pending rows are stored)"    "UPDATE transactions SET status = 'pending' WHERE dedupe_key = 'm1probe-k1'"
no APP "app cannot change import_id"                              "UPDATE transactions SET import_id = import_id WHERE dedupe_key = 'm1probe-k1'"
no APP "re-insert of an existing (account, dedupe_key, occurrence_idx) with different amount/date is rejected" \
  "INSERT INTO transactions (account_id, import_id, posted_date, status, amount_cents, raw_description, owner, dedupe_key, occurrence_idx)
   SELECT a.id, i.id, DATE '2000-01-09', 'posted', -9999, 'M1PROBE SYNTHETIC OTHER', 'cody', 'm1probe-k1', 1
   FROM accounts a JOIN imports i ON i.account_id = a.id WHERE a.institution='m1probe'"
no APP "app cannot rewrite raw_description"              "UPDATE transactions SET raw_description = 'x' WHERE dedupe_key = 'm1probe-k1'"
no APP "app cannot rewrite dedupe_key"                   "UPDATE transactions SET dedupe_key = 'm1probe-zz' WHERE dedupe_key = 'm1probe-k1'"
no APP "app cannot DELETE a transaction"                 "DELETE FROM transactions WHERE dedupe_key = 'm1probe-k1'"
no APP "app cannot TRUNCATE transactions"                "TRUNCATE transactions"
no APP "app cannot INSERT an account (owner-managed)"    "INSERT INTO accounts (name, institution, kind, owner, adapter) VALUES ('x','m1probe','checking','cody','x')"
no APP "app cannot INSERT a category (owner-managed)"    "INSERT INTO categories (name, grp, is_spend) VALUES ('m1probe2','variable',true)"

# constraints reject junk even from a role that may insert
BADTX() { echo "INSERT INTO transactions (account_id, import_id, posted_date, status, amount_cents, raw_description, owner, kind, needs_review, dedupe_key, occurrence_idx)
   SELECT a.id, i.id, $1, 'posted', -1, 'M1PROBE SYNTHETIC', $2, $3, false, 'm1probe-bad', 1
   FROM accounts a JOIN imports i ON i.account_id = a.id WHERE a.institution='m1probe'"; }
no APP "constraint: NULL date without needs_review rejected"  "$(BADTX NULL "'cody'" "'spend'")"
no APP "constraint: unknown owner rejected"                   "$(BADTX "DATE '2000-01-02'" "'mallory'" "'spend'")"
no APP "constraint: unknown kind rejected"                    "$(BADTX "DATE '2000-01-02'" "'cody'" "'bogus'")"

# imports bookkeeping
ok APP "app can open and finalize an import row" \
  "INSERT INTO imports (account_id, adapter, file_sha256, filename) SELECT id,'m1probe',repeat('1',64),'probe2' FROM accounts WHERE institution='m1probe';
   UPDATE imports SET rows_read = 3, rows_inserted = 2, rows_skipped = 1, status = 'complete' WHERE adapter='m1probe' AND filename='probe2'"
no APP "app cannot change an import's file hash"             "UPDATE imports SET file_sha256 = repeat('2',64) WHERE adapter='m1probe'"
no APP "app cannot DELETE an import"                         "DELETE FROM imports WHERE adapter='m1probe'"
ok APP "app can enter a statement balance"                   "INSERT INTO statement_balances (account_id, as_of, ending_balance_cents) SELECT id, DATE '2000-01-31', 100 FROM accounts WHERE institution='m1probe'"
no APP "app cannot alter a statement balance (owner correction only)" "UPDATE statement_balances SET ending_balance_cents = 1 WHERE account_id IN (SELECT id FROM accounts WHERE institution='m1probe')"

# rules
ok APP "app can write a review rule and bump hit_count" \
  "INSERT INTO merchant_rules (pattern, match_type, source) VALUES ('m1probe-pattern','contains','review');
   UPDATE merchant_rules SET hit_count = hit_count + 1 WHERE pattern = 'm1probe-pattern'"
no APP "app cannot repoint a rule (pattern is owner-only)"   "UPDATE merchant_rules SET pattern = 'x' WHERE pattern = 'm1probe-pattern'"

# merchant_rules.amount_sign (003)
ok APP "app can write a rule with an amount_sign" \
  "INSERT INTO merchant_rules (pattern, match_type, source, amount_sign) VALUES ('m1probe-pattern','exact','review','positive')"
no APP "constraint: amount_sign must be positive or negative" \
  "INSERT INTO merchant_rules (pattern, match_type, source, amount_sign) VALUES ('m1probe-pattern','regex','review','both')"
no APP "app cannot change a rule's amount_sign afterwards" "UPDATE merchant_rules SET amount_sign = 'negative' WHERE pattern = 'm1probe-pattern'"

# category_suggestions (003)
SUG() { echo "INSERT INTO category_suggestions (transaction_id, category_id, kind, confidence, rationale, model)
   SELECT t.id, (SELECT id FROM categories WHERE name='m1probe'), $1, $2, $3, 'm1probe' FROM transactions t WHERE t.dedupe_key = 'm1probe-k1' AND t.occurrence_idx = $4"; }
ok APP "app can insert a suggestion"                          "$(SUG "'spend'" 0.85 "'synthetic'" 1)"
no APP "one suggestion per (transaction, model)"              "$(SUG "'spend'" 0.85 "'synthetic'" 1)"
no APP "constraint: confidence above 1 rejected"              "$(SUG "'spend'" 1.5 "'x'" 2)"
no APP "constraint: unknown kind rejected"                    "$(SUG "'bogus'" 0.5 "'x'" 2)"
no APP "constraint: rationale over 120 characters rejected"   "$(SUG "'spend'" 0.5 "repeat('x',121)" 2)"
ok APP "app can mark a suggestion accepted"                   "UPDATE category_suggestions SET status = 'accepted', reviewed_at = now() WHERE model = 'm1probe'"
no APP "constraint: unknown status rejected"                  "UPDATE category_suggestions SET status = 'applied' WHERE model = 'm1probe'"
no APP "app cannot rewrite a suggestion's category"           "UPDATE category_suggestions SET category_id = category_id WHERE model = 'm1probe'"
no APP "app cannot rewrite a suggestion's confidence"         "UPDATE category_suggestions SET confidence = 0.99 WHERE model = 'm1probe'"
no APP "app cannot rewrite a suggestion's rationale"          "UPDATE category_suggestions SET rationale = 'x' WHERE model = 'm1probe'"
no APP "app cannot DELETE a suggestion"                       "DELETE FROM category_suggestions WHERE model = 'm1probe'"
ok RO  "ro can read suggestions"                              "SELECT count(*) FROM category_suggestions"
no RO  "ro cannot insert a suggestion"                        "$(SUG "'spend'" 0.5 "'x'" 1)"
no RO  "ro cannot change a suggestion's status"               "UPDATE category_suggestions SET status = 'rejected' WHERE model = 'm1probe'"

# payload_log: append-only evidence
ok APP "app can append to payload_log"                       "INSERT INTO payload_log (purpose, payload, bytes, model) VALUES ('m1probe','synthetic text',14,'probe')"
ok APP "app can fill in token and cost numbers"              "UPDATE payload_log SET tokens_in = 1, tokens_out = 1, cost_micro = 1 WHERE purpose = 'm1probe'"
no APP "app cannot edit what was sent"                       "UPDATE payload_log SET payload = 'x' WHERE purpose = 'm1probe'"
no APP "app cannot DELETE payload_log rows"                  "DELETE FROM payload_log WHERE purpose = 'm1probe'"
ok APP "app can read payload_log (audit view goes through the API)" "SELECT count(*) FROM payload_log"
no RO  "ro (agents) cannot read payload_log"                 "SELECT count(*) FROM payload_log"
no RO  "ro cannot read even one column of payload_log"       "SELECT purpose FROM payload_log"

# manifest, kill switches, budgets
ok OWN "owner seeds probe department and agent" \
  "INSERT INTO departments (slug, name) VALUES ('m1probe','probe');
   INSERT INTO agents (department_id, slug, name, budget_cents_month) SELECT id,'m1probe','probe',500 FROM departments WHERE slug='m1probe'"
ok APP "app can flip a department kill switch"               "UPDATE departments SET enabled = false WHERE slug = 'm1probe'"
ok APP "app can flip an agent kill switch and record spend"  "UPDATE agents SET enabled = false, spent_cents_month = 7 WHERE slug = 'm1probe'"
no APP "app cannot raise an agent budget"                    "UPDATE agents SET budget_cents_month = 999999 WHERE slug = 'm1probe'"
no APP "app cannot create agents (manifest is owner-managed)" "INSERT INTO agents (department_id, slug, name) SELECT id,'m1probe2','x' FROM departments WHERE slug='m1probe'"
no APP "app cannot rename a department"                      "UPDATE departments SET name = 'x' WHERE slug = 'm1probe'"
no APP "app cannot DELETE an agent"                          "DELETE FROM agents WHERE slug = 'm1probe'"
no RO  "ro cannot flip a kill switch"                        "UPDATE agents SET enabled = true WHERE slug = 'm1probe'"

# settings
ok APP "app can create and change a setting"                 "INSERT INTO settings (key, value) VALUES ('m1probe','a'); UPDATE settings SET value = 'b' WHERE key = 'm1probe'"
no APP "app cannot rename a setting key"                     "UPDATE settings SET key = 'm1probe2' WHERE key = 'm1probe'"
no APP "app cannot DELETE a setting"                         "DELETE FROM settings WHERE key = 'm1probe'"

# mailbox
ok APP "app can post and mark-read a mailbox message"        "INSERT INTO mailbox (source, severity, title) VALUES ('m1probe','info','probe'); UPDATE mailbox SET read_at = now() WHERE source = 'm1probe'"
no APP "app cannot rewrite a mailbox message"                "UPDATE mailbox SET title = 'x', body_scrubbed = 'y' WHERE source = 'm1probe'"
no APP "constraint: unknown severity rejected"               "INSERT INTO mailbox (source, severity, title) VALUES ('m1probe','panic','probe')"
no APP "app cannot DELETE mailbox messages"                  "DELETE FROM mailbox WHERE source = 'm1probe'"

# incidents: fingerprint dedupe is a database rule
ok APP "app can open an incident"                            "INSERT INTO incidents (agent, job, error_class, fingerprint) VALUES ('m1probe','probe','probe','m1probe-fp')"
no APP "second open incident with the same fingerprint rejected" "INSERT INTO incidents (agent, job, error_class, fingerprint) VALUES ('m1probe','probe','probe','m1probe-fp')"
ok APP "app can bump count and resolve"                      "UPDATE incidents SET count = count + 1, status = 'resolved' WHERE fingerprint = 'm1probe-fp'"
ok APP "after resolve, the same fingerprint may open again"  "INSERT INTO incidents (agent, job, error_class, fingerprint) VALUES ('m1probe','probe','probe','m1probe-fp')"
no APP "app cannot change an incident's fingerprint"         "UPDATE incidents SET fingerprint = 'x' WHERE agent = 'm1probe'"

# homestead: created empty, owner-managed
no APP "app cannot write homestead_features"                 "INSERT INTO homestead_features (type, label, status) VALUES ('m1probe','x','planned')"

# ---- 3. no migration state or probe data leaks ----------------------------------------------------------
no APP "app cannot read schema_migrations"                   "SELECT * FROM schema_migrations"
no APP "app cannot write schema_migrations"                  "INSERT INTO schema_migrations (version, name, sha256) VALUES (99,'x',repeat('0',64))"
no RO  "ro cannot write schema_migrations"                   "INSERT INTO schema_migrations (version, name, sha256) VALUES (99,'x',repeat('0',64))"

cleanup
ok OWN "cleanup left zero probe rows" \
  "SELECT 1/(CASE WHEN (SELECT count(*) FROM transactions WHERE dedupe_key LIKE 'm1probe-%')
                      + (SELECT count(*) FROM accounts WHERE institution='m1probe')
                      + (SELECT count(*) FROM payload_log WHERE purpose='m1probe')
                      + (SELECT count(*) FROM agents WHERE slug='m1probe')
                      + (SELECT count(*) FROM category_suggestions WHERE model='m1probe')
                      + (SELECT count(*) FROM settings WHERE key='m1probe')
                      + (SELECT count(*) FROM mailbox WHERE source='m1probe')
                      + (SELECT count(*) FROM incidents WHERE agent='m1probe') = 0 THEN 1 ELSE 0 END)"

echo "----"
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED ($N checks)"; else echo "$FAILS FAILED of $N"; exit 1; fi
