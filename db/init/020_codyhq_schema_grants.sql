-- Schema-level privileges in the codyhq database. Tables arrive via migrations (M1).
REVOKE ALL ON SCHEMA public FROM PUBLIC;
ALTER SCHEMA public OWNER TO codyhq_owner;
GRANT USAGE ON SCHEMA public TO codyhq_app, codyhq_ro;
-- No CREATE for app or ro: they cannot run DDL.

-- Any table codyhq_owner creates later is SELECT-able by codyhq_ro automatically.
-- codyhq_app gets NO default grants: each migration grants it exactly the DML it needs.
-- Sensitive tables (e.g. payload_log) can REVOKE SELECT from codyhq_ro in their migration.
ALTER DEFAULT PRIVILEGES FOR ROLE codyhq_owner IN SCHEMA public
  GRANT SELECT ON TABLES TO codyhq_ro;
ALTER DEFAULT PRIVILEGES FOR ROLE codyhq_owner IN SCHEMA public
  GRANT SELECT ON SEQUENCES TO codyhq_ro;
