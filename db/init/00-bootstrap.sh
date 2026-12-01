#!/bin/sh
# Runs once, on first start of an empty data directory (postgres image entrypoint).
# SQL files in /sql read passwords from the container env via psql \getenv.
set -eu

run() { # run <dbname> <sqlfile>
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$1" -f "/sql/$2"
}

run postgres 010_roles_and_dbs.sql
run codyhq   020_codyhq_schema_grants.sql
run n8n      030_n8n_grants.sql
run codyhq   040_api_role.sql
