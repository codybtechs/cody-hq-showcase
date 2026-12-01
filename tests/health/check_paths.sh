#!/usr/bin/env bash
# Failure/recovery paths of health/check.sh with NO real mail and NO real docker:
# a fake `docker` shim reports healthy containers; a stub alert records subjects and can be told to fail.
# Runs anywhere bash + coreutils exist. Prints PASS/FAIL per check.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
mkdir -p "$T/bin" "$T/health" "$T/backup/out"

cat > "$T/bin/docker" <<'D'
#!/usr/bin/env bash
case "$*" in *Health.Status*) echo healthy;; *State.Status*) echo running;; esac
D
cat > "$T/health/alert.py" <<'A'
#!/usr/bin/env bash
D="$(cd "$(dirname "$0")/.." && pwd)"
cat >/dev/null
if [ -f "$D/failsend" ]; then echo "FAILED simulated"; echo "$1 FAILED" >> "$D/send.log"; exit 1; fi
echo "$1 ACCEPTED" >> "$D/send.log"; echo ACCEPTED
A
chmod +x "$T/bin/docker" "$T/health/alert.py"; : > "$T/send.log"
export PATH="$T/bin:$PATH" CODYHQ_ROOT="$T"

FAILS=0
ok() { if [ "$1" = yes ]; then echo "PASS  $2"; else echo "FAIL  $2"; FAILS=$((FAILS+1)); fi; }
CHECK="${CHECK_SH:-$REPO/health/check.sh}"   # override to run the test against another version
run() { "$CHECK" >/dev/null 2>&1; RC=$?; }
sends() { wc -l < "$T/send.log" | tr -d ' '; }
st() { cut -d' ' -f1 "$T/health/state" 2>/dev/null || echo none; }
fresh() { date +%s > "$T/backup/out/.last_success"; }
stale() { echo $(( $(date +%s) - 40*3600 )) > "$T/backup/out/.last_success"; }

fresh; run
ok "$([ $RC -eq 0 ] && [ "$(sends)" = 0 ] && [ "$(st)" = OK ] && echo yes || echo no)" "1 healthy: silent, state OK"

stale; run; S1="$(cat "$T/health/state")"
ok "$([ $RC -eq 1 ] && [ "$(sends)" = 1 ] && grep -q '^CRITICAL: .* ACCEPTED$' "$T/send.log" && [ "$(st)" != OK ] && echo yes || echo no)" "2 failure: one CRITICAL sent, state records failure"

run
ok "$([ "$(sends)" = 1 ] && [ "$S1" = "$(cat "$T/health/state")" ] && echo yes || echo no)" "3 same failure again: deduped"

fresh; touch "$T/failsend"; run
ok "$([ $RC -eq 0 ] && [ "$(st)" != OK ] && tail -1 "$T/send.log" | grep -q '^RECOVERED: .* FAILED$' && echo yes || echo no)" "4 recovery mail fails: state NOT set to OK (the bug that was fixed)"

rm -f "$T/failsend"; run
ok "$([ $RC -eq 0 ] && [ "$(st)" = OK ] && tail -1 "$T/send.log" | grep -q '^RECOVERED: .* ACCEPTED$' && echo yes || echo no)" "5 next healthy run retries recovery, accepted, state OK"

N="$(sends)"; run
ok "$([ "$(sends)" = "$N" ] && [ "$(st)" = OK ] && echo yes || echo no)" "6 healthy again: silent"

stale; touch "$T/failsend"; run
ok "$([ $RC -eq 1 ] && [ "$(st)" = OK ] && echo yes || echo no)" "7 failure + mail outage: state not advanced (will retry)"

echo "----"; if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; exit 1; fi
