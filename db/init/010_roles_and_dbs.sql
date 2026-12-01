-- Roles and databases. Passwords come from the container env, never from this file.
\getenv owner_pw CODYHQ_OWNER_PASSWORD
\getenv app_pw   CODYHQ_APP_PASSWORD
\getenv ro_pw    CODYHQ_RO_PASSWORD
\getenv n8n_pw   N8N_DB_PASSWORD

-- codyhq_owner: migrations only (DDL). Owns the schema objects.
CREATE ROLE codyhq_owner LOGIN PASSWORD :'owner_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- codyhq_app: DML on specific tables the API needs (granted per table in migrations). No DDL.
CREATE ROLE codyhq_app LOGIN PASSWORD :'app_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

-- codyhq_ro: SELECT only. Used by every agent and by read endpoints.
CREATE ROLE codyhq_ro LOGIN PASSWORD :'ro_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
-- Defense in depth: even if a write grant slipped in, sessions are read-only.
ALTER ROLE codyhq_ro SET default_transaction_read_only = on;
ALTER ROLE codyhq_ro SET statement_timeout = '30s';

-- n8n gets its own role and its own database; it never sees codyhq data.
CREATE ROLE n8n_app LOGIN PASSWORD :'n8n_pw'
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

CREATE DATABASE codyhq OWNER codyhq_owner ENCODING 'UTF8';
CREATE DATABASE n8n    OWNER n8n_app      ENCODING 'UTF8';

-- Nobody connects by default; grant explicitly.
REVOKE ALL ON DATABASE codyhq FROM PUBLIC;
REVOKE ALL ON DATABASE n8n    FROM PUBLIC;
REVOKE ALL ON DATABASE postgres FROM PUBLIC;
GRANT CONNECT ON DATABASE codyhq TO codyhq_owner, codyhq_app, codyhq_ro;
GRANT CONNECT ON DATABASE n8n    TO n8n_app;
