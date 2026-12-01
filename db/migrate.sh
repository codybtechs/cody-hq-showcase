#!/usr/bin/env bash
# Migration runner for the codyhq database. Runs on the VPS host; talks to the codyhq-postgres container.
#   db/migrate.sh check    offline: lint db/migrations/*.sql (names, order, forbidden statements). No DB access.
#   db/migrate.sh status   show applied / pending / drifted. Read-only.
#   db/migrate.sh apply    apply pending migrations in order, each in ONE transaction, as codyhq_owner.
#
# Rules it enforces:
#  - files are NNN_name.sql, contiguous from 001, applied strictly in order, never edited after applying
#    (sha256 is recorded; a changed applied file aborts the run).
#  - the file and its schema_migrations row commit together or not at all.
#  - the password is read inside the container from its own env; it never reaches this shell or any file.
#  - prints names, counts and PASS/FAIL only. Migrations contain schema, never data.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DIR="${MIGRATIONS_DIR:-$ROOT/db/migrations}"
C=codyhq-postgres
LOCK_KEY=7340001   # arbitrary constant; serialises concurrent runners

die() { echo "ERROR: $*" >&2; exit 1; }

# ---- offline lint ---------------------------------------------------------------------------
lint() {
  local n=0 expect=1 f base ver bad=0 lines flat
  shopt -s nullglob
  for f in "$DIR"/*.sql; do
    base="$(basename "$f")"; n=$((n+1))
    if ! [[ "$base" =~ ^([0-9]{3})_[a-z0-9_]+\.sql$ ]]; then echo "BAD NAME   $base"; bad=1; continue; fi
    ver=$((10#${BASH_REMATCH[1]}))
    if [ "$ver" -ne "$expect" ]; then echo "BAD ORDER  $base (expected $(printf '%03d' "$expect"))"; bad=1; fi
    expect=$((ver+1))
    # Comments are stripped first, so prose cannot trip or hide a check. "flat" is the whole file on one
    # line so multi-line statements (a GRANT with a wrapped column list) are matched as one statement.
    lines="$(sed 's/--.*$//' "$f")"
    flat="$(printf '%s' "$lines" | tr '\n' ' ')"
    # psql meta-commands (\!, \copy, \i ...) would run outside the transaction or touch the container.
    if printf '%s\n' "$lines" | grep -q -E '^[[:space:]]*[\]'; then echo "FORBIDDEN  $base: psql meta-command"; bad=1; fi
    # The runner owns the transaction. A COMMIT inside would break the file+bookkeeping atomicity.
    if printf '%s\n' "$lines" | grep -q -i -E '^[[:space:]]*(BEGIN|START[[:space:]]+TRANSACTION|COMMIT|ROLLBACK|END)[[:space:]]*;'; then
      echo "FORBIDDEN  $base: transaction control"; bad=1; fi
    # Not for migrations: roles/databases belong to db/init, instance settings to compose, data wipes to nobody.
    if printf '%s' "$flat" | grep -q -i -E '(CREATE|ALTER|DROP)[[:space:]]+(ROLE|USER|DATABASE)|ALTER[[:space:]]+SYSTEM|[[:space:]]PASSWORD[[:space:]]|COPY[^;]*PROGRAM|DROP[[:space:]]+SCHEMA|(^|[^A-Za-z_])TRUNCATE([^A-Za-z_]|$)|CREATE[[:space:]]+EXTENSION'; then
      echo "FORBIDDEN  $base: role/db/system/truncate/extension statement"; bad=1; fi
    # No grants to PUBLIC, and nothing that lets the app or ro delete or hold blanket rights.
    if printf '%s' "$flat" | grep -q -i -E 'GRANT[^;]*[[:space:]]TO[[:space:]]+PUBLIC'; then echo "FORBIDDEN  $base: grant to PUBLIC"; bad=1; fi
    if printf '%s' "$flat" | grep -q -i -E 'GRANT[^;]*[^A-Za-z_](DELETE|TRUNCATE|ALL)[^A-Za-z_]'; then echo "FORBIDDEN  $base: DELETE/TRUNCATE/ALL grant"; bad=1; fi
  done
  [ "$n" -gt 0 ] || { echo "no migrations in $DIR"; return 1; }
  [ "$bad" -eq 0 ] && echo "PASS  $n migration file(s) lint clean" || { echo "FAIL  lint"; return 1; }
}

# ---- database access (as codyhq_owner, inside the container) -----------------------------------
# sql_owner <extra psql args...>   SQL on stdin
sql_owner() {
  docker exec -i -e PGU=codyhq_owner "$C" sh -c \
    'PGPASSWORD="$(printenv CODYHQ_OWNER_PASSWORD)" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 -h codyhq-postgres -U "$PGU" -d codyhq "$@"' sh "$@"
}

sha() { sha256sum "$1" | cut -d' ' -f1; }

# prints "version|sha256" per applied migration; empty if the table does not exist yet.
# Returns non-zero if the database cannot be queried (so an outage never reads as "nothing applied").
applied() {
  local ex
  ex="$(echo "SELECT to_regclass('public.schema_migrations') IS NOT NULL;" | sql_owner -f - 2>/dev/null)" || return 1
  [ "$ex" = "t" ] || [ "$ex" = "f" ] || return 1
  [ "$ex" = "f" ] && return 0
  echo "SELECT version, sha256 FROM public.schema_migrations ORDER BY version;" | sql_owner -f - 2>/dev/null
}

files() { # sorted migration paths
  local f; shopt -s nullglob; for f in "$DIR"/*.sql; do echo "$f"; done | sort
}

# plan: sets PENDING (array of paths); returns 1 on drift / gap
plan() {
  PENDING=(); local f base ver sum drift=0 out v s found
  local -A A=()
  out="$(applied)" || { echo "FAIL  cannot query $C as codyhq_owner"; return 2; }
  while IFS='|' read -r v s; do [ -n "$v" ] && A[$((10#$v))]="$s"; done <<<"$out"
  while IFS= read -r f; do
    base="$(basename "$f")"; ver=$((10#${base%%_*})); sum="$(sha "$f")"
    if [ -n "${A[$ver]+x}" ]; then
      if [ "${A[$ver]}" = "$sum" ]; then echo "applied  $base"
      else echo "DRIFT    $base (file changed after it was applied)"; drift=1; fi
      [ "${#PENDING[@]}" -eq 0 ] || { echo "GAP      $base applied after a pending migration"; drift=1; }
    else
      echo "pending  $base"; PENDING+=("$f")
    fi
  done < <(files)
  # applied versions with no file on disk
  for v in "${!A[@]}"; do
    # not `ls glob`: with nullglob set (lint, files) an unmatched glob vanishes and ls would list the cwd.
    found=0; for f in "$DIR"/"$(printf '%03d' "$v")"_*.sql; do [ -e "$f" ] && found=1; done
    [ "$found" -eq 1 ] || { echo "MISSING  version $(printf '%03d' "$v") applied but file not found"; drift=1; }
  done
  return "$drift"
}

apply_one() { # apply_one <path>
  local f="$1" base ver name sum
  base="$(basename "$f")"; ver=$((10#${base%%_*})); name="${base%.sql}"; sum="$(sha "$f")"
  # version/name/sum come from a validated filename and sha256sum: no quoting hazards.
  { printf 'SELECT pg_advisory_xact_lock(%s);\n' "$LOCK_KEY"
    cat "$f"; printf '\n'
    printf "INSERT INTO public.schema_migrations (version, name, sha256) VALUES (%s, '%s', '%s');\n" "$ver" "$name" "$sum"
  } | sql_owner --single-transaction -f - >/dev/null
}

cmd="${1:-status}"
case "$cmd" in
  check)  lint ;;
  status) lint >/dev/null || { lint; exit 1; }
          command -v docker >/dev/null || die "docker not found"
          plan; rc=$?
          [ "$rc" -eq 0 ] && echo "OK  ${#PENDING[@]} pending" || { echo "FAIL  drift, gap or database unreachable; not safe to apply"; exit 1; } ;;
  apply)  lint || exit 1
          command -v docker >/dev/null || die "docker not found"
          docker inspect -f '{{.State.Running}}' "$C" 2>/dev/null | grep -qx true || die "$C is not running"
          # bookkeeping table: owned by codyhq_owner, deliberately not readable by app (ro gets default SELECT).
          sql_owner -f - >/dev/null <<'SQL' || die "cannot create schema_migrations"
CREATE TABLE IF NOT EXISTS public.schema_migrations (
  version    integer PRIMARY KEY CHECK (version > 0),
  name       text NOT NULL,
  sha256     text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  applied_at timestamptz NOT NULL DEFAULT now()
);
SQL
          plan || { echo "FAIL  drift or gap; nothing applied"; exit 1; }
          [ "${#PENDING[@]}" -gt 0 ] || { echo "OK  nothing to apply"; exit 0; }
          for f in "${PENDING[@]}"; do
            if apply_one "$f"; then echo "APPLIED  $(basename "$f")"
            else echo "FAIL     $(basename "$f") (rolled back; later migrations not run)"; exit 1; fi
          done
          echo "OK  applied ${#PENDING[@]}" ;;
  *)      echo "usage: db/migrate.sh <check|status|apply>" >&2; exit 2 ;;
esac
