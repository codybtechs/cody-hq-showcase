"""M2a deterministic categorizer. Offline, synthetic data only:  python3 -I -B tests/m2/test_categorize.py

Everything runs against MemoryStore (same contract as the Postgres store) or a fake psql runner; no database,
no network, no real value. Invented merchants, invented amounts.
"""
import contextlib
import importlib.util
import io
import json
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


cz = _load("categorize", "tools/categorize.py")
CMAP = cz.load_map()

def _text(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _json_file(path):
    return json.loads(_text(path))


SEED_SQL = _text(os.path.join(ROOT, "db", "seed", "003_categories.sql"))
SEED = re.findall(r"^\s*\('([^']+)',\s*'([a-z_]+)',\s*(true|false)\)", SEED_SQL, re.M)
CATS = [{"id": i + 1, "name": n} for i, (n, _, _) in enumerate(SEED)]
CID = {c["name"]: c["id"] for c in CATS}


def row(i, raw, label=None, cents=-1000, **kw):
    return dict({"id": i, "raw": raw, "source_category": label, "amount_cents": cents, "merchant_norm": None,
                 "kind": "unknown", "owner": "cody", "tags": []}, **kw)


def store(rows, rules=(), cats=None):
    return cz.MemoryStore(CATS if cats is None else cats, rules, rows)


def by_id(st):
    return {r["id"]: r for r in st.rows}


class MerchantNorm(unittest.TestCase):
    CASES = [
        ("PURCHASE ACME GROCERY #1234", "ACME GROCERY"),
        ("DEBIT CARD PURCHASE POS NORTHWIND FUEL 0042", "NORTHWIND FUEL"),
        ("ACH DEBIT UTILITY CO 99", "UTILITY CO"),
        ("CHECKCARD 0105 CONTOSO COFFEE", "CONTOSO COFFEE"),
        ("POS - TAILSPIN AIR", "TAILSPIN AIR"),
        ("pos  adventure   cafe", "ADVENTURE CAFE"),
        ("POSTAL SERVICE 12", "POSTAL SERVICE"),             # POS is a token, not a prefix of POSTAL
        ("PURCHASED GOODS CO", "PURCHASED GOODS CO"),        # nor PURCHASE of PURCHASED
        ("STORE #12 ANYTOWN ST", "STORE ANYTOWN ST"),
        ("  Mixed\tCase \n Name  ", "MIXED CASE NAME"),
        ("LITWARE PHARMACY #####", "LITWARE PHARMACY"),
        ("12345", None),
        ("PURCHASE", None),
        ("", None),
        (None, None),
    ]

    def test_cases(self):
        for raw, want in self.CASES:
            self.assertEqual(cz.merchant_norm(raw), want, raw)

    def test_trimmed_to_80(self):
        out = cz.merchant_norm("PURCHASE " + "WINGTIP " * 30)
        self.assertLessEqual(len(out), 80)
        self.assertGreater(len(out), 70)
        self.assertEqual(out, out.strip())

    def test_deterministic(self):
        s = "DEBIT CARD PURCHASE BLUE YONDER TOLL 5521"
        self.assertEqual(cz.merchant_norm(s), cz.merchant_norm(s))


class BankLabels(unittest.TestCase):
    def test_every_mapped_label_resolves(self):
        rows, want = [], {}
        for i, (label, ent) in enumerate(_json_file(cz.DEFAULT_MAP)["labels"].items(), 1):
            cents = 25000 if ent.get("amount_sign") == "positive" or ent["kind"] == "income" else -2500
            rows.append(row(i, f"SYNTH SHOP {i}", label, cents))
            want[i] = (CID[ent["category"]], ent["kind"])
        st = store(rows)
        plan, changed = cz.run(st, CMAP, dry_run=False)
        self.assertEqual(changed, len(rows))
        self.assertEqual(plan.outcome["bank_label"], len(rows))
        for i, (cid, kind) in want.items():
            r = by_id(st)[i]
            self.assertEqual((r["category_id"], r["kind"]), (cid, kind), r["source_category"])
        self.assertEqual(plan.outcome["unresolved"], 0)

    def test_spec_examples(self):
        st = store([row(1, "ACME", "Groceries"), row(2, "CARD CO", "Credit Card Payment", -50000),
                    row(3, "MOVE", "Transfer", -10000), row(4, "401K", "Retirement", -20000),
                    row(5, "EMPLOYER", "Paycheck", 300000), row(6, "BANK", "Interest", 12),
                    row(7, "AUTOPAY", "Payment", 40000), row(8, "NORTHWIND", "Gasoline"), row(9, "NORTHWIND", "Gas")])
        cz.run(st, CMAP, False)
        g = by_id(st)
        self.assertEqual([(g[i]["kind"]) for i in range(1, 8)],
                         ["spend", "debt_payment", "transfer", "investment_transfer", "income", "interest", "transfer"])
        self.assertEqual(g[7]["category_id"], CID["Card Payment Received"])
        self.assertEqual(g[8]["category_id"], CID["Gas"])
        self.assertEqual(g[9]["category_id"], CID["Gas"])

    def test_label_match_is_case_insensitive_and_trimmed(self):
        st = store([row(1, "X", "  groceries "), row(2, "Y", "FAST FOOD")])
        cz.run(st, CMAP, False)
        self.assertEqual([r["category_id"] for r in st.rows], [CID["Groceries"], CID["Fast Food"]])

    def test_generic_unknown_and_missing_labels_stay_unresolved(self):
        rows = [row(1, "PURCHASE SOME SHOP 42", "Other"), row(2, "A", "Purchase"), row(3, "B", "(none)"),
                row(4, "C", None), row(5, "D", ""), row(6, "E MYSTERY", "Hovercraft Repair"),
                row(7, "F", "Payment", -4000)]                    # Payment is only a card payment when positive
        st = store(rows)
        plan, changed = cz.run(st, CMAP, False)
        self.assertTrue(all(r["category_id"] is None for r in st.rows))
        self.assertEqual(plan.outcome["unresolved"], 7)
        self.assertEqual(dict(plan.reasons), {"generic_label": 2, "no_label": 3, "unknown_label": 1, "sign_mismatch": 1})
        self.assertEqual(dict(plan.unknown_labels), {"Hovercraft Repair": 1})
        self.assertEqual(by_id(st)[1]["merchant_norm"], "SOME SHOP", "merchant_norm is still filled in")
        self.assertEqual(by_id(st)[1]["kind"], "unknown")

    def test_category_missing_from_table_is_unresolved_and_reported(self):
        st = store([row(1, "X", "Groceries")], cats=[{"id": 1, "name": "Gas"}])
        plan, _ = cz.run(st, CMAP, False)
        self.assertIsNone(st.rows[0]["category_id"])
        self.assertEqual(plan.reasons["category_missing"], 1)
        self.assertEqual(plan.missing_categories, {"Groceries"})


class Rules(unittest.TestCase):
    def rule(self, i, pat, mt, cat, **kw):
        return dict({"id": i, "pattern": pat, "match_type": mt, "category_id": CID[cat], "kind": "spend",
                     "owner_override": None, "tags": []}, **kw)

    def test_precedence_exact_over_contains_over_regex(self):
        rules = [self.rule(1, r"ACME.*", "regex", "Hobbies"),
                 self.rule(2, "ACME", "contains", "Clothing"),
                 self.rule(3, "ACME GROCERY", "exact", "Groceries"),
                 self.rule(4, "ACME GROCERY OUTLET", "contains", "Electronics")]
        st = store([row(1, "PURCHASE ACME GROCERY #9", "Other"), row(2, "ACME GROCERY OUTLET 12", "Other"),
                    row(3, "ACME HARDWARE", None), row(4, "WINGTIP ACME", None)], rules)
        plan, _ = cz.run(st, CMAP, False)
        g = by_id(st)
        self.assertEqual(g[1]["category_id"], CID["Groceries"], "exact beats contains and regex")
        self.assertEqual(g[2]["category_id"], CID["Electronics"], "longest contains wins")
        self.assertEqual(g[3]["category_id"], CID["Clothing"], "contains beats regex")
        self.assertEqual(g[4]["category_id"], CID["Clothing"])
        self.assertEqual(plan.outcome["rule"], 4)
        hits = {r["id"]: r["hit_count"] for r in st.rules}
        self.assertEqual(hits, {1: 0, 2: 2, 3: 1, 4: 1})

    def test_regex_alone_and_rule_beats_bank_label(self):
        rules = [self.rule(1, r"^(NORTHWIND|CONTOSO) ", "regex", "Coffee Shop")]
        st = store([row(1, "CONTOSO COFFEE 4", "Restaurants"), row(2, "WINGTIP BOOKS", "Hobbies")], rules)
        plan, _ = cz.run(st, CMAP, False)
        self.assertEqual(by_id(st)[1]["category_id"], CID["Coffee Shop"])
        self.assertEqual(by_id(st)[2]["category_id"], CID["Hobbies"], "no rule: falls back to the bank label")
        self.assertEqual((plan.outcome["rule"], plan.outcome["bank_label"]), (1, 1))

    def test_rule_owner_override_tags_and_kind(self):
        rules = [self.rule(1, "TAILSPIN AIR", "contains", "Admission & Tickets", kind=None, owner_override="partner",
                           tags=["travel", "review-me"])]
        st = store([row(1, "TAILSPIN AIR 77", None, tags=["travel"], kind="refund")], rules)
        cz.run(st, CMAP, False)
        r = st.rows[0]
        self.assertEqual((r["owner"], r["kind"], r["tags"]), ("partner", "refund", ["review-me", "travel"]))

    def test_amount_sign_restricts_a_rule_to_that_sign(self):
        rules = [self.rule(1, "NORTHWIND FUEL", "exact", "Gas", amount_sign="negative"),
                 self.rule(2, "NORTHWIND FUEL", "contains", "Hobbies", amount_sign="positive"),
                 self.rule(3, "WINGTIP", "contains", "Hobbies", amount_sign="positive")]
        st = store([row(1, "NORTHWIND FUEL", None, -2500), row(2, "NORTHWIND FUEL", None, 900),
                    row(3, "WINGTIP BOOKS", None, -500), row(4, "WINGTIP BOOKS", None, 500),
                    row(5, "WINGTIP BOOKS", None, 0)], rules)
        plan, _ = cz.run(st, CMAP, False)
        g = by_id(st)
        self.assertEqual(g[1]["category_id"], CID["Gas"])
        self.assertEqual(g[2]["category_id"], CID["Hobbies"], "the debit-only exact rule skips a credit")
        self.assertIsNone(g[3]["category_id"], "a credit-only rule never matches a debit")
        self.assertEqual(g[4]["category_id"], CID["Hobbies"])
        self.assertIsNone(g[5]["category_id"], "zero matches neither sign")
        self.assertEqual({r["id"]: r["hit_count"] for r in st.rules}, {1: 1, 2: 1, 3: 1})

    def test_unsigned_rule_and_bad_sign(self):
        rules = [self.rule(1, "ACME", "contains", "Groceries", amount_sign=None),
                 self.rule(2, "BETA", "contains", "Groceries", amount_sign="sideways")]
        st = store([row(1, "ACME", None, -5), row(2, "ACME", None, 5), row(3, "BETA", None, -5)], rules)
        cz.run(st, CMAP, False)
        self.assertEqual([r["category_id"] for r in st.rows], [CID["Groceries"], CID["Groceries"], None])

    def test_load_sql_reads_amount_sign_and_still_only_updates_granted_columns(self):
        self.assertIn("'amount_sign', amount_sign", cz.LOAD_SQL)
        self.assertNotIn("amount_sign", cz.build_apply_sql([{"id": 1, "merchant_norm": "X", "category_id": 1,
                                                              "kind": "spend", "owner": None, "tags": []}], {1: 1}, False))

    def test_rule_without_category_and_bad_regex_are_ignored(self):
        rules = [dict(self.rule(1, "ACME", "contains", "Groceries"), category_id=None),
                 self.rule(2, "(unclosed", "regex", "Groceries")]
        st = store([row(1, "ACME STORE", None)], rules)
        plan, _ = cz.run(st, CMAP, False)
        self.assertIsNone(st.rows[0]["category_id"])
        self.assertEqual(plan.bad_rules, 1)
        self.assertEqual([r["hit_count"] for r in st.rules], [0, 0])


class SafetyAndIdempotence(unittest.TestCase):
    def test_manual_category_is_never_overwritten(self):
        rules = [{"id": 1, "pattern": "ACME", "match_type": "contains", "category_id": CID["Hobbies"], "kind": "spend",
                  "owner_override": "joint", "tags": ["x"]}]
        st = store([row(1, "ACME GROCERY", "Groceries", category_id=CID["Clothing"], kind="refund",
                        merchant_norm="MY OWN", owner="partner")], rules)
        plan, changed = cz.run(st, CMAP, False)
        r = st.rows[0]
        self.assertEqual((plan.seen, changed), (0, 0))
        self.assertEqual((r["category_id"], r["kind"], r["merchant_norm"], r["owner"], r["tags"]),
                         (CID["Clothing"], "refund", "MY OWN", "partner", []))
        self.assertEqual(st.rules[0]["hit_count"], 0)

    def test_rerun_is_idempotent(self):
        rows = [row(1, "PURCHASE ACME GROCERY 12", "Groceries"), row(2, "PURCHASE MYSTERY SHOP", "Other"),
                row(3, "TAILSPIN", "Gas"), row(4, "AUTOPAY", "Payment", 9000)]
        rules = [{"id": 1, "pattern": "TAILSPIN", "match_type": "contains", "category_id": CID["Hobbies"],
                  "kind": "spend", "owner_override": None, "tags": []}]
        st = store(rows, rules)
        _, first = cz.run(st, CMAP, False)
        snap = json.dumps([st.rows, st.rules], sort_keys=True)
        plan2, second = cz.run(st, CMAP, False)
        self.assertGreater(first, 0)
        self.assertEqual(second, 0)
        self.assertEqual(plan2.seen, 1, "only the still-unresolved row is looked at again")
        self.assertEqual(plan2.hits, {})
        self.assertEqual(json.dumps([st.rows, st.rules], sort_keys=True), snap)

    def test_dry_run_changes_nothing_but_reports_the_same_counts(self):
        rows = [row(1, "ACME", "Groceries"), row(2, "SHOP", "Other")]
        st = store(rows)
        before = json.dumps(st.rows, sort_keys=True)
        plan, changed = cz.run(st, CMAP, dry_run=True)
        self.assertEqual(json.dumps(st.rows, sort_keys=True), before)
        self.assertEqual((changed, plan.outcome["bank_label"], plan.outcome["unresolved"]), (2, 1, 1))

    def test_empty_categories_table_refuses_with_exit_2(self):
        err, out = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            rc = cz.main(["--dry-run"], store=store([row(1, "ACME", "Groceries")], cats=[]))
        self.assertEqual(rc, 2)
        self.assertIn("categories table is empty", err.getvalue())
        self.assertEqual(out.getvalue(), "")

    def test_bad_map_refuses(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for text in ("{", "{}", '{"labels": {"X": {"category": "Y", "kind": "nonsense"}}}',
                         '{"labels": {"X": {"category": "Y", "kind": "spend", "amount_sign": "sideways"}}}'):
                p = os.path.join(d, "m.json")
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(text)
                with self.assertRaises(cz.CategorizeError):
                    cz.load_map(p)

    def test_output_is_counts_and_merchant_names_only(self):
        canary_digits = "4" + "1" * 15      # a card-number lookalike, built at run time
        rows = [row(1, f"PURCHASE QUUX WIDGETS {canary_digits}", "Other", -123456),
                row(2, "ACME GROCERY 2030-01-15", "Groceries", -98765),
                row(3, "ACME GROCERY", "Hovercraft 99887", -5)]
        st = store(rows)
        plan, changed = cz.run(st, CMAP, True)
        text = "\n".join(cz.report_lines(plan, changed, True))
        self.assertIn("QUUX WIDGETS", text)
        for banned in (canary_digits, "123456", "1234.56", "98765", "987.65", "2030", "99887", "PURCHASE"):
            self.assertNotIn(banned, text)
        self.assertIn("rows_seen=3", text)

    def test_top_unresolved_is_capped_at_15_and_sorted(self):
        rows = [row(i, f"SHOP {chr(65 + i % 26)}{chr(65 + i // 26)}", "Other") for i in range(1, 40)]
        rows += [row(100 + k, "BUSY MERCHANT", "Other") for k in range(5)]
        st = store(rows)
        plan, changed = cz.run(st, CMAP, True)
        lines = cz.report_lines(plan, changed, True)
        top = lines[lines.index(next(x for x in lines if x.startswith("top_unresolved"))) + 1:]
        self.assertEqual(len(top), 15)
        self.assertTrue(top[0].strip().startswith("5") and top[0].endswith("BUSY MERCHANT"))


class SqlBuilder(unittest.TestCase):
    UPDATES = [{"id": 7, "merchant_norm": "O'REILLY AUTO", "category_id": 4, "kind": "spend", "owner": "partner",
                "tags": ["a'b"]},
               {"id": 8, "merchant_norm": None, "category_id": None, "kind": None, "owner": None, "tags": []}]

    def test_only_app_updatable_columns_are_set(self):
        sql = cz.build_apply_sql(self.UPDATES, {3: 2}, dry_run=False)
        sets = re.findall(r"UPDATE (\w+) \w* ?SET (.*?)(?:\nFROM|\sFROM)", sql, re.S)
        cols = {}
        for table, body in sets:
            cols.setdefault(table, set()).update(re.findall(r"(\w+) = ", body))
        self.assertEqual(cols["transactions"], set(cz.TRANSACTION_COLUMNS))
        self.assertEqual(cols["merchant_rules"], set(cz.RULE_COLUMNS))
        granted = {"merchant_norm", "category_id", "kind", "owner", "transfer_pair_id", "tags", "needs_review",
                   "review_reason"}
        self.assertLessEqual(cols["transactions"], granted)
        for banned in ("amount_cents =", "raw_description =", "dedupe_key =", "posted_date =", "source_category =",
                       "occurrence_idx =", "import_id =", "account_id =", "DELETE", "INSERT", "TRUNCATE"):
            self.assertNotIn(banned, sql)

    def test_transaction_control_quoting_and_guard(self):
        live = cz.build_apply_sql(self.UPDATES, {}, dry_run=False)
        dry = cz.build_apply_sql(self.UPDATES, {}, dry_run=True)
        self.assertTrue(live.rstrip().endswith("COMMIT;") and dry.rstrip().endswith("ROLLBACK;"))
        self.assertEqual(live.count("BEGIN;"), 1)
        self.assertIn("'O''REILLY AUTO'", live)
        self.assertIn("ARRAY['a''b']::text[]", live)
        self.assertIn("t.category_id IS NULL", live, "never overwrites a row someone categorized meanwhile")

    def test_large_runs_are_batched_in_one_transaction(self):
        ups = [{"id": i, "merchant_norm": "X", "category_id": 1, "kind": "spend", "owner": None, "tags": []}
               for i in range(1, cz.BATCH * 2 + 5)]
        sql = cz.build_apply_sql(ups, {}, False)
        self.assertEqual(sql.count("UPDATE transactions"), 3)
        self.assertEqual(sql.count("BEGIN;"), 1)


class PsqlStoreContract(unittest.TestCase):
    def fake(self, payload=None, rc=0, out=None):
        sent = []

        def run(sql):
            sent.append(sql)
            if out is not None:
                return rc, out
            return rc, "noise\n" + json.dumps(payload) + "\n"
        run.sent = sent
        return run

    def test_load_reads_only_and_parses(self):
        payload = {"categories": CATS, "rules": [], "rows": [row(1, "X")]}
        run = self.fake(payload)
        data = cz.PsqlStore(run).load()
        self.assertEqual(len(data["rows"]), 1)
        sql = run.sent[0]
        self.assertIn("BEGIN READ ONLY", sql)
        self.assertIn("category_id IS NULL", sql)
        self.assertNotRegex(sql, r"(?i)\b(UPDATE|INSERT|DELETE)\b")

    def test_apply_counts_updated_rows(self):
        st = cz.PsqlStore(self.fake(out="u|2\nu|3\n"))
        self.assertEqual(st.apply(SqlBuilder.UPDATES, {}, False), 5)

    def test_failure_prints_a_fixed_message_only(self):
        err, out = io.StringIO(), io.StringIO()
        canary = "CANARY-SHOULD-NEVER-PRINT"
        st = cz.PsqlStore(self.fake(rc=1, out=canary))
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            rc = cz.main([], store=st)
        self.assertEqual(rc, 1)
        self.assertNotIn(canary, err.getvalue() + out.getvalue())
        self.assertIn("details suppressed", err.getvalue())

    def test_docker_pattern_reads_password_inside_the_container(self):
        src = _text(os.path.join(ROOT, "tools", "categorize.py"))
        self.assertIn("PW_VAR=CODYHQ_APP_PASSWORD", src)
        self.assertIn("codyhq_app", src)
        self.assertNotIn("codyhq_owner", src)
        self.assertNotIn("print(p.stderr", src)
        self.assertNotRegex(src, r"(?i)anthropic|api[_-]?key|requests|urllib|http\.client|socket")


class SeedAndConfig(unittest.TestCase):
    NAMES = ["Mortgage & Rent", "Electric", "Cable & Internet", "Phone", "Insurance", "Groceries", "Restaurants",
             "Fast Food", "Coffee Shop", "Gas", "Auto Parts & Service", "Parking", "Public Transportation",
             "Home Supplies", "Electronics", "Clothing", "Hair", "Pharmacy", "Hobbies", "Admission & Tickets",
             "Movies & Music", "Membership", "Fees", "Taxes", "Accounting Fees", "Paycheck", "Interest",
             "Credit Card Payment", "Transfer", "Card Payment Received", "Retirement", "Uncategorized",
             "Water", "Loan Payment", "Loan Proceeds"]
    EXTRA = ["General Merchandise", "Rewards", "Side Income"]   # seed 005

    def test_taxonomy_is_exactly_what_was_agreed(self):
        self.assertEqual(sorted(n for n, _, _ in SEED), sorted(self.NAMES))   # seed 003 only
        grp = {n: (g, s) for n, g, s in SEED}
        self.assertEqual(grp["Mortgage & Rent"], ("fixed", "true"))
        self.assertEqual(grp["Taxes"], ("variable", "true"))
        self.assertEqual(grp["Paycheck"][0], "income")
        self.assertEqual(grp["Credit Card Payment"][0], "debt")
        self.assertEqual(grp["Transfer"][0], "transfer")
        self.assertEqual(grp["Card Payment Received"][0], "transfer")
        self.assertEqual(grp["Retirement"][0], "savings")
        self.assertEqual(grp["Uncategorized"], ("variable", "true"))
        self.assertEqual(len(SEED), 35)
        self.assertEqual(grp["Water"], ("fixed", "true"))
        self.assertEqual(grp["Loan Payment"], ("debt", "true"))
        self.assertEqual(grp["Loan Proceeds"], ("transfer", "false"))
        self.assertTrue(all(g in ("fixed", "variable", "income", "debt", "savings", "business_review", "transfer")
                            for _, g, _ in SEED))

    def test_seed_is_idempotent_and_data_free(self):
        code = re.sub(r"--.*", "", SEED_SQL)
        self.assertIn("ON CONFLICT (name) DO NOTHING", code)
        self.assertEqual(len(re.findall(r"(?i)\bINSERT INTO\b", code)), 1)
        self.assertNotRegex(code, r"(?i)\b(UPDATE|DELETE|TRUNCATE|DROP|ALTER|COPY)\b")
        self.assertNotRegex(code, r"\d{4,}")
        self.assertNotIn("business_review", code, "Taxes and Accounting Fees are not auto-tagged")
        self.assertNotIn("business-review", code.lower())
        self.assertFalse(os.path.exists(os.path.join(ROOT, "db", "migrations", "003_categories.sql")),
                         "seed is never in db/migrations (not auto-applied)")

    def test_every_map_target_is_in_the_seed(self):
        names = {n for n, _, _ in SEED}
        self.assertLessEqual(CMAP.names(), names)
        self.assertEqual(CMAP.labels["gasoline"][0], "Gas")
        self.assertEqual(CMAP.labels["payment"], ("Card Payment Received", "transfer", "positive"))
        self.assertEqual(CMAP.unresolved, {"other", "purchase", "(none)"})
        self.assertLessEqual({k for k in CMAP.labels}, {k for k in CMAP.labels} - CMAP.unresolved)

    def test_view_config_knows_the_new_names(self):
        view = _json_file(os.path.join(ROOT, "config", "ledger_view.json"))
        shown = {x.casefold() for labels in view["groups"].values() for x in labels}
        for n in ("Gas", "Taxes", "Accounting Fees", "Fees", "Hair", "Membership", "Uncategorized"):
            self.assertIn(n.casefold(), shown, n)
        self.assertEqual(list(view["groups"])[-1], "Uncategorized")
        self.assertIn("Water", view["groups"]["Home & Bills"])
        self.assertEqual(view["groups"]["Debt Service"], ["Loan Payment"])
        every = [c for labels in view["groups"].values() for c in labels]
        self.assertNotIn("Loan Proceeds", every, "kind=transfer keeps it out of in/out; no spend group")


class ExtraSeed(unittest.TestCase):
    """db/seed/005_categories_extra.sql: three categories on top of seed 003 (35 -> 38)."""
    SQL = _text(os.path.join(ROOT, "db", "seed", "005_categories_extra.sql"))
    ROWS = re.findall(r"^\s*\('([^']+)',\s*'([a-z_]+)',\s*(true|false)\)", SQL, re.M)

    def test_rows(self):
        self.assertEqual({n: (g, s) for n, g, s in self.ROWS},
                         {"General Merchandise": ("variable", "true"), "Rewards": ("income", "false"),
                          "Side Income": ("income", "false")})
        self.assertEqual(len(SEED) + len(self.ROWS), 38)
        self.assertFalse({n for n, _, _ in SEED} & {n for n, _, _ in self.ROWS}, "no overlap with seed 003")

    def test_idempotent_data_free_and_not_a_migration(self):
        code = re.sub(r"--.*", "", self.SQL)
        self.assertIn("ON CONFLICT (name) DO NOTHING", code)
        self.assertEqual(len(re.findall(r"(?i)\bINSERT INTO\b", code)), 1)
        self.assertNotRegex(code, r"(?i)\b(UPDATE|DELETE|TRUNCATE|DROP|ALTER|COPY)\b")
        self.assertNotRegex(code, r"\d{4,}")
        self.assertFalse(os.path.exists(os.path.join(ROOT, "db", "migrations", "005_categories_extra.sql")))

    def test_view_config(self):
        view = _json_file(os.path.join(ROOT, "config", "ledger_view.json"))
        self.assertIn("General Merchandise", view["groups"]["Shopping"])
        every = [c for labels in view["groups"].values() for c in labels]
        self.assertEqual(every.count("General Merchandise"), 1)
        for n in ("Rewards", "Side Income"):
            self.assertNotIn(n, every, "income categories are not spend groups (like Paycheck)")
        self.assertEqual(len(view["groups"]), 9, "no new group, so no new palette colour")


class MoreSeed(unittest.TestCase):
    """db/seed/006_categories_more.sql: three categories on top of seeds 003 and 005 (38 -> 41)."""
    SQL = _text(os.path.join(ROOT, "db", "seed", "006_categories_more.sql"))
    ROWS = re.findall(r"^\s*\('([^']+)',\s*'([a-z_]+)',\s*(true|false)\)", SQL, re.M)
    EXTRA = re.findall(r"^\s*\('([^']+)',\s*'([a-z_]+)',\s*(true|false)\)",
                       _text(os.path.join(ROOT, "db", "seed", "005_categories_extra.sql")), re.M)

    def test_rows(self):
        self.assertEqual({n: (g, s) for n, g, s in self.ROWS},
                         {"Medical": ("variable", "true"), "Pets": ("variable", "true"),
                          "Donations": ("variable", "true")})
        self.assertEqual(len(SEED) + len(self.EXTRA) + len(self.ROWS), 41)
        names = [n for n, _, _ in SEED + self.EXTRA + self.ROWS]
        self.assertEqual(len(names), len(set(names)), "no overlap between seeds")

    def test_idempotent_data_free_and_not_a_migration(self):
        code = re.sub(r"--.*", "", self.SQL)
        self.assertIn("ON CONFLICT (name) DO NOTHING", code)
        self.assertEqual(len(re.findall(r"(?i)\bINSERT INTO\b", code)), 1)
        self.assertNotRegex(code, r"(?i)\b(UPDATE|DELETE|TRUNCATE|DROP|ALTER|COPY)\b")
        self.assertNotRegex(code, r"\d{4,}")
        self.assertFalse(os.path.exists(os.path.join(ROOT, "db", "migrations", "006_categories_more.sql")))

    def test_view_config(self):
        view = _json_file(os.path.join(ROOT, "config", "ledger_view.json"))
        g = view["groups"]
        self.assertIn("Medical", g["Home & Bills"])
        self.assertIn("Pets", g["Home & Bills"])
        self.assertIn("Donations", g["Fun & Hobbies"])
        every = [c for labels in g.values() for c in labels]
        for n in ("Medical", "Pets", "Donations"):
            self.assertEqual(every.count(n), 1, n)
        self.assertEqual(len(g), 9, "no new group, so no new palette colour")


class MailboxNotice(unittest.TestCase):
    """Farmhouse mailbox rows: one on finish, a warn on failure, counts only, and never able to fail the tool."""

    def run_main(self, st, argv=(), notify=None):
        calls = []
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = cz.main(list(argv), store=st, notify=notify or (lambda *a: calls.append(a)))
        return rc, calls

    def test_finish_row_has_counts_and_no_merchant_or_amount(self):
        st = store([row(1, "PURCHASE ACME GROCERY 12", "Groceries", -123456), row(2, "PURCHASE MYSTERY SHOP", "Other", -98765)])
        rc, calls = self.run_main(st)
        self.assertEqual((rc, calls), (0, [("info", "1 transactions categorized, 1 need review")]))
        self.assertNotRegex(repr(calls), r"ACME|MYSTERY|\d{4}")

    def test_nothing_to_categorize_posts_nothing_and_dry_run_posts_nothing(self):
        self.assertEqual(self.run_main(store([]))[1], [])
        self.assertEqual(self.run_main(store([row(1, "ACME", "Groceries")]), ["--dry-run"])[1], [])

    def test_failures_are_warn_rows_with_fixed_text(self):
        rc, calls = self.run_main(store([row(1, "ACME", "Groceries")], cats=[]))
        self.assertEqual((rc, [c[:2] for c in calls]), (2, [("warn", "Categorizer refused to run")]))

        class Down:
            def load(self):
                raise cz.DatabaseError("boom " + "4111111111111111")
        rc, calls = self.run_main(Down())
        self.assertEqual((rc, [c[:2] for c in calls]), (1, [("warn", "Categorizer failed")]))
        self.assertNotIn("4111", repr(calls))

    def test_a_broken_mailbox_never_changes_the_result(self):
        def boom(*a):
            raise RuntimeError("mailbox down")
        self.assertEqual(self.run_main(store([row(1, "ACME", "Groceries")]), notify=boom)[0], 0)

    def test_real_runs_use_the_mailbox_tool_but_injected_stores_never_do(self):
        seen, orig_store, orig_notify = [], cz.PsqlStore, cz._notify
        cz.PsqlStore = lambda: store([row(1, "ACME", "Groceries")])
        cz._notify = lambda *a: seen.append(a)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cz.main([]), 0)
                self.assertEqual(len(seen), 1)
                cz.main(["--dry-run"])
                cz.main([], store=store([row(1, "ACME", "Groceries")]))
        finally:
            cz.PsqlStore, cz._notify = orig_store, orig_notify
        self.assertEqual(len(seen), 1)

    def test_notify_helper_cannot_raise(self):
        orig = cz.importlib.util.spec_from_file_location
        cz.importlib.util.spec_from_file_location = lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
        try:
            cz._notify("info", "t")
        finally:
            cz.importlib.util.spec_from_file_location = orig


if __name__ == "__main__":
    unittest.main(verbosity=1)
