#!/usr/bin/env bash
# Creates the codyhq_api login on a database that already exists (the init scripts only run on an empty volume), or
# rotates its password. Idempotent. Run on the VPS from the repo root, AFTER scripts/gen-env.sh --add-missing and
# `docker compose up -d codyhq-postgres` (so the container has CODYHQ_API_DB_PASSWORD), BEFORE db/migrate.sh apply.
#   db/ensure-api-role.sh
# The password is read inside the container from its own env: it never reaches this shell, a file or the output.
set -uo pipefail
C=codyhq-postgres
command -v docker >/dev/null || { echo "ERROR: docker not found" >&2; exit 1; }
docker inspect -f '{{.State.Running}}' "$C" 2>/dev/null | grep -qx true || { echo "ERROR: $C is not running" >&2; exit 1; }
docker exec "$C" sh -c 'test -n "$CODYHQ_API_DB_PASSWORD"' 2>/dev/null || {
  echo "ERROR: $C has no CODYHQ_API_DB_PASSWORD. Run scripts/gen-env.sh --add-missing, then: docker compose up -d codyhq-postgres" >&2; exit 1; }
if docker exec "$C" sh -c 'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d codyhq -f /sql/040_api_role.sql' >/dev/null; then
  echo "OK  codyhq_api role ready (created or password refreshed); table privileges come from db/migrate.sh apply"
else
  echo "FAIL  could not create or update codyhq_api" >&2; exit 1
fi
