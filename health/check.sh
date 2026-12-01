#!/usr/bin/env bash
# Out-of-band health check (runs from systemd, NOT from n8n, so it can report an n8n outage).
# Checks: codyhq containers, backup freshness, disk space.
# Emails only when the set of failing checks changes or 12h have passed; sends one recovery note.
# Usage: check.sh            normal run (silent when healthy)
#        check.sh --test-alert   send one test email and print ACCEPTED/FAILED
set -uo pipefail
umask 077

ROOT="${CODYHQ_ROOT:-/opt/codyhq}"
STATE="$ROOT/health/state"
ALERT="$ROOT/health/alert.py"
BACKUP_MAX_AGE_H=36
DISK_MAX_PCT=90
REALERT_S=$((12*3600))

if [ "${1:-}" = "--test-alert" ]; then
  printf 'Test alert from the Cody HQ health check on %s at %s.\nIf you can read this, out-of-band alerting works.\n' \
    "$(hostname)" "$(date -u '+%F %T UTC')" | "$ALERT" "TEST: alert path check (ignore)"
  exit $?
fi

failing=()

pg_health="$(docker inspect -f '{{.State.Health.Status}}' codyhq-postgres 2>/dev/null || echo missing)"
[ "$pg_health" = "healthy" ] || failing+=("codyhq-postgres not healthy ($pg_health)")

n8n_state="$(docker inspect -f '{{.State.Status}}' codyhq-n8n 2>/dev/null || echo missing)"
[ "$n8n_state" = "running" ] || failing+=("codyhq-n8n not running ($n8n_state)")

marker="$ROOT/backup/out/.last_success"
if [ -f "$marker" ]; then
  age_h=$(( ( $(date +%s) - $(cat "$marker") ) / 3600 ))
  [ "$age_h" -le "$BACKUP_MAX_AGE_H" ] || failing+=("last successful backup is ${age_h}h old (limit ${BACKUP_MAX_AGE_H}h)")
else
  failing+=("no backup success marker")
fi

disk_pct="$(df --output=pcent "$ROOT" | tail -1 | tr -dc '0-9')"
[ "${disk_pct:-100}" -lt "$DISK_MAX_PCT" ] || failing+=("disk ${disk_pct}% full (limit ${DISK_MAX_PCT}%)")

now="$(date +%s)"
prev_fp=""; prev_ts=0
if [ -f "$STATE" ]; then read -r prev_fp prev_ts < "$STATE" || true; fi
prev_ts="${prev_ts:-0}"

if [ "${#failing[@]}" -eq 0 ]; then
  if [ -n "$prev_fp" ] && [ "$prev_fp" != "OK" ]; then
    # Recovering from a reported failure: state goes back to OK only once the recovery
    # mail was accepted. If the send fails, the failure fingerprint stays and the next
    # healthy run retries it.
    if printf 'All checks are passing again at %s.\n' "$(date -u '+%F %T UTC')" \
         | "$ALERT" "RECOVERED: all checks passing" >/dev/null; then
      echo "OK $now" > "$STATE"
    fi
    exit 0
  fi
  echo "OK $now" > "$STATE"
  exit 0
fi

fp="$(printf '%s\n' "${failing[@]}" | sha256sum | cut -c1-16)"
if [ "$fp" != "$prev_fp" ] || [ $((now - prev_ts)) -ge "$REALERT_S" ]; then
  # Record state only if the mail was accepted, so a failed send is retried next run.
  if { printf 'Health check failed on %s at %s:\n\n' "$(hostname)" "$(date -u '+%F %T UTC')"
       printf -- '- %s\n' "${failing[@]}"
       printf '\nThis is a read-only report. Nothing was changed automatically.\n'; } \
     | "$ALERT" "CRITICAL: ${#failing[@]} check(s) failing" >/dev/null; then
    echo "$fp $now" > "$STATE"
  fi
fi
printf 'FAILING: %s\n' "${failing[@]}" >&2
exit 1
