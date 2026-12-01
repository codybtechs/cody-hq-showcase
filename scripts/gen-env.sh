#!/usr/bin/env bash
# Generates /opt/codyhq/.env with random secrets. Prints no values.
#   scripts/gen-env.sh [FILE]                    create FILE (default /opt/codyhq/.env); refuses to overwrite
#   scripts/gen-env.sh --add-missing [FILE]      append ONLY the generated secrets FILE does not have yet (for a .env that
#                                                 predates a new service); never changes or prints an existing value
# No `set -x`, no value is ever echoed. Output is the mode and variable NAMES only.
set -euo pipefail
umask 077

ADD_MISSING=0
if [ "${1:-}" = "--add-missing" ]; then ADD_MISSING=1; shift; fi
ENV_FILE="${1:-/opt/codyhq/.env}"
TS_IP="${TAILSCALE_IP:-CHANGE_ME}"   # your Tailscale IPv4 (tailscale ip -4)

# Alphanumeric only, so values are safe in SQL, URLs and compose env files.
gen() { openssl rand -base64 64 | tr -dc 'A-Za-z0-9' | cut -c1-"$1"; }

# Generated secrets added after the first release of this script: NAME:LENGTH. --add-missing appends exactly these.
LATER=("CODYHQ_API_DB_PASSWORD:40")

if [ "$ADD_MISSING" -eq 1 ]; then
  [ -f "$ENV_FILE" ] || { echo "refusing: $ENV_FILE does not exist (run without --add-missing to create it)" >&2; exit 1; }
  added=()
  for spec in "${LATER[@]}"; do
    name="${spec%%:*}"; len="${spec##*:}"
    if ! grep -q "^${name}=" "$ENV_FILE"; then
      # keep the file line-oriented even if it did not end with a newline
      [ -z "$(tail -c1 "$ENV_FILE")" ] || printf '\n' >> "$ENV_FILE"
      printf '%s=%s\n' "$name" "$(gen "$len")" >> "$ENV_FILE"
      added+=("$name")
    fi
  done
  chmod 600 "$ENV_FILE"
  stat -c 'mode=%a owner=%U file=%n' "$ENV_FILE"
  if [ "${#added[@]}" -gt 0 ]; then printf 'added: %s\n' "${added[*]}"; else echo "added: nothing (all generated secrets already present)"; fi
  exit 0
fi

if [ -e "$ENV_FILE" ]; then
  echo "refusing: $ENV_FILE already exists (use --add-missing to append new secrets to it)" >&2
  exit 1
fi

tmp="$(mktemp "${ENV_FILE}.XXXXXX")"
trap 'rm -f "$tmp"' EXIT

{
  printf 'TAILSCALE_IP=%s\n' "$TS_IP"
  printf 'N8N_PORT=5679\n\n'
  printf 'POSTGRES_USER=codyhq_admin\n'
  printf 'POSTGRES_PASSWORD=%s\n' "$(gen 40)"
  printf 'CODYHQ_OWNER_PASSWORD=%s\n' "$(gen 40)"
  printf 'CODYHQ_APP_PASSWORD=%s\n' "$(gen 40)"
  printf 'CODYHQ_RO_PASSWORD=%s\n' "$(gen 40)"
  printf 'CODYHQ_API_DB_PASSWORD=%s\n' "$(gen 40)"
  printf 'N8N_DB_PASSWORD=%s\n' "$(gen 40)"
  printf 'N8N_ENCRYPTION_KEY=%s\n' "$(gen 48)"
  printf 'CODYHQ_API_TOKEN=%s\n\n' "$(gen 64)"
  printf 'MAIL_HOST=CHANGE_ME\n'
  printf 'MAIL_PORT=587\n'
  printf 'MAIL_USER=CHANGE_ME\n'
  printf 'MAIL_PASSWORD=CHANGE_ME\n'
  printf 'ALERT_TO=CHANGE_ME\n\n'
  printf 'ANTHROPIC_API_KEY=CHANGE_ME\n'
} > "$tmp"

chmod 600 "$tmp"
mv "$tmp" "$ENV_FILE"
trap - EXIT

# Report mode and variable NAMES only.
stat -c 'mode=%a owner=%U file=%n' "$ENV_FILE"
cut -d= -f1 "$ENV_FILE" | grep -v '^$'
