#!/usr/bin/env bash
# Offline test of scripts/gen-env.sh: fresh create, --add-missing on an older .env, no values printed, modes.
# Uses a temp dir and the real openssl; touches nothing else. Runs anywhere bash and openssl exist.
set -uo pipefail
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
FAILS=0; N=0
check() { N=$((N+1)); local label="$1"; shift; if "$@" >/dev/null 2>&1; then echo "PASS  $label"; else echo "FAIL  $label"; FAILS=$((FAILS+1)); fi; }
refute() { N=$((N+1)); local label="$1"; shift; if "$@" >/dev/null 2>&1; then echo "FAIL  $label"; FAILS=$((FAILS+1)); else echo "PASS  $label"; fi; }
G="$REPO/scripts/gen-env.sh"
# Windows (Git Bash) does not keep POSIX modes; the mode checks run on Linux, where the VPS is.
modecheck() { case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) N=$((N+1)); echo "SKIP  $1 (no POSIX modes on this host)" ;; *) check "$@" ;; esac; }

# fresh file
out="$("$G" "$T/fresh.env" 2>&1)"; rc=$?
check "fresh create succeeds" test "$rc" -eq 0
check "fresh file has the API database password" grep -q '^CODYHQ_API_DB_PASSWORD=[A-Za-z0-9]\{40\}$' "$T/fresh.env"
modecheck "fresh file is mode 600" test "$(stat -c %a "$T/fresh.env")" = 600
refute "fresh create printed no secret value" bash -c "grep -o '^[A-Z_0-9]*=.*' '$T/fresh.env' | cut -d= -f2- | grep -v '^\$' | grep -v 'CHANGE_ME' | while read -r v; do case \"\$1\" in *\"\$v\"*) exit 0;; esac; done; exit 1" _ "$out"
refute "fresh create refuses to overwrite" "$G" "$T/fresh.env"

# an older .env without the new secret, no trailing newline
printf 'TAILSCALE_IP=100.64.0.1\nCODYHQ_APP_PASSWORD=keepme123' > "$T/old.env"; chmod 644 "$T/old.env"
cp "$T/old.env" "$T/old.before"
out="$("$G" --add-missing "$T/old.env" 2>&1)"; rc=$?
check "--add-missing succeeds" test "$rc" -eq 0
check "it appended the API database password" grep -q '^CODYHQ_API_DB_PASSWORD=[A-Za-z0-9]\{40\}$' "$T/old.env"
check "existing lines are untouched, even without a trailing newline" bash -c "head -n 2 '$T/old.env' | cmp -s - <(cat '$T/old.before'; echo)"
modecheck "mode is forced to 600" test "$(stat -c %a "$T/old.env")" = 600
check "it names the variable it added" bash -c "echo '$out' | grep -q 'added: CODYHQ_API_DB_PASSWORD'"
refute "it printed no value" bash -c "echo '$out' | grep -q \"\$(grep '^CODYHQ_API_DB_PASSWORD=' '$T/old.env' | cut -d= -f2)\""
sum1="$(sha256sum "$T/old.env")"
out="$("$G" --add-missing "$T/old.env" 2>&1)"
check "a second run changes nothing" test "$sum1" = "$(sha256sum "$T/old.env")"
check "and says so" bash -c "echo '$out' | grep -q 'added: nothing'"
check "exactly one API password line" test "$(grep -c '^CODYHQ_API_DB_PASSWORD=' "$T/old.env")" -eq 1
refute "--add-missing refuses a file that does not exist" "$G" --add-missing "$T/nope.env"

echo "----"
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED ($N checks)"; else echo "$FAILS FAILED of $N"; exit 1; fi
