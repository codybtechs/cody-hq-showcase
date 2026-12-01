#!/usr/bin/env bash
# Stub-based tests for ops/sbin/*, ops/install.sh and ops/sudoers.d/*.
# No root, no real docker/systemd/mail/network. Wrapper copies are made with their path variables
# (ROOT=, DOCKER=, ...) rewritten to stubs; the logic under test is the unmodified script body.
# The root-only check of codyhq-apply is also exercised UNMODIFIED (when not run as root).
# Prints PASS/FAIL/SKIP per check.
set -uo pipefail
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export GIT_CONFIG_GLOBAL="$T/gitconfig" GIT_CONFIG_NOSYSTEM=1
: > "$T/gitconfig"
git config --file "$T/gitconfig" core.autocrlf false
git config --file "$T/gitconfig" init.defaultBranch main
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
mkdir -p "$T/stub" "$T/sbin" "$T/lock" "$T/systemd"
CALLS="$T/calls.log"; : > "$CALLS"
REAL_GIT="$(command -v git)"; PY="$(command -v python3 || command -v python)"
# The wrappers reset PATH; real git still needs its own helper directory (git-upload-pack etc.) on some systems.
GITEXEC="$(cygpath -u "$(git --exec-path)" 2>/dev/null || git --exec-path)"
UP="$(command -v git-upload-pack 2>/dev/null || true)"; [ -z "$UP" ] || GITEXEC="$GITEXEC:$(dirname "$UP")"
FLOCK_BIN="$(command -v flock || true)"; TIMEOUT_BIN="$(command -v timeout)"; BASH_BIN="$(command -v bash)"
FAILS=0
check()  { local l=$1; shift; if "$@" >/dev/null 2>&1; then echo "PASS  $l"; else echo "FAIL  $l"; FAILS=$((FAILS+1)); fi; }
refute() { local l=$1; shift; if "$@" >/dev/null 2>&1; then echo "FAIL  $l"; FAILS=$((FAILS+1)); else echo "PASS  $l"; fi; }
skip()   { echo "SKIP  $1"; }
section() { echo; echo "== $1"; }
calls_n() { grep -v -E '^flock ' "$CALLS" | wc -l | tr -d ' '; }   # the lock stub records itself; it is not "work"
has()  { grep -q -F -- "$1" "$T/out.txt"; }
lacks() { ! grep -q -F -- "$1" "$T/out.txt"; }
rc_is() { [ "$RC" -eq "$1" ]; }
rc_nz() { [ "$RC" -ne 0 ]; }

# ---- stubs (record every call) ---------------------------------------------------------------
stub() { # stub <name> <body>
  { echo '#!/usr/bin/env bash'; echo "printf '%s %s\n' \"\$(basename \"\$0\")\" \"\$*\" >> \"$CALLS\""; echo "$2"; } > "$T/stub/$1"
  chmod +x "$T/stub/$1"
}
stub docker  'if [ -e "'$T'/docker_fail" ] && [ "$1" = compose ] && [ "$2" = up ]; then exit 1; fi
case "$1" in logs) cat "'$T'/docker_logs.txt" ;; ps) echo "abc codyhq-postgres Up 1 hour (healthy)" ;; esac'
stub journalctl 'cat "'$T'/docker_logs.txt"'
stub systemctl  'true'
stub systemd-analyze 'true'
stub ss     'echo "LISTEN 0 4096 100.64.0.10:5679 0.0.0.0:*"'
stub git    'case "$*" in *"branch --show-current"*) echo main;; *"rev-parse --short"*) echo abc1234;; *"for-each-ref"*) echo "origin/main abc1234";; esac'
stub flock  'exit 0'
[ -n "$FLOCK_BIN" ] || FLOCK_BIN="$T/stub/flock"
# python3 stub: records the interpreter flags (first line of the arguments only: -c programs are long),
# then runs the real python, so tests can assert that -I -B is really passed.
cat > "$T/stub/python3" <<EOF
#!/usr/bin/env bash
a="\$*"; printf 'python3 %s\n' "\${a%%\$'\n'*}" >> "$CALLS"
exec "$PY" "\$@"
EOF
chmod +x "$T/stub/python3"

# mkw <name> [gitbin] [noroot] -> $T/sbin/<name>: wrapper copy with path variables pointed at stubs
mkw() {
  local n=$1 g="${2:-$T/stub/git}" noroot="${3:-}"
  sed -E \
    -e "s#^ROOT=.*#ROOT=$T/root#" -e "s#^DOCKER=.*#DOCKER=$T/stub/docker#" \
    -e "s#^SYSTEMCTL=.*#SYSTEMCTL=$T/stub/systemctl#" -e "s#^JOURNALCTL=.*#JOURNALCTL=$T/stub/journalctl#" \
    -e "s#^SS=.*#SS=$T/stub/ss#" -e "s#^GIT=.*#GIT=$g#" -e "s#^ANALYZE=.*#ANALYZE=$T/stub/systemd-analyze#" \
    -e "s#^PYTHON=.*#PYTHON=$T/stub/python3#" -e "s#^FLOCK=.*#FLOCK=$FLOCK_BIN#" -e "s#^TIMEOUT=.*#TIMEOUT=$TIMEOUT_BIN#" \
    -e "s#^BASH=.*#BASH=$BASH_BIN#" -e "s#^LOCKDIR=.*#LOCKDIR=$T/lock#" -e "s#^SYSTEMD_DIR=.*#SYSTEMD_DIR=$T/systemd#" \
    -e "s#^APPLY_LOG=.*#APPLY_LOG=$T/apply.log#" -e "s#^LOG=.*#LOG=$T/apply.log#" \
    -e "s#^TTY=.*#TTY=$T/tty#" -e "s#^STAMP=.*#STAMP=$T/stamp#" \
    -e "s#^export PATH=/usr/sbin#export PATH=$GITEXEC:/usr/sbin#" \
    "$REPO/ops/sbin/$n" > "$T/sbin/$n"
  if [ "$noroot" = noroot ]; then sed -i -e '/# ROOT-CHECK$/d' "$T/sbin/$n"; fi
}
run() { local n=$1; shift; OUT="$("$BASH_BIN" "$T/sbin/$n" "$@" 2>&1)"; RC=$?; printf '%s\n' "$OUT" > "$T/out.txt"; }

# ---- fake runtime tree + .env ------------------------------------------------------------------
mkdir -p "$T/root/backup" "$T/root/health" "$T/root/tests/m0" "$T/root/tests/m1" "$T/root/tests/api" "$T/root/tests/health" "$T/root/tests/secret_scan" "$T/root/scripts"
# Synthetic secret, assembled at run time so this file never contains a secret-shaped literal
# (the repo's own pre-commit scanner would, rightly, refuse it).
PW="Sup3r""SecretPassw0rd"
cat > "$T/root/.env" <<'EOF'
TAILSCALE_IP=100.64.0.10
N8N_PORT=5679
POSTGRES_USER=codyhq_admin
POSTGRES_PASSWORD=@@PW@@
API_TOKEN=abc
X_PASS=12
SHORTPLAIN=zz
WEIRD=a.b*c+d[1]\x9z
OVERLAP_A=abcdefgh
OVERLAP_B=abcdefghijklm
QUOTED="quoted value here"
# commented=ignoredQQQQQQQ
EOF
sed -i "s/@@PW@@/$PW/" "$T/root/.env"
cat > "$T/docker_logs.txt" <<'EOF'
start ip 100.64.0.10 port 5679 plain zz
login codyhq_admin pw @@PW@@ end
token abc and pass 12 here
weird a.b*c+d[1]\x9z done
overlap abcdefghijklm and abcdefgh
quoted quoted value here ok
comment ignoredQQQQQQQ stays
EOF
sed -i "s/@@PW@@/$PW/" "$T/docker_logs.txt"
SECRETS=("$PW" "100.64.0.10" "codyhq_admin" "abcdefghijklm" "abcdefgh" "quoted value here" 'a.b*c+d[1]\x9z' "ijklm")

# =================================================================================================
section "static properties of every wrapper"
for f in "$REPO"/ops/sbin/*; do n=$(basename "$f")
  check "$n: shebang, set -euo pipefail, umask 077, fixed PATH" bash -c "head -n1 '$f' | grep -qx '#!/bin/bash' && grep -qx 'set -euo pipefail' '$f' && grep -qx 'umask 077' '$f' && grep -q '^export PATH=/usr/sbin:/usr/bin:/sbin:/bin' '$f'"
  check "$n: no CR characters, passes bash -n" bash -c "! tr -cd '\r' < '$f' | grep -q . && bash -n '$f'"
  refute "$n: no eval, no bare (unquoted) \$@ or \$*, no sudo invocation inside" grep -n -E '(^|[^A-Za-z_])eval |(^|[ (=])\$[@*]($|[ );])|^[^#]*\bsudo\b' "$f"
done

# =================================================================================================
section "codyhq-status"
mkw codyhq-status; : > "$CALLS"
run codyhq-status;         check "no args: runs" rc_is 0; check "reports tailnet-only listener" has "tailnet ok"
N=$(calls_n); run codyhq-status extra; check "any argument refused (exit 2)" rc_is 2; check "refused before running anything" test "$(calls_n)" = "$N"

# =================================================================================================
section "codyhq-logs: whitelist (argument injection)"
mkw codyhq-logs; : > "$CALLS"; N=$(calls_n)
bad_cases=( "" "bogus" "postgres;touch $T/pwned" 'postgres$(id)' '-f' '--help' '../postgres' 'POSTGRES' ' postgres' 'postgres ' $'postgres\n' $'postgres\nn8n' )
for b in "${bad_cases[@]}"; do run codyhq-logs "$b"; check "one arg [$(printf '%q' "$b")] refused" rc_is 2; done
two_bad=( "postgres 7" "postgres -1" "postgres 50k" "postgres 050" "postgres 20 " "postgres \$(touch $T/pwned)" "postgres ;id" "n8n --tail=1000000" "apply /etc/shadow" "postgres *" "postgres 1e2" )
for b in "${two_bad[@]}"; do set -f; run codyhq-logs ${b%% *} "${b#* }"; set +f; check "two args [$b] refused" rc_is 2; done
run codyhq-logs postgres 50 extra; check "three args refused" rc_is 2
run codyhq-logs postgres "";       check "empty second arg refused (not defaulted)" rc_is 2
run codyhq-logs;                   check "no args refused" rc_is 2
check "nothing was executed by any refused call" test "$(calls_n)" = "$N"
refute "no injected command ran" test -e "$T/pwned"
refute "refusals never print log content" grep -q "start ip" "$T/out.txt"

section "codyhq-logs: valid calls"
: > "$CALLS"
run codyhq-logs postgres;      check "postgres default" rc_is 0; check "  tails 50 from codyhq-postgres" grep -q 'docker logs --tail 50 codyhq-postgres' "$CALLS"
run codyhq-logs n8n 200;       check "n8n 200" rc_is 0;          check "  tails 200 from codyhq-n8n" grep -q 'docker logs --tail 200 codyhq-n8n' "$CALLS"
run codyhq-logs backup 20;     check "backup 20" rc_is 0;        check "  journalctl backup unit, 20 lines" grep -q 'journalctl -u codyhq-backup.service -n 20' "$CALLS"
run codyhq-logs health 100;    check "health 100" rc_is 0;       check "  journalctl health unit, 100 lines" grep -q 'journalctl -u codyhq-health.service -n 100' "$CALLS"
printf 'apply-log-line\n' > "$T/apply.log"
run codyhq-logs apply 50;      check "apply 50" rc_is 0;         check "  reads the apply log" has "apply-log-line"
for s in postgres n8n backup health apply; do for n in 20 50 100 200; do run codyhq-logs $s $n; [ "$RC" -eq 0 ] || echo "FAIL  $s $n"; done; done; echo "PASS  all 5x4 whitelisted combinations exit 0"

section "codyhq-logs: redaction"
run codyhq-logs postgres
for s in "${SECRETS[@]}"; do refute "secret value not in output: [$s]" has "$s"; done
check "redaction marker present" has "[REDACTED]"
check "short value of a NON-secret key (zz) is kept" has "plain zz"
check "short value of a non-secret key (N8N_PORT=5679) is kept" has "port 5679"
check "short value of a TOKEN key is redacted (abc)" lacks "token abc"
check "short value of a PASS key is redacted (12)" lacks "pass 12"
check "commented-out line is NOT treated as a secret" has "ignoredQQQQQQQ"
check "overlap: longest value replaced whole (no ijklm tail)" lacks "ijklm"
run codyhq-logs backup 20; refute "journal output is redacted too" has "$PW"
cp "$T/root/.env" "$T/env.bak"
rm "$T/root/.env";               run codyhq-logs postgres 20; check "missing .env: refuses" rc_nz;  refute "  prints no log content" has "start ip"
printf '# only a comment\nSHORT=x\n' > "$T/root/.env"; run codyhq-logs postgres 20; check "no redaction values: refuses" rc_nz; refute "  prints no log content" has "start ip"
cp "$T/env.bak" "$T/root/.env"

# =================================================================================================
section "codyhq-test"
mkw codyhq-test
for f in tests/m0/roles.sh tests/m1/roles_schema.sh tests/api/roles_api.sh tests/health/check_paths.sh; do printf '#!/bin/bash\necho "ran %s"\n' "$f" > "$T/root/$f"; done
printf 'import sys\nprint("ran", sys.argv[0].split("/")[-1], sys.argv[1:])\n' > "$T/root/scripts/secret-scan.py"
for f in tests/health/test_alert.py tests/secret_scan/test_scan.py; do printf 'print("ran %s")\n' "$f" > "$T/root/$f"; done
run codyhq-test roles;  check "roles" rc_is 0;  check "  ran roles.sh" has "ran tests/m0/roles.sh"
run codyhq-test schema; check "schema" rc_is 0; check "  ran roles_schema.sh" has "ran tests/m1/roles_schema.sh"
run codyhq-test api;    check "api" rc_is 0;    check "  ran roles_api.sh" has "ran tests/api/roles_api.sh"
run codyhq-test health; check "health" rc_is 0; check "  ran check_paths.sh" has "ran tests/health/check_paths.sh"
run codyhq-test scan;   check "scan" rc_is 0;   check "  ran scanner in --history mode" has "--history"
run codyhq-test unit;   check "unit" rc_is 0;   check "  ran both python test files" bash -c "grep -q test_alert '$T/out.txt' && grep -q test_scan '$T/out.txt'"
check "scan runs the scanner as python3 -I -B"      grep -q -F "python3 -I -B $T/root/scripts/secret-scan.py --history" "$CALLS"
check "unit runs both test files as python3 -I -B"  bash -c "grep -q -F 'python3 -I -B $T/root/tests/health/test_alert.py' '$CALLS' && grep -q -F 'python3 -I -B $T/root/tests/secret_scan/test_scan.py' '$CALLS'"
refute "no python call anywhere in codyhq-test without -I" bash -c "grep -E '^python3 ' '$CALLS' | grep -v -- ' -I '"
for b in bogus "roles;id" "-x" "ROLES" "roles " " roles" "../roles" "" $'roles\n'; do run codyhq-test "$b"; check "one arg [$(printf '%q' "$b")] refused" rc_is 2; done
run codyhq-test;                check "no args refused" rc_is 2
run codyhq-test roles extra;    check "two args refused" rc_is 2
run codyhq-test roles unit;     check "two valid names refused (one at a time only)" rc_is 2

# =================================================================================================
section "codyhq-fetch"
mkw codyhq-fetch; : > "$CALLS"
run codyhq-fetch;                  check "no args: runs" rc_is 0
check "exact git invocation (fixed refspec, no tags, no submodules, no prune)" grep -q -F "git -C $T/root fetch --no-tags --no-recurse-submodules origin +refs/heads/*:refs/remotes/origin/*" "$CALLS"
N=$(calls_n)
for b in origin "--upload-pack=x" "main" "+refs/heads/*:refs/heads/*" ""; do run codyhq-fetch "$b"; check "[$b] refused" rc_is 2; done
check "refused calls ran nothing" test "$(calls_n)" = "$N"
if [ -x "$FLOCK_BIN" ] && [ "$FLOCK_BIN" != "$T/stub/flock" ]; then
  "$FLOCK_BIN" "$T/lock/codyhq-fetch.lock" sleep 4 & sleep 1
  run codyhq-fetch; check "second fetch while one runs: exit 75" rc_is 75; wait
else skip "flock contention (no real flock here; covered on the VPS)"; fi

# =================================================================================================
section "codyhq-backup-now"
mkw codyhq-backup-now; : > "$CALLS"
printf '#!/bin/bash\necho "backup.sh ran" >> "%s"\n' "$CALLS" > "$T/root/backup/backup.sh"; chmod +x "$T/root/backup/backup.sh"
run codyhq-backup-now; check "no args: runs backup.sh once" bash -c "[ '$RC' = 0 ] && [ \"\$(grep -c 'backup.sh ran' '$CALLS')\" = 1 ]"
N=$(calls_n); run codyhq-backup-now x; check "argument refused" rc_is 2; check "  backup not run" test "$(calls_n)" = "$N"
if [ "$FLOCK_BIN" != "$T/stub/flock" ]; then
  "$FLOCK_BIN" "$T/lock/codyhq-backup.lock" sleep 4 & sleep 1
  N=$(calls_n); run codyhq-backup-now; check "while locked: exit 75" rc_is 75; check "  backup not run" test "$(calls_n)" = "$N"; wait
  run codyhq-backup-now; check "after the lock is released: runs again" rc_is 0
else skip "flock contention (no real flock here; covered on the VPS)"; fi

# =================================================================================================
section "codyhq-health-test"
mkw codyhq-health-test; : > "$CALLS"; rm -f "$T/stamp"
printf '#!/bin/bash\necho "check.sh $*" >> "%s"\necho ACCEPTED\n' "$CALLS" > "$T/root/health/check.sh"; chmod +x "$T/root/health/check.sh"
run codyhq-health-test; check "first call: runs check.sh --test-alert" bash -c "[ '$RC' = 0 ] && grep -q 'check.sh --test-alert' '$CALLS'"
N=$(calls_n); run codyhq-health-test; check "immediate second call: cool-down, exit 75" rc_is 75; check "  no second mail attempted" test "$(calls_n)" = "$N"
touch -d '3 minutes ago' "$T/stamp" 2>/dev/null || touch -t "$(date -d '3 minutes ago' +%Y%m%d%H%M.%S 2>/dev/null || date +%Y%m%d%H%M.%S)" "$T/stamp"
run codyhq-health-test; check "after the cool-down: runs again" rc_is 0
N=$(calls_n); run codyhq-health-test --test-alert; check "argument refused" rc_is 2; check "  nothing ran" test "$(calls_n)" = "$N"

# =================================================================================================
section "codyhq-apply"
mkrepos() {
  rm -rf "$T/origin.git" "$T/work" "$T/root_apply"; : > "$T/apply.log"; : > "$CALLS"
  git init -q --bare -b main "$T/origin.git"
  git init -q -b main "$T/work"
  mkdir -p "$T/work/scripts"; cp "$REPO/scripts/secret-scan.py" "$T/work/scripts/"
  if [ -n "${HIJACK:-}" ]; then   # modules that would shadow the stdlib for any python run WITHOUT -I
    printf 'print("HIJACKED")\nraise SystemExit(7)\n' > "$T/work/scripts/re.py"
    printf 'print("HIJACKED")\nraise SystemExit(7)\n' > "$T/work/re.py"
  fi
  echo base > "$T/work/README"
  ( cd "$T/work" && git add -A && git commit -q -m base && git remote add origin "$T/origin.git" && git push -q origin main )
  git clone -q "$T/origin.git" "$T/root_apply"
}
wc_commit() { # wc_commit <msg> <file> <content>
  mkdir -p "$(dirname "$T/work/$2")"; printf '%s\n' "$3" > "$T/work/$2"
  ( cd "$T/work" && git add -f -A && git commit -q -m "$1" && git push -q origin main )
}
rt_head() { git -C "$T/root_apply" rev-parse HEAD; }
work_head() { git -C "$T/work" rev-parse HEAD; }
# apply wrappers point ROOT at the runtime clone
mkapply() { mkw codyhq-apply "$REAL_GIT" noroot; sed -i -e "s#^ROOT=.*#ROOT=$T/root_apply#" "$T/sbin/codyhq-apply"; }
mkapply

mkrepos; wc_commit "add a" a.txt "line one"; NEW=$(work_head); OLD=$(rt_head); printf '%s\n' "$NEW" > "$T/tty"
run codyhq-apply
check "happy path: exit 0"                     rc_is 0
check "  HEAD is the incoming commit"            test "$(rt_head)" = "$NEW"
check "  full diff was printed"                  has "+line one"
check "  commit list and stat were printed"      bash -c "grep -q 'a.txt' '$T/out.txt' && grep -q '$NEW' '$T/out.txt'"
check "  asked for the full 40-character hash"   has "Type the full 40-character hash"
check "  log line has old, new and result"       bash -c "grep -q 'old=$OLD new=$NEW .*result=applied' '$T/apply.log'"

mkrepos; wc_commit "add a" a.txt "x"; NEW=$(work_head); OLD=$(rt_head)
wrong="${NEW%?}0"; [ "$wrong" != "$NEW" ] || wrong="${NEW%?}1"
for case_ in "wrong last char|$wrong" "12-char prefix|${NEW:0:12}" "uppercase|$(echo "$NEW" | tr a-f A-F)" "trailing space|$NEW " "empty line|" "extra text|$NEW please"; do
  printf '%s\n' "${case_#*|}" > "$T/tty"; run codyhq-apply
  check "typed [${case_%%|*}] aborts" rc_nz; check "  nothing merged" test "$(rt_head)" = "$OLD"
done
check "  aborts are logged" grep -q 'aborted-confirmation-mismatch' "$T/apply.log"
printf '%s\r\n' "$NEW" > "$T/tty"; run codyhq-apply; check "a pasted trailing CR is tolerated (Windows terminals)" test "$(rt_head)" = "$NEW"

mkrepos; wc_commit "add" a.txt "x"; OLD=$(rt_head); printf '%s\n' "$(work_head)" > "$T/tty"
echo local-edit >> "$T/root_apply/README"; run codyhq-apply
check "dirty tracked file: refused" rc_nz; check "  says tree is not clean" has "NOT clean"; check "  HEAD unchanged" test "$(rt_head)" = "$OLD"
check "  refused BEFORE fetching (origin/main not advanced)" test "$(git -C "$T/root_apply" rev-parse origin/main)" = "$OLD"
git -C "$T/root_apply" checkout -q -- README; : > "$T/root_apply/untracked.txt"; run codyhq-apply
check "untracked file: refused" rc_nz; check "  HEAD unchanged" test "$(rt_head)" = "$OLD"
rm -f "$T/root_apply/untracked.txt"; rm -f "$T/tty"; run codyhq-apply
check "no terminal available: refused" rc_nz; check "  says so" has "no terminal"

mkrepos; wc_commit "remote work" r.txt "remote"; printf '%s\n' "$(work_head)" > "$T/tty"
( cd "$T/root_apply" && echo local > l.txt && git add l.txt && git commit -q -m "local only" ); OLD=$(rt_head)
run codyhq-apply; check "diverged history (not a fast-forward): refused" rc_nz; check "  says so" has "not a fast-forward"; check "  HEAD unchanged" test "$(rt_head)" = "$OLD"

mkrepos; wc_commit "x" a.txt "x"; OLD=$(rt_head); printf '%s\n' "$(work_head)" > "$T/tty"
for ref in "--upload-pack=touch x" "origin/../main" "HEAD" "main" "origin/main;id" 'origin/main$(id)' "refs/heads/main" "-h" "$(printf 'a%.0s' {1..39})" "$(printf 'a%.0s' {1..41})" "origin/" "origin/a..b" "ORIGIN/main" "" "origin/x.lock" "origin//x"; do
  run codyhq-apply "$ref"; check "ref [$ref] refused" rc_is 2
done
check "  HEAD unchanged after all bad refs" test "$(rt_head)" = "$OLD"
run codyhq-apply a b; check "two arguments refused" rc_is 2

mkrepos; OLD=$(rt_head); printf '%s\n' "$OLD" > "$T/tty"; run codyhq-apply
check "already up to date: exit 0, nothing to do" bash -c "[ '$RC' = 0 ] && grep -q 'already at' '$T/out.txt'"

mkrepos; wc_commit "leak" leak.txt "token = Zq8vN2mK5xR7tY4wP9sLq1"; NEW=$(work_head); OLD=$(rt_head); printf '%s\n' "$NEW" > "$T/tty"
run codyhq-apply; check "scanner finding in incoming commit: refused even with the right hash" rc_nz
check "  says the scanner objected" has "scanner reported findings"; check "  HEAD unchanged" test "$(rt_head)" = "$OLD"
check "  never reached the prompt" lacks "Type the full 40-character hash"

mkrepos; mkdir -p "$T/work/backup"; wc_commit "swap recipient" backup/age.pub "age1xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
wc_commit "compose" docker-compose.yml "services: {}"; NEW=$(work_head); printf '%s\n' "$NEW" > "$T/tty"; : > "$CALLS"
run codyhq-apply; check "sensitive-path warning shown" has "SENSITIVE PATHS CHANGED"
# Assert the WARNING lines themselves: the bare path also appears in the diff stat and diff body.
check "  warns specifically about backup/age.pub, with the reason" has "!!   backup/age.pub   (backup recipient"
check "  warns specifically about docker-compose.yml" has "!!   docker-compose.yml   (container ports"
check "compose changed: validated with 'compose config -q'" grep -q 'docker compose config -q' "$CALLS"
check "compose changed: then 'compose up -d'" grep -q 'docker compose up -d' "$CALLS"
check "  ...in that order" bash -c "awk '/compose config/{c=NR} /compose up/{u=NR} END{exit !(c && u && c<u)}' '$CALLS'"

mkrepos; wc_commit "units" backup/systemd/x.timer "[Timer]"; wc_commit "unit2" health/systemd/y.service "[Service]"
wc_commit "dbinit" db/init/zz.sql "select 1;"; NEW=$(work_head); printf '%s\n' "$NEW" > "$T/tty"; : > "$CALLS"; rm -f "$T/systemd"/*
run codyhq-apply
check "unit files installed to the systemd dir" bash -c "[ -f '$T/systemd/x.timer' ] && [ -f '$T/systemd/y.service' ]"
check "daemon-reload ran"                       grep -q 'systemctl daemon-reload' "$CALLS"
check "changed timer restarted (try-restart)"    grep -q 'systemctl try-restart x.timer' "$CALLS"
refute "compose NOT touched when it did not change" grep -q 'docker compose' "$CALLS"
check "db/init change only warns"                has "db/init changed"
check "systemd unit paths are flagged sensitive"  bash -c "grep -q -F '!!   backup/systemd/x.timer' '$T/out.txt' && grep -q -F '!!   health/systemd/y.service' '$T/out.txt'"
check "db/init paths are flagged sensitive"       has "!!   db/init/zz.sql"

mkrepos; mkdir -p "$T/work/ops"; printf '#!/bin/bash\necho "install.sh $*" >> "%s"\n' "$CALLS" > "$T/work/ops/install.sh"; chmod +x "$T/work/ops/install.sh"
wc_commit "ops" ops/x.txt "y"; ( cd "$T/work" && git add -f -A && git update-index --chmod=+x ops/install.sh && git commit -q -m "install" 2>/dev/null; git push -q origin main 2>/dev/null )
NEW=$(work_head); printf '%s\n' "$NEW" > "$T/tty"; : > "$CALLS"; chmod +x "$T/root_apply/ops/install.sh" 2>/dev/null
run codyhq-apply
check "ops/ changed: install.sh --apply-wrappers is run" bash -c "[ '$(rt_head)' = '$NEW' ] && grep -q 'install.sh --apply-wrappers' '$CALLS'"
check "ops/ paths are flagged sensitive (runs as root)" has "!!   ops/x.txt"

mkrepos; wc_commit "compose" docker-compose.yml "services: {}"; NEW=$(work_head); OLD=$(rt_head); printf '%s\n' "$NEW" > "$T/tty"; : > "$T/docker_fail"
run codyhq-apply
check "post-step failure: exit nonzero" rc_nz; check "  reports POST-STEP FAILED" has "POST-STEP FAILED"
check "  code is at the new commit (nothing auto-reverted)" test "$(rt_head)" = "$NEW"
check "  logged as partial" grep -q 'result=partial' "$T/apply.log"; rm -f "$T/docker_fail"

mkrepos; wc_commit "x" a.txt "x"; printf '%s\n' "$(work_head)" > "$T/tty"; OLD=$(rt_head)
SUDO_USER=codyhq-deploy run codyhq-apply; check "refuses when invoked as codyhq-deploy (SUDO_USER)" rc_nz; check "  HEAD unchanged" test "$(rt_head)" = "$OLD"
if [ "$(id -u)" -ne 0 ]; then
  OUT="$("$BASH_BIN" "$REPO/ops/sbin/codyhq-apply" 2>&1)"; RC=$?; printf '%s\n' "$OUT" > "$T/out.txt"
  check "UNMODIFIED script refuses to run as non-root" rc_nz; check "  says must run as root" has "must run as root"
else skip "unmodified non-root refusal (running as root here)"; fi

# =================================================================================================
section "unsafe-character checker (extracted from codyhq-apply): full matrix"
hex2bytes() { printf -v "$1" "$(printf '%s' "$2" | sed 's/../\\x&/g')"; }   # hex2bytes <var> <hex>
sed -n "/^read -r -d '' UNSAFE_PY <<'PYEOF'/,/^PYEOF\$/p" "$REPO/ops/sbin/codyhq-apply" | sed '1d;$d' > "$T/unsafe.py"
check "checker source extracted" test -s "$T/unsafe.py"
ck() { # ck <mode> <hex-of-bytes-to-embed> -> checker exit status (embedded between 'pre' and 'post', one line)
  local b; hex2bytes b "$2"; printf 'pre%spost\n' "$b" | "$PY" -I -B "$T/unsafe.py" "$1" lbl > "$T/ck.out" 2>&1
}
for h in 01 02 03 04 05 06 07 08 0b 0c 0d 0e 0f 10 11 12 13 14 15 16 17 18 19 1a 1b 1c 1d 1e 1f 7f c280 c285 c29b c29f; do
  ck lines "$h"; check "refuse control bytes [$h]" test $? -eq 1
done
printf 'pre\0post\n' | "$PY" -I -B "$T/unsafe.py" lines lbl >/dev/null 2>&1; check "refuse NUL" test $? -eq 1
for pair in 200B:e2808b 200C:e2808c 200D:e2808d 200E:e2808e 200F:e2808f 202A:e280aa 202B:e280ab 202C:e280ac 202D:e280ad 202E:e280ae 2066:e281a6 2067:e281a7 2068:e281a8 2069:e281a9 FEFF:efbbbf; do
  ck lines "${pair#*:}"; rc=$?; check "refuse U+${pair%%:*}" test $rc -eq 1
  check "  ...and names it as U+${pair%%:*}" grep -q "U+${pair%%:*}" "$T/ck.out"
done
for pair in tab:09 NBSP:c2a0 U+200A:e2808a U+2010:e28090 U+2029:e280a9 U+202F:e280af U+2065:e281a5 U+206A:e281aa U+FEFE:efbbbe U+FF00:efbc80 e-acute:c3a9 CJK:e697a5e69cace8aa9e emoji:f09f9880; do
  ck lines "${pair#*:}"; check "allow ${pair%%:*} (outside the refused set)" test $? -eq 0
done
printf 'a\nb\tc\n\n' | "$PY" -I -B "$T/unsafe.py" lines lbl >/dev/null 2>&1; check "allow plain newlines and tabs in text" test $? -eq 0
printf 'a\tb\0' | "$PY" -I -B "$T/unsafe.py" names lbl >/dev/null 2>&1; check "NAMES mode is stricter: TAB refused" test $? -eq 1
printf 'a\nb\0' | "$PY" -I -B "$T/unsafe.py" names lbl >/dev/null 2>&1; check "NAMES mode: newline refused" test $? -eq 1
printf 'ok name.txt\0dir/\xc3\xa9.md\0' | "$PY" -I -B "$T/unsafe.py" names lbl >/dev/null 2>&1; check "NAMES mode: spaces and accents allowed" test $? -eq 0
hex2bytes RLO e280ae; printf 'evil%stxt.md\0' "$RLO" | "$PY" -I -B "$T/unsafe.py" names lbl >"$T/ck.out" 2>&1; check "NAMES mode: RLO in a name refused" test $? -eq 1
check "  ...printed escaped, never raw" bash -c "grep -q 'evil\\\\u202etxt.md' '$T/ck.out' && ! LC_ALL=C grep -q -P '[^\\x20-\\x7e]' '$T/ck.out'"
printf 'diff --git a/a.txt b/a.txt\n+fine\ndiff --git a/b.txt b/b.txt\n+bad\x1bhere\n' | "$PY" -I -B "$T/unsafe.py" diff dlabel >"$T/ck.out" 2>&1; rc=$?
check "diff mode attributes the finding to the right file and line" bash -c "[ $rc -eq 1 ] && grep -q 'file b.txt (diff line 4)' '$T/ck.out' && ! grep -q 'a.txt' '$T/ck.out'"
check "  and the report is plain ASCII" bash -c "! LC_ALL=C grep -q -P '[^\\x20-\\x7e]' '$T/ck.out'"
printf '0123456789abcdef0123456789abcdef01234567 Eve: subject\x1b[31m\n' | "$PY" -I -B "$T/unsafe.py" lines "commit list" >"$T/ck.out" 2>&1; rc=$?
check "commit-list mode names the commit (first 12 hex)" bash -c "[ $rc -eq 1 ] && grep -q 'commit 0123456789ab' '$T/ck.out'"
for i in $(seq 1 40); do printf 'x\x1by\n'; done | "$PY" -I -B "$T/unsafe.py" lines many >"$T/ck.out" 2>&1
check "report is capped at 30 findings plus a count" bash -c "[ \$(grep -c 'control character' '$T/ck.out') -eq 30 ] && grep -q 'and 10 more' '$T/ck.out'"

# =================================================================================================
section "codyhq-apply: refuses unsafe characters in anything it would display"
UCH=""
BS="$(printf '\134')"   # one backslash (octal 134), so no escape sequence has to be typed in this file
is_win() { case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) return 0 ;; esac; return 1; }
lacks_raw() { case "$OUT" in *"$UCH"*) return 1;; *) return 0;; esac; }
unsafe_case() { # unsafe_case refuse|accept <label> <hex> [needle]
  local want=$1 label=$2 hex=$3 needle="${4:-}"
  hex2bytes UCH "$hex"
  mkrepos; wc_commit "x" "f.txt" "pre${UCH}post"
  NEW=$(work_head); OLD=$(rt_head); printf '%s\n' "$NEW" > "$T/tty"; run codyhq-apply
  if [ "$want" = refuse ]; then
    check "$label: refused"                       rc_nz
    check "  names the file"                      has "file f.txt"
    [ -z "$needle" ] || check "  names the character [$needle]" has "$needle"
    check "  refused before showing the diff or prompting" bash -c "! grep -q -F 'FULL DIFF' '$T/out.txt' && ! grep -q -F 'Type the full 40-character' '$T/out.txt'"
    if [ "$hex" = 0d ] && is_win; then skip "raw CR absent from output (Windows python writes CRLF line endings; checked on Linux)"
    else check "  the raw character is never printed" lacks_raw; fi
    check "  HEAD unchanged"                      test "$(rt_head)" = "$OLD"
    check "  logged as refused-unsafe-characters" grep -q 'refused-unsafe-characters' "$T/apply.log"
  else
    check "$label: accepted" rc_is 0
    check "  checker reported clean" has "   clean"
    check "  HEAD advanced" test "$(rt_head)" = "$NEW"
  fi
}
for pair in 0x1b:1b 0x0d:0d 0x7f:7f 0x01:01 U+0085:c285; do unsafe_case refuse "control ${pair%%:*}" "${pair#*:}" "control character ${pair%%:*}"; done
for pair in 200B:e2808b 200F:e2808f 202A:e280aa 202E:e280ae 2066:e281a6 2069:e281a9 FEFF:efbbbf; do
  unsafe_case refuse "U+${pair%%:*}" "${pair#*:}" "invisible/bidirectional character U+${pair%%:*}"
done
unsafe_case accept "tab inside text" 09
unsafe_case accept "accents, CJK and emoji" c3a9e697a5e69cace8aa9ef09f9880
unsafe_case accept "NBSP U+00A0" c2a0
unsafe_case accept "U+200A (just below the refused range)" e2808a
unsafe_case accept "U+2010 (hyphen)" e28090

mkrepos; printf 'a\x00b\x1b[31m\xe2\x80\xaez\n' > "$T/work/b.dat"; ( cd "$T/work" && git add -f -A && git commit -q -m bin && git push -q origin main )
NEW=$(work_head); printf '%s\n' "$NEW" > "$T/tty"; run codyhq-apply
check "binary file with NUL/ESC/RLO bytes: not displayed, so not refused" bash -c "[ '$RC' = 0 ] && grep -q 'Binary files' '$T/out.txt'"

mkrepos; printf 'clean\n' > "$T/work/a.txt"; printf 'bad\x1bhere\n' > "$T/work/b.txt"; ( cd "$T/work" && git add -f -A && git commit -q -m two && git push -q origin main )
printf '%s\n' "$(work_head)" > "$T/tty"; run codyhq-apply
check "two files, only the second is bad: the finding names b.txt and not a.txt" bash -c "grep -q 'file b.txt' '$T/out.txt' && ! grep -q 'file a.txt' '$T/out.txt'"

mkrepos; mkdir -p "$T/work/backup"; printf 'age1xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\n' > "$T/work/backup/age.pub"; printf 'bad\x1bhere\n' > "$T/work/c.txt"
( cd "$T/work" && git add -f -A && git commit -q -m both && git push -q origin main ); printf '%s\n' "$(work_head)" > "$T/tty"; run codyhq-apply
check "unsafe text + sensitive path: refused before any warning list is printed" bash -c "[ '$RC' != 0 ] && ! grep -q 'SENSITIVE PATHS' '$T/out.txt'"

mkrepos; ( cd "$T/work" && echo y > y.txt && git add -A && git commit -q -m "$(printf 'subject \033[31mred')" && git push -q origin main ); NEW=$(work_head); OLD=$(rt_head); printf '%s\n' "$NEW" > "$T/tty"; run codyhq-apply
check "ESC in a commit subject: refused" rc_nz; check "  names the commit (12 hex)" has "commit ${NEW:0:12}"; check "  HEAD unchanged" test "$(rt_head)" = "$OLD"
mkrepos; ( cd "$T/work" && echo y > y.txt && git add -A && GIT_AUTHOR_NAME="$(printf 'Eve\033[2J')" git commit -q -m x && git push -q origin main ); NEW=$(work_head); printf '%s\n' "$NEW" > "$T/tty"; run codyhq-apply
check "ESC in an author name: refused" rc_nz; check "  names the commit" has "commit ${NEW:0:12}"
hex2bytes RLO e280ae
mkrepos; ( cd "$T/work" && echo y > y.txt && git add -A && GIT_AUTHOR_NAME="Eve${RLO}live" git commit -q -m x && git push -q origin main ); printf '%s\n' "$(work_head)" > "$T/tty"; run codyhq-apply
check "RLO in an author name: refused" rc_nz; check "  names U+202E" has "U+202E"; UCH="$RLO"; check "  raw RLO absent from output" lacks_raw

mkrepos; printf x > "$T/work/evil${RLO}txt.md" 2>/dev/null
if [ -f "$T/work/evil${RLO}txt.md" ]; then
  ( cd "$T/work" && git add -f -A && git commit -q -m namey && git push -q origin main ); printf '%s\n' "$(work_head)" > "$T/tty"; run codyhq-apply
  check "bidi character inside a FILE NAME: refused" rc_nz; check "  reported as a file name, escaped" has "evil${BS}u202etxt.md"; UCH="$RLO"; check "  raw RLO absent from output" lacks_raw
else skip "file name containing U+202E could not be created on this filesystem"; fi
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*) skip "control characters in file names (not creatable on Windows; covered by the checker matrix and on the VPS)" ;;
  *) mkrepos; printf x > "$T/work/$(printf 'bad\001name.md')"; printf x > "$T/work/$(printf 'two\nlines.md')"
     ( cd "$T/work" && git add -f -A && git commit -q -m ctl && git push -q origin main ); printf '%s\n' "$(work_head)" > "$T/tty"; run codyhq-apply
     check "control characters and a newline in FILE NAMES: refused" rc_nz; check "  reports file name findings" has "file name"
     check "  warning list never forged by a newline in a name" bash -c "! grep -q '^!!' '$T/out.txt'" ;;
esac

section "codyhq-apply: python3 -I -B (hijack and bytecode)"
HIJACK=1 mkrepos; wc_commit "add a" a.txt "fine"; NEW=$(work_head); printf '%s\n' "$NEW" > "$T/tty"; : > "$CALLS"; run codyhq-apply
check "scripts/re.py and re.py in the checkout do NOT shadow the stdlib (apply succeeds)" bash -c "[ '$RC' = 0 ] && ! grep -q HIJACKED '$T/out.txt'"
check "scanner was run as python3 -I -B" grep -q -F "python3 -I -B $T/root_apply/scripts/secret-scan.py --range" "$CALLS"
check "checker was run as python3 -I -B -c" grep -q -F "python3 -I -B -c" "$CALLS"
refute "no python call in the apply without -I" bash -c "grep -E '^python3 ' '$CALLS' | grep -v -- ' -I '"
check "working tree still clean afterwards (no bytecode written)" test -z "$(git -C "$T/root_apply" status --porcelain --untracked-files=normal)"
HIJACK=

# =================================================================================================
section "sudoers template"
S="$REPO/ops/sudoers.d/codyhq-deploy"
body() { grep -v -E '^[[:space:]]*(#|$)' "$S"; }
refute "no wildcard in any active line" bash -c "grep -v -E '^[[:space:]]*(#|\$)' '$S' | grep -q '[*?]'"
check "no ALL commands, no shell, no NOEXEC games" bash -c "! grep -v -E '^[[:space:]]*#' '$S' | grep -E '(=|:)[[:space:]]*ALL\b|/bin/(ba|da|z)?sh|SETENV' | grep -v -E '^codyhq-deploy ALL = \(root\) NOPASSWD:' "
check "single user spec, runas root, NOPASSWD" bash -c "[ \"\$(grep -c -E '^codyhq-deploy ALL = \(root\) NOPASSWD:' '$S')\" = 1 ]"
refute "codyhq-apply is NOT granted" bash -c "grep -v -E '^[[:space:]]*#' '$S' | grep -q 'codyhq-apply'"
check "no-arg wrappers use the empty-string argument form" bash -c "for w in status fetch backup-now health-test; do grep -q \"/usr/local/sbin/codyhq-\$w \\\"\\\"\" '$S' || exit 1; done"
srcs=$(grep -E '^case "\$SRC" in' "$REPO/ops/sbin/codyhq-logs" | sed -E 's/^case "\$SRC" in ([a-z0-9|]+)\) .*/\1/' | head -1)
ns=$(grep -E '^case "\$N" in' "$REPO/ops/sbin/codyhq-logs" | sed -E 's/^case "\$N" in ([0-9|]+)\) .*/\1/' | head -1)
check "wrapper whitelists parsed ($srcs / $ns)" test -n "$srcs" -a -n "$ns"
expected=0; missing=0
IFS='|' read -ra SA <<< "$srcs"; IFS='|' read -ra NA <<< "$ns"
for s in "${SA[@]}"; do
  grep -q -E "codyhq-logs $s(,| \\\\|$)" "$S" || missing=$((missing+1)); expected=$((expected+1))
  for n in "${NA[@]}"; do grep -q -E "codyhq-logs $s $n(,|\$)" "$S" || missing=$((missing+1)); expected=$((expected+1)); done
done
check "every whitelisted codyhq-logs combination ($expected) is in sudoers" test "$missing" -eq 0
check "sudoers has no codyhq-logs entry the wrapper would not accept" test "$(body | grep -c -E 'codyhq-logs ')" -eq "$expected"
tests_wl=$(grep -E '^  (roles|schema|api|health|scan|unit)\)' "$REPO/ops/sbin/codyhq-test" | sed -E 's/^  ([a-z]+)\).*/\1/' | sort | tr '\n' ' ')
for w in $tests_wl; do check "codyhq-test $w in sudoers" grep -q "codyhq-test $w" "$S"; done
check "codyhq-test entries == wrapper cases ($tests_wl)" test "$(body | grep -c 'codyhq-test ')" -eq "$(echo $tests_wl | wc -w | tr -d ' ')"
for w in $(grep -o -E '/usr/local/sbin/codyhq-[a-z-]+' "$S" | sort -u | sed 's#.*/##'); do check "sudoers wrapper exists in repo: $w" test -f "$REPO/ops/sbin/$w"; done
if command -v visudo >/dev/null 2>&1; then check "visudo -cf accepts the template" visudo -cf "$S"; else skip "visudo -cf (not installed here; run on the VPS read-only)"; fi

# =================================================================================================
section "ops/install.sh --check and refusals (no root, nothing installed)"
INST="$REPO/ops/install.sh"
OUT="$("$BASH_BIN" "$INST" --check 2>&1)"; RC=$?; printf '%s\n' "$OUT" > "$T/out.txt"
check "--check runs without root" rc_is 0; check "  validates wrapper sources" has "wrappers pass bash -n"; check "  states what it never touches" has "never touched: /root/.ssh, sshd_config, firewall"
for b in "" "--bogus" "--apply --nope" "--check extra"; do OUT="$("$BASH_BIN" "$INST" $b 2>&1)"; RC=$?; check "[$b] refused" rc_nz; done
if [ "$(id -u)" -ne 0 ]; then OUT="$("$BASH_BIN" "$INST" --apply 2>&1)"; RC=$?; check "--apply as non-root refused" rc_nz; fi
if command -v ssh-keygen >/dev/null 2>&1; then
  ssh-keygen -q -t ed25519 -N '' -f "$T/k_ed" -C test >/dev/null 2>&1; ssh-keygen -q -t rsa -b 2048 -N '' -f "$T/k_rsa" -C test >/dev/null 2>&1
  chk_key() { OUT="$("$BASH_BIN" "$INST" --check --pubkey-file "$1" 2>&1)"; RC=$?; printf '%s\n' "$OUT" > "$T/out.txt"; }
  chk_key "$T/k_ed.pub";  check "valid ed25519 public key accepted" rc_is 0
  check "  restriction options are prepended (tailnet only, restrict, pty)" has 'from="100.64.0.0/10,fd7a:115c:a1e0::/48",restrict,pty'
  check "  key material is not echoed" lacks "$(awk '{print $2}' "$T/k_ed.pub" | cut -c1-30)"
  chk_key "$T/k_rsa.pub"; check "RSA key refused" rc_nz
  chk_key "$T/k_ed";      check "PRIVATE key file refused" rc_nz
  cat "$T/k_ed.pub" "$T/k_ed.pub" > "$T/two.pub"; chk_key "$T/two.pub"; check "file with two keys refused" rc_nz
  printf 'command="id" %s\n' "$(cut -d' ' -f1-2 "$T/k_ed.pub")" > "$T/opt.pub"; chk_key "$T/opt.pub"; check "key line carrying its own options refused" rc_nz
  : > "$T/empty.pub"; chk_key "$T/empty.pub"; check "empty file refused" rc_nz
  chk_key "$T/nonexistent.pub"; check "missing file refused" rc_nz
else skip "ssh-keygen not available: key validation tests"; fi
check "install.sh never references root's authorized_keys or sshd_config for writing" bash -c "! grep -n -E '(>|>>|install|cp|mv|sed -i|tee)[^#]*(/root/\.ssh|sshd_config|ufw|iptables)' '$INST' '$REPO/ops/rollback.sh'"

echo; echo "----"
if [ "$FAILS" -eq 0 ]; then echo "ALL PASSED"; else echo "$FAILS FAILED"; exit 1; fi
