#!/usr/bin/env python3
"""Optional: classify.py / review_suggestions.py / categorize.py against a REAL, throwaway Postgres.
    python3 -I -B tests/m2/scratch_classify.py

Same harness as scratch_categorize.py: a scratch postgres:16-alpine container (own name, no network, random
passwords), the real roles and schema from db/init + db/migrations (001-003), db/seed 003 and 004. The Anthropic
API is a fake transport inside this process: NO network, NO key. Proves, against real grants and constraints:
  - the app role can INSERT category_suggestions and UPDATE only status/reviewed_at, never delete;
  - the classifier writes payload_log BEFORE the call, fills usage, syncs agents.spent_cents_month, and never
    touches transactions;
  - the budget guard stops on budget 0 (seed default), on kill switches and on the monthly ceiling;
  - review accept creates a signed merchant_rules row (exact), categorize.py applies it to that sign only,
    and a second accept for the same merchant is refused by the UNIQUE (match_type, pattern) rule.
Prints PASS/FAIL lines only. Prints "SKIP: reason" and exits 0 without docker.
"""
import importlib.util
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMAGE = "postgres:16-alpine"
NAME = f"codyhq-scratch-m2b-{os.getpid()}"
LABELS = ("POSTGRES_PASSWORD", "CODYHQ_OWNER_PASSWORD", "CODYHQ_APP_PASSWORD", "CODYHQ_RO_PASSWORD", "N8N_DB_PASSWORD")


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def docker(*args, env=None):
    return subprocess.run(["docker", *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env or os.environ)


def main():
    if not shutil.which("docker"):
        print("SKIP: docker not installed")
        return 0
    if docker("info").returncode != 0:
        print("SKIP: docker daemon not reachable")
        return 0
    env = dict(os.environ, **{k: secrets.token_hex(16) for k in LABELS})
    results = []

    def check(label, ok):
        results.append(bool(ok))
        print(("PASS  " if ok else "FAIL  ") + label)

    def psql(user, pw_var, sql, db="codyhq"):
        p = subprocess.run(
            ["docker", "exec", "-i", "-e", pw_var, NAME, "sh", "-c",
             f'PGPASSWORD="$(printenv {pw_var})" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 '
             f"-h 127.0.0.1 -U {user} -d {db} -f -"],
            input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        return p.returncode, p.stdout.decode("utf-8", "replace")

    owner = lambda sql: psql("codyhq_owner", "CODYHQ_OWNER_PASSWORD", sql)    # noqa: E731
    app = lambda sql: psql("codyhq_app", "CODYHQ_APP_PASSWORD", sql)          # noqa: E731
    ro = lambda sql: psql("codyhq_ro", "CODYHQ_RO_PASSWORD", sql)             # noqa: E731
    ok = lambda f, sql: f(sql)[0] == 0                                         # noqa: E731
    scalar = lambda f, sql: f(sql)[1].strip()                                  # noqa: E731

    run = docker("run", "-d", "--rm", "--name", NAME, "--network", "none", "-e", "POSTGRES_PASSWORD", IMAGE, env=env)
    if run.returncode != 0:
        print("SKIP: could not start the scratch container (image not available offline?)")
        return 0
    try:
        for _ in range(90):
            if docker("exec", NAME, "pg_isready", "-h", "127.0.0.1", "-U", "postgres").returncode == 0:
                break
            time.sleep(1)
        time.sleep(1)

        def read(*parts):
            with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
                return fh.read()

        def su(sql, db):
            p = subprocess.run(
                ["docker", "exec", "-i", "-e", "CODYHQ_OWNER_PASSWORD", "-e", "CODYHQ_APP_PASSWORD",
                 "-e", "CODYHQ_RO_PASSWORD", "-e", "N8N_DB_PASSWORD", NAME, "psql", "-X", "-q", "-v",
                 "ON_ERROR_STOP=1", "-U", "postgres", "-d", db, "-f", "-"],
                input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
            return p.returncode

        check("roles and databases from db/init", su(read("db", "init", "010_roles_and_dbs.sql"), "postgres") == 0)
        check("schema grants applied", su(read("db", "init", "020_codyhq_schema_grants.sql"), "codyhq") == 0)
        mig = sorted(os.listdir(os.path.join(ROOT, "db", "migrations")))
        applied = all(ok(owner, read("db", "migrations", m)) for m in mig)
        check(f"migrations {', '.join(m[:3] for m in mig)} apply as codyhq_owner", applied and len(mig) >= 3)
        if not applied:
            return finish(results)
        check("seed 003 categories applies", ok(owner, read("db", "seed", "003_categories.sql")))
        seed4 = read("db", "seed", "004_agents.sql")
        check("seed 004 agents applies and is idempotent", ok(owner, seed4) and ok(owner, seed4) and
              scalar(owner, "SELECT count(*) FROM agents WHERE slug = 'categorizer';") == "1")
        check("seed leaves the budget at 0", scalar(owner, "SELECT budget_cents_month FROM agents WHERE slug = "
                                                    "'categorizer';") == "0")
        check("a re-seed does not reset a budget", ok(owner, "UPDATE agents SET budget_cents_month = 7 WHERE slug = "
                                                      "'categorizer';") and ok(owner, seed4) and
              scalar(owner, "SELECT budget_cents_month FROM agents WHERE slug = 'categorizer';") == "7")

        check("owner seeds a synthetic account and import", ok(owner, """
INSERT INTO accounts (name, institution, kind, owner, adapter) VALUES ('probe','m2bprobe','checking','cody','probe');
INSERT INTO imports (account_id, adapter, file_sha256, filename)
  SELECT id, 'm2bprobe', repeat('0', 64), 'probe' FROM accounts WHERE institution = 'm2bprobe';"""))
        rows = [("NORTHWIND FUEL", -4000), ("NORTHWIND FUEL", -2500), ("NORTHWIND FUEL", 900),
                ("VENMO PAYMENT", -1000), ("WINGTIP BOOKS", -1500)]
        values = ",".join(
            f"((SELECT id FROM accounts WHERE institution='m2bprobe'), (SELECT id FROM imports WHERE adapter='m2bprobe'),"
            f" current_date - {i + 1}, 'posted', {c}, '{d}', '{d}', 'cody', 'm2b-probe-{i}', 1)"
            for i, (d, c) in enumerate(rows))
        check("app inserts synthetic transactions", ok(app, "INSERT INTO transactions (account_id, import_id, "
              "posted_date, status, amount_cents, raw_description, merchant_norm, owner, dedupe_key, occurrence_idx) "
              "VALUES " + values + ";"))
        tx_state = lambda: scalar(owner, "SELECT md5(string_agg(id||':'||coalesce(category_id::text,'')||kind, ','"  # noqa
                                  " ORDER BY id)) FROM transactions;")                                         # noqa: E731

        cl = load("classify", "tools/classify.py")
        rv = load("review_suggestions", "tools/review_suggestions.py")
        cz = cl.cz
        sent = []

        def transport(body_bytes):
            sent.append(json.loads(body_bytes.decode("utf-8")))
            items = json.loads(sent[-1]["messages"][0]["content"])["items"]
            out = [{"merchant": it["merchant"], "category": "Gas" if "FUEL" in it["merchant"] else "Hobbies",
                    "kind": "spend", "confidence": 0.9, "why": "synthetic"} for it in items]
            return 200, {"content": [{"type": "text", "text": json.dumps(out)}], "stop_reason": "end_turn",
                         "usage": {"input_tokens": 1000, "output_tokens": 100}}

        prices = {"claude-scratch": {"input": cl.Decimal("1"), "output": cl.Decimal("5"),
                                     "extras": {"thinking": {"type": "disabled"}}}}
        opts = {"limit": 25, "max_cents": 100, "model": "claude-scratch", "escalate_model": "claude-scratch",
                "dry_run": False}
        store = cl.PsqlStore(app)

        # --- guard: budget is 0 / 7 cents from the seed checks above; set it to 0 for the first run
        ok(owner, "UPDATE agents SET budget_cents_month = 0 WHERE slug = 'categorizer';")
        before = tx_state()
        res = cl.run(store, opts, prices, transport)
        check("budget 0 refuses to call", res.stopped == "budget_not_set" and not sent and
              scalar(owner, "SELECT count(*) FROM payload_log;") == "0")
        for label, sql, expect in (
                ("agent disabled", "UPDATE agents SET budget_cents_month = 50, enabled = false", "agent_disabled"),
                ("department disabled", "UPDATE agents SET enabled = true; UPDATE departments SET enabled = false",
                 "department_disabled"),
                ("global_off", "UPDATE departments SET enabled = true; INSERT INTO settings (key, value) VALUES "
                 "('global_off','true')", "global_off")):
            ok(owner, sql + ";")
            check(f"kill switch: {label}", cl.run(store, opts, prices, transport).stopped == expect and not sent)
        ok(owner, "DELETE FROM settings WHERE key = 'global_off'; UPDATE departments SET enabled = true;")

        # --- a real run through the real grants
        dry = cl.run(store, dict(opts, dry_run=True), prices, transport)
        check("dry run: no call, no payload_log row", dry.dry_run and not sent and
              scalar(owner, "SELECT count(*) FROM payload_log;") == "0")
        res = cl.run(store, opts, prices, transport)
        check("one call, merchants grouped, VENMO row skipped", len(sent) == 1 and res.stats["skipped_p2p"] == 1 and
              len(json.loads(sent[0]["messages"][0]["content"])["items"]) == 2)
        check("payload_log holds the exact request text with usage and cost",
              scalar(owner, "SELECT bytes = octet_length(payload) AND tokens_in = 1000 AND tokens_out = 100 AND "
                     "cost_micro = 1500 FROM payload_log;") == "t" and
              json.loads(scalar(owner, "SELECT payload FROM payload_log;")) == sent[0])
        check("4 suggestions stored (3 fuel rows + 1 books row), all pending",
              scalar(owner, "SELECT count(*) FILTER (WHERE status = 'pending') || '/' || count(*) "
                     "FROM category_suggestions;") == "4/4")
        check("agents.spent_cents_month synced from the log (1500 micro -> 1 cent)",
              scalar(owner, "SELECT spent_cents_month FROM agents WHERE slug = 'categorizer';") == "1")
        check("transactions untouched by the classifier", tx_state() == before)
        res2 = cl.run(store, opts, prices, transport)
        check("second run has nothing to send", len(sent) == 1 and res2.stats["merchants_sent"] == 0)
        ok(owner, "UPDATE agents SET budget_cents_month = 1 WHERE slug = 'categorizer';")
        ok(owner, "UPDATE transactions SET merchant_norm = 'LITWARE CAFE' WHERE dedupe_key = 'm2b-probe-3';")
        res3 = cl.run(store, opts, prices, transport)
        check("monthly ceiling (1 cent spent of 1) stops the next call", res3.stopped == "monthly_budget_reached" and
              len(sent) == 1)
        check("ro (agents) can read suggestions but not payload_log",
              ok(ro, "SELECT count(*) FROM category_suggestions;") and not ok(ro, "SELECT count(*) FROM payload_log;"))

        # --- the review gate
        bad = lambda sql: not ok(app, sql)                                                           # noqa: E731
        check("app cannot edit a suggestion's category or delete one",
              bad("UPDATE category_suggestions SET category_id = category_id;") and
              bad("DELETE FROM category_suggestions;"))
        reviewer = rv.Reviewer(app)
        pending = reviewer.pending("NORTHWIND FUEL")
        check("review sees the merchant with mixed signs", len(pending["rows"]) == 3)
        try:
            rv.plan_accept(pending, "NORTHWIND FUEL")
            mixed_refused = False
        except rv.Refused:
            mixed_refused = True
        check("accept refuses mixed signs without --sign", mixed_refused)
        category, kind, sign, ids = rv.plan_accept(pending, "NORTHWIND FUEL", sign="negative")
        check("accept --sign negative creates one signed exact rule and marks 2 suggestions",
              reviewer.accept("NORTHWIND FUEL", category, kind, sign, ids) == (1, 2))
        check("the rule row is source=review, exact, negative",
              scalar(owner, "SELECT source || '/' || match_type || '/' || amount_sign FROM merchant_rules "
                     "WHERE pattern = 'NORTHWIND FUEL';") == "review/exact/negative")
        check("a second accept for the same pattern is refused by the database rule (nothing marked)",
              reviewer.accept("NORTHWIND FUEL", category, kind, sign, [ids[0]]) == (0, 0))
        check("the credit-side suggestion is still pending",
              scalar(owner, "SELECT count(*) FROM category_suggestions WHERE status = 'pending' AND "
                     "transaction_id = (SELECT id FROM transactions WHERE dedupe_key = 'm2b-probe-2');") == "1")
        check("reject marks the books suggestion", reviewer.reject([
            int(r["sid"]) for r in reviewer.pending("WINGTIP BOOKS")["rows"]]) == 1)

        # --- categorize applies the signed rule to the debit rows only
        plan, changed = cz.run(cz.PsqlStore(app), cz.load_map(), dry_run=False)
        got = owner("SELECT dedupe_key, coalesce((SELECT name FROM categories WHERE id = category_id), '') "
                    "FROM transactions ORDER BY dedupe_key;")[1].split()
        got = dict(line.split("|") for line in got)
        check("categorize applied the rule to the two debits", got["m2b-probe-0"] == "Gas" and got["m2b-probe-1"] == "Gas")
        check("the credit row stayed uncategorized (rule is negative-only)", got["m2b-probe-2"] == "")
        check("rule hit_count bumped", scalar(owner, "SELECT hit_count FROM merchant_rules WHERE pattern = "
                                              "'NORTHWIND FUEL';") == "2")
    finally:
        docker("rm", "-f", NAME)
    return finish(results)


def finish(results):
    fails = results.count(False)
    print(f"{len(results) - fails} pass, {fails} fail")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
