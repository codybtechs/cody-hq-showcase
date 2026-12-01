#!/usr/bin/env python3
"""Optional: the categorizer and exporter against a REAL, throwaway Postgres.   python3 -I -B tests/m2/scratch_categorize.py

Starts a scratch postgres:16-alpine container (own name, no published port, no network, random passwords that
exist only in this process and the container), builds the real roles and schema from db/init and db/migrations,
applies db/seed/003_categories.sql, loads a handful of synthetic rows, then proves:
  - codyhq_app can UPDATE merchant_norm/category_id/kind/owner/tags and CANNOT UPDATE amount_cents,
    raw_description, dedupe_key, source_category, posted_date, import_id;
  - the seed is idempotent and the app role cannot write categories;
  - tools/categorize.py (its real PsqlStore, only the transport is swapped) dry-runs without writing, applies,
    is idempotent, never overwrites a manual category and bumps rule hit_count;
  - tools/export_snapshot.py's SELECT runs as codyhq_ro and excludes transfer-like rows by kind.
It never touches codyhq-postgres or the business stack's containers. Prints "SKIP: reason" and exits 0 without docker.
Prints PASS/FAIL lines only: no row values.
"""
import importlib.util
import json
import os
import secrets
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
IMAGE = "postgres:16-alpine"
NAME = f"codyhq-scratch-m2a-{os.getpid()}"
LABELS = ("POSTGRES_PASSWORD", "CODYHQ_OWNER_PASSWORD", "CODYHQ_APP_PASSWORD", "CODYHQ_RO_PASSWORD", "N8N_DB_PASSWORD")


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def docker(*args, stdin=None, env=None):
    return subprocess.run(["docker", *args], input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env or os.environ)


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
            ["docker", "exec", "-i", "-e", pw_var, "-e", "CODYHQ_OWNER_PASSWORD", "-e", "CODYHQ_APP_PASSWORD",
             "-e", "CODYHQ_RO_PASSWORD", "-e", "N8N_DB_PASSWORD", NAME, "sh", "-c",
             f'PGPASSWORD="$(printenv {pw_var})" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 '
             f"-h 127.0.0.1 -U {user} -d {db} -f -"],
            input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        return p.returncode, p.stdout.decode("utf-8", "replace")

    owner = lambda sql: psql("codyhq_owner", "CODYHQ_OWNER_PASSWORD", sql)    # noqa: E731
    app = lambda sql: psql("codyhq_app", "CODYHQ_APP_PASSWORD", sql)          # noqa: E731
    ro = lambda sql: psql("codyhq_ro", "CODYHQ_RO_PASSWORD", sql)             # noqa: E731
    ok = lambda f, sql: f(sql)[0] == 0                                         # noqa: E731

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

        check("scratch roles and databases created from db/init", su(read("db", "init", "010_roles_and_dbs.sql"), "postgres") == 0)
        check("schema grants applied", su(read("db", "init", "020_codyhq_schema_grants.sql"), "codyhq") == 0)
        mig = sorted(os.listdir(os.path.join(ROOT, "db", "migrations")))
        applied = all(ok(owner, read("db", "migrations", m)) for m in mig)
        check(f"migrations {', '.join(m[:3] for m in mig)} apply as codyhq_owner", applied)
        if not applied:
            return finish(results)

        seed = read("db", "seed", "003_categories.sql")
        check("seed applies as codyhq_owner", ok(owner, seed))
        check("seed is idempotent (second apply, still 35 rows)", ok(owner, seed) and
              owner("SELECT count(*) FROM categories;")[1].strip() == "35")
        extra = read("db", "seed", "005_categories_extra.sql")
        check("seed 005 applies twice as codyhq_owner and the table holds 38 rows",
              ok(owner, extra) and ok(owner, extra) and
              owner("SELECT count(*) FROM categories;")[1].strip() == "38")
        more = read("db", "seed", "006_categories_more.sql")
        check("seed 006 applies twice as codyhq_owner and the table holds 41 rows",
              ok(owner, more) and ok(owner, more) and
              owner("SELECT count(*) FROM categories;")[1].strip() == "41")
        check("seed 006 rows have the agreed group and is_spend",
              owner("SELECT string_agg(name || ':' || grp || ':' || is_spend, ',' ORDER BY name) FROM categories "
                    "WHERE name IN ('Medical','Pets','Donations');")[1].strip()
              == "Donations:variable:true,Medical:variable:true,Pets:variable:true")
        check("seed 005 rows have the agreed group and is_spend",
              owner("SELECT string_agg(name || ':' || grp || ':' || is_spend, ',' ORDER BY name) FROM categories "
                    "WHERE name IN ('General Merchandise','Rewards','Side Income');")[1].strip()
              == "General Merchandise:variable:true,Rewards:income:false,Side Income:income:false")
        check("app role cannot write categories (seed is an owner action)",
              not ok(app, "INSERT INTO categories (name, grp, is_spend) VALUES ('Nope','variable',true);") and
              not ok(app, "UPDATE categories SET name = 'Nope' WHERE name = 'Gas';"))

        check("owner seeds a synthetic account and import", ok(owner, """
INSERT INTO accounts (name, institution, kind, owner, adapter) VALUES ('probe','m2aprobe','checking','cody','probe');
INSERT INTO imports (account_id, adapter, file_sha256, filename)
  SELECT id, 'm2aprobe', repeat('0', 64), 'probe' FROM accounts WHERE institution = 'm2aprobe';"""))
        rows = [("PURCHASE ACME GROCERY 12", -2500, "Groceries"), ("NORTHWIND FUEL 7", -4000, "Gasoline"),
                ("CARD AUTOPAY", 80000, "Payment"), ("EMPLOYER PAY", 300000, "Paycheck"),
                ("MYSTERY SHOP 5", -900, "Other"), ("WINGTIP BOOKS", -1500, "Hobbies"),
                ("MANUAL ONE", -700, "Groceries"), ("TAILSPIN AIR", -9000, "Purchase")]
        values = ",".join(
            f"((SELECT id FROM accounts WHERE institution='m2aprobe'), (SELECT id FROM imports WHERE adapter='m2aprobe'),"
            f" current_date - {i + 1}, 'posted', {c}, '{d}', 'cody', 'm2a-probe-{i}', 1, '{lab}')"
            for i, (d, c, lab) in enumerate(rows))
        check("app inserts synthetic transactions", ok(app, "INSERT INTO transactions (account_id, import_id, "
              "posted_date, status, amount_cents, raw_description, owner, dedupe_key, occurrence_idx, source_category) "
              "VALUES " + values + ";"))
        for col, val in (("amount_cents", "-1"), ("raw_description", "'x'"), ("dedupe_key", "'x'"),
                         ("source_category", "'x'"), ("posted_date", "DATE '2001-01-01'"), ("import_id", "import_id")):
            check(f"app cannot UPDATE transactions.{col}", not ok(app, f"UPDATE transactions SET {col} = {val} "
                                                                     "WHERE dedupe_key = 'm2a-probe-0';"))
        check("app can UPDATE the classification columns", ok(app, "UPDATE transactions SET merchant_norm = 'X', "
              "kind = 'spend', owner = 'joint', tags = ARRAY['t'] WHERE dedupe_key = 'm2a-probe-0';"))
        check("restore probe row", ok(app, "UPDATE transactions SET merchant_norm = NULL, kind = 'unknown', "
              "owner = 'cody', tags = '{}' WHERE dedupe_key = 'm2a-probe-0';"))
        # a manual category the categorizer must keep
        check("manual category set through the app role", ok(app, "UPDATE transactions SET category_id = "
              "(SELECT id FROM categories WHERE name = 'Hobbies'), kind = 'spend' WHERE dedupe_key = 'm2a-probe-6';"))
        check("app can add a rule (INSERT) and cannot edit its pattern", ok(app,
              "INSERT INTO merchant_rules (pattern, match_type, category_id, kind, source) VALUES "
              "('WINGTIP', 'contains', (SELECT id FROM categories WHERE name = 'Movies & Music'), 'spend', 'manual');") and
              not ok(app, "UPDATE merchant_rules SET pattern = 'x';"))

        cz = load("categorize", "tools/categorize.py")
        cmap = cz.load_map()
        store = cz.PsqlStore(app)

        def state():
            return owner("SELECT dedupe_key, coalesce(category_id::text,''), kind, coalesce(merchant_norm,'') "
                         "FROM transactions ORDER BY dedupe_key;")[1]

        before = state()
        plan, changed = cz.run(store, cmap, dry_run=True)
        check("dry run reports counts and writes nothing", state() == before and changed > 0 and plan.seen == 7 and
              owner("SELECT hit_count FROM merchant_rules;")[1].strip() == "0")
        plan, changed = cz.run(store, cmap, dry_run=False)
        s = {line.split("|")[0]: line.split("|") for line in state().splitlines()}
        cat = lambda name: owner(f"SELECT id FROM categories WHERE name = '{name}';")[1].strip()   # noqa: E731
        check("rows resolve by label and rule", s["m2a-probe-0"][1] == cat("Groceries") and s["m2a-probe-1"][1] == cat("Gas")
              and s["m2a-probe-2"][1] == cat("Card Payment Received") and s["m2a-probe-3"][1] == cat("Paycheck")
              and s["m2a-probe-5"][1] == cat("Movies & Music"))
        check("generic labels stay unresolved with merchant_norm filled", s["m2a-probe-4"][1] == "" and
              s["m2a-probe-4"][3] == "MYSTERY SHOP" and s["m2a-probe-7"][1] == "")
        check("manual category untouched", s["m2a-probe-6"][1] == cat("Hobbies"))
        check("kind follows the map", s["m2a-probe-2"][2] == "transfer" and s["m2a-probe-3"][2] == "income")
        check("rule hit_count bumped once", owner("SELECT hit_count FROM merchant_rules;")[1].strip() == "1")
        again = state()
        _, changed2 = cz.run(store, cmap, dry_run=False)
        check("re-run changes nothing", changed2 == 0 and state() == again and
              owner("SELECT hit_count FROM merchant_rules;")[1].strip() == "1")

        import tempfile
        ex = load("export_snapshot", "tools/export_snapshot.py")
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "ledger.json")
            runner = lambda sql: ro(sql)                                                   # noqa: E731
            doc = None
            try:
                doc = ex.export(out, runner=runner)
            except Exception:
                pass
        tot = lambda k: sum(m[k] for m in doc["monthly_all"]) if doc else None             # noqa: E731
        check("exporter SELECT runs as codyhq_ro; kind keeps the card payment out of in/out",
              doc is not None and doc["schema"] == 2 and tot("income_cents") == 300000 and
              tot("spend_cents") == 2500 + 4000 + 900 + 1500 + 700 + 9000 and tot("transfers_cents") == 80000)
    finally:
        docker("rm", "-f", NAME)
    return finish(results)


def finish(results):
    fails = results.count(False)
    print(f"{len(results) - fails} pass, {fails} fail")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
