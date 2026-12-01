-- The HQ API's database role. Idempotent: creates the role on a fresh volume (called by 00-bootstrap.sh) and, on a database
-- that already exists, creates it or rotates its password (db/ensure-api-role.sh). Table privileges are NOT here: they
-- are granted by the migration that creates each table (db/migrations/004_notebook.sql), and they are the only ones it has.
-- The password comes from the container env (CODYHQ_API_DB_PASSWORD), never from this file.
\getenv api_pw CODYHQ_API_DB_PASSWORD

-- A missing or short password stops here (ON_ERROR_STOP) instead of creating a weak login.
SELECT 1 / (CASE WHEN length(:'api_pw') >= 24 THEN 1 ELSE 0 END) AS password_is_set \gset

SELECT format('CREATE ROLE codyhq_api LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', :'api_pw')
 WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codyhq_api') \gexec
SELECT format('ALTER ROLE codyhq_api WITH LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', :'api_pw')
 WHERE EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'codyhq_api') \gexec

-- Short statements: the API never needs a long one, and a stuck session must not hold a lock.
ALTER ROLE codyhq_api SET statement_timeout = '10s';
ALTER ROLE codyhq_api SET idle_in_transaction_session_timeout = '15s';

GRANT CONNECT ON DATABASE codyhq TO codyhq_api;
GRANT USAGE ON SCHEMA public TO codyhq_api;
-- No CREATE on the schema or the database, no TEMP (REVOKE ALL FROM PUBLIC in 010 removed it): no DDL.
