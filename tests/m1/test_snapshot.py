#!/usr/bin/env python3
"""Ledger snapshot tests: exporter (fake runner), JSON shape, page renderer, repo hygiene.

Run:  python3 -I -B tests/m1/test_snapshot.py
Synthetic data only. The SELECT is not executed here (needs the VPS); its read-only shape is checked.
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import export_snapshot as ex  # noqa: E402

EVIL = "<script>alert(\"x\")</script> O'REILLY \"AUTO\""
TODAY = "2030-02-10"
VIEW = ex.load_view()


def row(acct, owner, month, cat, pos=0, neg=0, **extra):
    return dict({"account_id": acct, "owner": owner, "month": month, "category": cat, "pos_cents": pos,
                 "neg_cents": neg}, **extra)


def raw(n_recent=3, desc="ACME GROCERY 12345678"):
    return {
        "today": TODAY, "needs_review": 2,
        "accounts": [
            {"id": 1, "institution": "Synth Bank", "name": "Checking", "owner": "cody", "rows": 40,
             "min_date": "2029-03-02", "max_date": "2030-02-09", "last_import": "2030-02-10T05:00:00.123+00:00"},
            {"id": 2, "institution": "Synth Bank", "name": "Savings", "owner": "joint", "rows": 0,
             "min_date": None, "max_date": None, "last_import": None},
        ],
        "cat_monthly": [
            row(1, "cody", "2030-01", "Other", pos=100000),                   # income (not excluded)
            row(1, "cody", "2030-01", "Groceries", neg=30000),
            row(1, "partner", "2030-01", "Restaurants", neg=7000),
            row(1, "partner", "2030-01", "Coffee Shop", neg=500),
            row(1, "cody", "2030-01", "Payment", pos=50000, neg=20000),      # transfer-like: excluded
            row(1, "cody", "2030-01", "Zorp", neg=2500),                      # unknown label -> Uncategorized
            row(1, "cody", "2030-01", "(none)", neg=500),
            row(1, "joint", "2029-12", "Gas", neg=700),
            row(1, "cody", "2029-12", "Transfer", pos=9, neg=1),
            row(1, "cody", "2029-02", "Groceries", neg=111),                  # outside the 12 months
        ],
        "merchants": [
            {"description": "ACME GROCERY 12345678", "category": "Groceries", "n": 3, "total_cents": 9000},
            {"description": "ACME GROCERY 87654321", "category": "Groceries", "n": 2, "total_cents": 3000},
            {"description": "CARD PAYMENT", "category": "Payment", "n": 1, "total_cents": 99999},
        ] + [{"description": f"SHOP {i}", "category": "Other", "n": 1, "total_cents": 100 + i} for i in range(12)],
        "recent": [{"date": "2030-02-09", "account_id": 1, "description": desc, "amount_cents": -4999,
                    "owner": "cody", "source_category": "Groceries"} for _ in range(n_recent)],
    }


def runner_for(payload, rc=0):
    sent = []

    def run(sql):
        sent.append(sql)
        return rc, "noise line\n" + json.dumps(payload) + "\n"
    run.sent = sent
    return run


class ViewConfig(unittest.TestCase):
    def test_committed_config_is_what_was_agreed(self):
        self.assertEqual(VIEW.group_order[0], "Groceries")
        self.assertEqual(VIEW.group_order[-1], "Uncategorized")
        self.assertTrue(VIEW.excluded("payment") and VIEW.excluded("Retirement"))
        self.assertFalse(VIEW.excluded("Groceries"))
        self.assertEqual(VIEW.group("Coffee Shop"), "Dining")
        self.assertEqual(VIEW.group("Parking"), "Fuel & Auto")
        self.assertEqual(VIEW.group("Water"), "Home & Bills")
        self.assertEqual(VIEW.group("General Merchandise"), "Shopping")
        self.assertEqual(VIEW.group("Medical"), "Home & Bills")
        self.assertEqual(VIEW.group("Pets"), "Home & Bills")
        self.assertEqual(VIEW.group("Donations"), "Fun & Hobbies")
        self.assertEqual(VIEW.group("Rewards"), "Uncategorized", "income category: no spend group")
        self.assertEqual(VIEW.group("Loan Payment"), "Debt Service")
        self.assertEqual(VIEW.group("Loan Proceeds"), "Uncategorized", "no spend group; kind=transfer keeps it out")
        self.assertEqual(VIEW.group("(none)"), "Uncategorized")
        self.assertEqual(VIEW.group("Never Heard Of It"), "Uncategorized")

    def test_bad_config_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "v.json")
            for text in ("{", "{}", '{"exclude_from_spend": [], "groups": {}}'):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(text)
                with self.assertRaises(ex.ExportError):
                    ex.load_view(p)
        with open(os.path.join(ROOT, "config", "ledger_view.json"), encoding="utf-8") as fh:
            self.assertIsNone(re.search(r"\d{4,}", fh.read()), "no numbers or identifiers in the committed view")


class Exporter(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = os.path.join(self.tmp.name, "data", "ledger.json")

    def doc(self, payload=None):
        return ex.export(self.out, runner=runner_for(payload or raw()), view=VIEW,
                         now=datetime.datetime(2030, 2, 10, 6, 0, tzinfo=datetime.timezone.utc))

    def test_shape_schema_3_and_additive(self):
        doc = self.doc()
        with open(self.out, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), doc)
        self.assertEqual(doc["schema"], 3)
        self.assertEqual(set(doc), {"schema", "generated_at", "needs_review", "months", "last_full_month", "groups",
                                    "accounts", "monthly_all", "spend_by_group", "uncategorized_share", "owners",
                                    "top_merchants_90d", "recent", "debt_monthly", "bills"})
        self.assertEqual(doc["generated_at"], "2030-02-10T06:00:00+00:00")
        self.assertEqual((doc["months"][0], doc["months"][-1], doc["last_full_month"]), ("2029-03", "2030-02", "2030-01"))
        chk, sav = doc["accounts"]
        self.assertEqual(set(chk), {"name", "owner", "rows", "min_date", "max_date", "last_import", "monthly"})
        self.assertEqual((chk["name"], chk["owner"], chk["rows"]), ("Synth Bank/Checking", "cody", 40))
        self.assertEqual(len(chk["monthly"]), 12)
        self.assertEqual(set(chk["monthly"][0]), {"month", "income_cents", "spend_cents", "net_cents", "transfers_cents"})
        self.assertTrue(all(m == {"month": m["month"], "income_cents": 0, "spend_cents": 0, "net_cents": 0,
                                 "transfers_cents": 0} for m in sav["monthly"]))
        self.assertNotIn("2029-02", [m["month"] for m in chk["monthly"]])

    def test_payments_and_transfers_stop_inflating_in_and_out(self):
        jan = next(m for m in self.doc()["accounts"][0]["monthly"] if m["month"] == "2030-01")
        self.assertEqual(jan["income_cents"], 100000, "the excluded Payment inflow is not income")
        self.assertEqual(jan["spend_cents"], 30000 + 7000 + 500 + 2500 + 500, "the excluded Payment outflow is not spend")
        self.assertEqual(jan["net_cents"], jan["income_cents"] - jan["spend_cents"])
        self.assertEqual(jan["transfers_cents"], 70000, "nothing is hidden: transfer volume is exposed")
        dec = next(m for m in self.doc()["monthly_all"] if m["month"] == "2029-12")
        self.assertEqual((dec["income_cents"], dec["spend_cents"], dec["transfers_cents"]), (0, 700, 10))

    def test_spend_by_group_and_uncategorized_share(self):
        d = self.doc()
        g = d["spend_by_group"]["2030-01"]
        self.assertEqual(list(g), d["groups"])
        self.assertEqual((g["Groceries"], g["Dining"], g["Uncategorized"]), (30000, 7500, 3000))
        self.assertEqual(sum(g.values()), 40500)
        self.assertEqual(d["spend_by_group"]["2029-12"]["Fuel & Auto"], 700)
        self.assertEqual(d["uncategorized_share"]["2030-01"], round(3000 / 40500, 4))
        self.assertEqual(d["uncategorized_share"]["2029-11"], 0.0, "no spend -> 0, never a divide error")

    def test_category_name_wins_and_kind_decides_exclusion_once_categorized(self):
        payload = raw()
        payload["cat_monthly"] = [
            # categorized (M2a): the name comes from categories via category_id, the bank label is kept alongside
            row(1, "cody", "2030-01", "Gas", neg=4000, source_category="Gasoline", kind="spend"),
            row(1, "cody", "2030-01", "Taxes", neg=9000, source_category="Tax", kind="spend"),
            row(1, "cody", "2030-01", "Accounting Fees", neg=1500, source_category="Other", kind="spend"),
            row(1, "cody", "2030-01", "Hair", neg=2000, source_category="Hair", kind="spend"),
            # kind says "not spending" even though the bank label is not on the exclude list
            row(1, "cody", "2030-01", "Card Payment Received", pos=80000, source_category="Payment", kind="transfer"),
            row(1, "cody", "2030-01", "Credit Card Payment", neg=60000, source_category="Whatever", kind="debt_payment"),
            row(1, "cody", "2030-01", "Retirement", neg=7000, source_category="Other", kind="investment_transfer"),
            # still uncategorized: unknown kind + excluded bank label stays excluded, otherwise it is real spend
            row(1, "cody", "2030-01", "Transfer", neg=5000, source_category="Transfer", kind="unknown"),
            row(1, "cody", "2030-01", "Purchase", neg=300, source_category="Purchase", kind="unknown"),
            # categorized as spend wins over a label that used to be excluded
            row(1, "cody", "2030-01", "Membership", neg=1200, source_category="Transfer", kind="spend"),
            # the explicit fallback category lands in the Uncategorized group
            row(1, "cody", "2030-01", "Uncategorized", neg=400, source_category="Other", kind="unknown"),
        ]
        payload["merchants"] = [
            {"description": "NORTHWIND FUEL", "category": "Gas", "source_category": "Gasoline", "kind": "spend",
             "n": 2, "total_cents": 4000},
            {"description": "CARD CO", "category": "Credit Card Payment", "source_category": "Whatever",
             "kind": "debt_payment", "n": 1, "total_cents": 60000},
            {"description": "MOVE", "category": "Transfer", "source_category": "Transfer", "kind": "unknown",
             "n": 1, "total_cents": 5000},
        ]
        doc = self.doc(payload)
        jan = next(m for m in doc["monthly_all"] if m["month"] == "2030-01")
        self.assertEqual(jan["spend_cents"], 4000 + 9000 + 1500 + 2000 + 300 + 1200 + 400)
        self.assertEqual(jan["income_cents"], 0)
        self.assertEqual(jan["transfers_cents"], 80000 + 60000 + 7000 + 5000)
        g = doc["spend_by_group"]["2030-01"]
        self.assertEqual((g["Fuel & Auto"], g["Taxes & Fees"], g["Shopping"], g["Fun & Hobbies"]),
                         (4000, 9000 + 1500, 2000, 1200))
        self.assertEqual(g["Uncategorized"], 300 + 400)
        self.assertEqual([m["description"] for m in doc["top_merchants_90d"]], ["NORTHWIND FUEL"])
        self.assertEqual(set(doc), {"schema", "generated_at", "needs_review", "months", "last_full_month", "groups",
                                    "accounts", "monthly_all", "spend_by_group", "uncategorized_share", "owners",
                                    "top_merchants_90d", "recent", "debt_monthly", "bills"})
        # the same fixture feeds the debt totals: the card payment (kind debt_payment) is counted once, as an
        # outflow; the inflow side and non-debt kinds are not
        debt = {m["month"]: m for m in doc["debt_monthly"]}
        self.assertEqual((debt["2030-01"]["debt_payment_cents"], debt["2030-01"]["loan_payment_cents"],
                          debt["2030-01"]["total_cents"]), (60000, 0, 60000))

    def test_debt_monthly(self):
        payload = raw()
        payload["cat_monthly"] = [
            row(1, "cody", "2030-01", "Credit Card Payment", pos=0, neg=40000, kind="debt_payment"),
            row(2, "joint", "2030-01", "Credit Card Payment", neg=5000, kind="debt_payment"),   # other account sums
            row(1, "cody", "2030-01", "Card Payment Received", pos=45000, kind="transfer"),     # inflow side: not debt
            row(1, "cody", "2030-01", "Loan Payment", neg=25000, kind="spend"),
            row(1, "cody", "2030-01", "Loan Payment", neg=1000, kind="debt_payment"),           # once, as a loan payment
            row(1, "cody", "2029-12", "Loan Payment", neg=25000, kind="spend"),
            row(1, "cody", "2029-12", "Groceries", neg=900, kind="spend"),
            row(1, "cody", "2029-01", "Credit Card Payment", neg=777, kind="debt_payment"),     # outside the window
        ]
        d = self.doc(payload)["debt_monthly"]
        self.assertEqual([m["month"] for m in d], self.doc(payload)["months"], "one entry per month, in order")
        by = {m["month"]: m for m in d}
        self.assertEqual(by["2030-01"], {"month": "2030-01", "debt_payment_cents": 45000,
                                         "loan_payment_cents": 26000, "total_cents": 71000})
        self.assertEqual(by["2029-12"], {"month": "2029-12", "debt_payment_cents": 0,
                                         "loan_payment_cents": 25000, "total_cents": 25000})
        self.assertEqual(by["2029-11"], {"month": "2029-11", "debt_payment_cents": 0,
                                         "loan_payment_cents": 0, "total_cents": 0})
        self.assertEqual(sum(m["total_cents"] for m in d), 71000 + 25000, "the out-of-window row is dropped")

    def test_sql_joins_category_names_and_selects_kind(self):
        self.assertIn("LEFT JOIN categories c ON c.id = t.category_id", ex.SQL)
        self.assertIn("t.kind AS kind", ex.SQL)
        self.assertEqual(ex.SQL.count("LEFT JOIN categories"), 3, "all three selects use the category name")

    def test_owner_monthly(self):
        o = self.doc()["owners"]
        self.assertEqual(set(o), {"cody", "partner", "joint"})
        jan = {k: next(m for m in o[k] if m["month"] == "2030-01") for k in o}
        self.assertEqual((jan["cody"]["income_cents"], jan["cody"]["spend_cents"]), (100000, 30000 + 2500 + 500))
        self.assertEqual((jan["partner"]["income_cents"], jan["partner"]["spend_cents"]), (0, 7500))
        self.assertEqual(jan["joint"]["spend_cents"], 0)
        self.assertEqual(next(m for m in o["joint"] if m["month"] == "2029-12")["spend_cents"], 700)

    def test_top_merchants_scrubbed_merged_excluded_and_capped(self):
        top = self.doc()["top_merchants_90d"]
        self.assertEqual(len(top), 10)
        self.assertEqual(top[0], {"description": "ACME GROCERY #", "count": 5, "total_cents": 12000})
        self.assertNotIn("CARD PAYMENT", [m["description"] for m in top], "excluded categories are not merchants")
        self.assertEqual([m["total_cents"] for m in top[1:]], sorted((m["total_cents"] for m in top[1:]), reverse=True))
        self.assertNotIn("12345678", json.dumps(top))

    def test_recent_fields_and_scrubbing(self):
        doc = self.doc()
        r = doc["recent"][0]
        self.assertEqual(set(r), {"date", "account", "description", "amount_cents", "owner", "source_category", "category"})
        self.assertEqual(r["category"], "Groceries", "no categories.name in the payload: falls back to the bank label")
        self.assertEqual((r["account"], r["description"], r["amount_cents"]), ("Synth Bank/Checking", "ACME GROCERY #", -4999))
        blob = json.dumps(doc)
        self.assertNotIn("12345678", blob)
        self.assertNotIn('"id"', blob, "internal ids are not exported")

    def test_recent_shows_category_name_not_bank_label(self):
        p = raw()
        p["recent"][0].update({"source_category": "Purchase", "category": "Dining"})
        p["recent"][1].update({"source_category": "Purchase", "category": None})
        p["recent"][2].update({"source_category": None, "category": None})
        rec = self.doc(p)["recent"]
        self.assertEqual([(r["category"], r["source_category"]) for r in rec],
                         [("Dining", "Purchase"), ("Purchase", "Purchase"), (None, None)])
        self.assertIn("LEFT JOIN categories c ON c.id = t.category_id", ex.SQL.split("'recent'")[1])

    def test_merchant_aliases_merge_before_aggregating(self):
        view = ex.View([], {"Groceries": ["Groceries"]}, {"ALDI INC": "ALDI", "wm supercenter": "WAL-MART"})
        p = raw()
        p["merchants"] = [
            {"description": "ALDI", "category": "Groceries", "n": 2, "total_cents": 4000},
            {"description": "ALDI INC", "category": "Groceries", "n": 3, "total_cents": 7000},
            {"description": "aldi inc", "category": "Groceries", "n": 1, "total_cents": 500},
            {"description": "WM SUPERCENTER 12345", "category": "Groceries", "n": 1, "total_cents": 900},
            {"description": "WM SUPERCENTER", "category": "Groceries", "n": 1, "total_cents": 800},
            {"description": "ALDINE FEED", "category": "Groceries", "n": 1, "total_cents": 100},
        ]
        top = {m["description"]: m for m in ex.build_snapshot(p, view)["top_merchants_90d"]}
        self.assertEqual(top["ALDI"], {"description": "ALDI", "count": 6, "total_cents": 11500})
        self.assertEqual(top["WAL-MART"], {"description": "WAL-MART", "count": 1, "total_cents": 800})
        self.assertIn("WM SUPERCENTER #", top, "alias matches the whole name only, after scrubbing")
        self.assertIn("ALDINE FEED", top)
        self.assertEqual(self.doc(raw())["schema"], 3, "additive: no schema bump")

    def test_committed_config_has_the_aliases(self):
        view = ex.load_view()
        self.assertEqual((view.merchant("ALDI INC"), view.merchant("WM SUPERCENTER"), view.merchant("OTHER")),
                         ("ALDI", "WAL-MART", "OTHER"))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "v.json")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write('{"exclude_from_spend": [], "groups": {"A": ["A"]}, "merchant_aliases": [1]}')
            with self.assertRaises(ex.ExportError):
                ex.load_view(p)

    def test_sql_is_read_only_and_limited(self):
        self.assertTrue(ex.SQL.index("BEGIN READ ONLY;") < ex.SQL.index("SELECT json_build_object"))
        self.assertIn("LIMIT 50", ex.SQL)
        for verb in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP", "ALTER", "GRANT", "CREATE"):
            self.assertNotRegex(ex.SQL, rf"\b{verb}\b")
        for col in ("raw_description", "merchant_norm", "source_category", "amount_cents"):
            self.assertIn(col, ex.SQL)
        for grouping_word in ("Groceries", "Dining", "Uncategorized", "Payment"):
            self.assertNotIn(grouping_word, ex.SQL, "grouping lives in Python/config, not SQL")

    def test_runs_as_codyhq_ro_with_password_read_inside_container(self):
        with mock.patch.object(subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=b"")
            ex.docker_psql("SELECT 1;")
        argv = run.call_args[0][0]
        joined = " ".join(argv)
        self.assertIn("-U codyhq_ro", joined)
        self.assertIn("PW_VAR=CODYHQ_RO_PASSWORD", joined)
        self.assertIn('PGPASSWORD="$(printenv "$PW_VAR")"', joined)
        self.assertNotIn("codyhq_app", joined)
        self.assertEqual(run.call_args[1]["input"], b"SELECT 1;")

    def test_failure_leaves_previous_snapshot_and_no_temp_files(self):
        self.doc()
        with open(self.out, "rb") as fh:
            before = fh.read()
        for bad in (runner_for(raw(), rc=1), lambda sql: (0, "not json\n"), lambda sql: (0, '{"today": 1}\n'),
                    lambda sql: (0, json.dumps({**raw(), "cat_monthly": [{"nope": 1}]}) + "\n")):
            with self.assertRaises(ex.ExportError) as c:
                ex.export(self.out, runner=bad, view=VIEW)
            self.assertNotIn("CANARY", str(c.exception))
        with open(self.out, "rb") as fh:
            self.assertEqual(fh.read(), before)
        self.assertEqual(os.listdir(os.path.dirname(self.out)), ["ledger.json"])

    def test_write_is_atomic_and_world_readable(self):
        with mock.patch.object(os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                self.doc()
        self.assertEqual(os.listdir(os.path.dirname(self.out)), [], "temp file removed when the rename fails")
        self.doc()
        if os.name == "posix":
            self.assertEqual(os.stat(self.out).st_mode & 0o777, 0o644)

    def test_month_rollover(self):
        self.assertEqual(ex.month_list(datetime.date(2030, 1, 15))[0::11], ["2029-02", "2030-01"])
        self.assertEqual(ex.build_snapshot({**raw(), "today": "2030-01-15"}, VIEW)["last_full_month"], "2029-12")

    def test_database_error_text_is_not_printed(self):
        err = []
        with mock.patch.object(ex, "docker_psql", return_value=(1, "ERROR: CANARYVALUE")):
            with mock.patch("sys.stderr") as e:
                rc = ex.main(["--out", self.out])
                err.append("".join(c.args[0] for c in e.write.call_args_list))
        self.assertEqual(rc, 2)
        self.assertNotIn("CANARY", err[0])


class MailboxNotice(unittest.TestCase):
    """A failed export posts one fixed-text warn row; success posts nothing; a broken mailbox changes nothing."""

    def setUp(self):
        self.out = os.path.join(tempfile.mkdtemp(), "ledger.json")

    def run_main(self, rc_psql, notify):
        with mock.patch.object(ex, "docker_psql", return_value=(rc_psql, "ERROR: CANARYVALUE")):
            with mock.patch("sys.stderr"):
                return ex.main(["--out", self.out], notify=notify)

    def test_failure_is_a_warn_row_with_no_database_text(self):
        calls = []
        self.assertEqual(self.run_main(1, lambda *a: calls.append(a)), 2)
        self.assertEqual([c[:2] for c in calls], [("warn", "Ledger snapshot export failed")])
        self.assertNotIn("CANARY", repr(calls))

    def test_success_posts_nothing(self):
        calls = []
        with mock.patch.object(ex, "docker_psql", return_value=(0, json.dumps(raw()))):
            self.assertEqual(ex.main(["--out", self.out], notify=lambda *a: calls.append(a)), 0)
        self.assertEqual(calls, [])

    def test_no_notify_by_default_and_a_broken_one_changes_nothing(self):
        self.assertEqual(self.run_main(1, None), 2)

        def boom(*a):
            raise RuntimeError("mailbox down")
        self.assertEqual(self.run_main(1, boom), 2)

    def test_unexpected_errors_are_noted_and_still_raised(self):
        calls = []
        with mock.patch.object(ex, "docker_psql", side_effect=ValueError("x")):
            with self.assertRaises(ValueError):
                ex.main(["--out", self.out], notify=lambda *a: calls.append(a))
        self.assertEqual(len(calls), 1)

    def test_notify_helper_cannot_raise(self):
        with mock.patch.object(ex.importlib.util, "spec_from_file_location", side_effect=OSError("x")):
            ex._notify("warn", "t")


@unittest.skipUnless(shutil.which("node"), "node not installed")
class RealBrowser(unittest.TestCase):
    """Playwright against real Chromium. Skipped (with the reason) unless playwright-core and a browser exist:
    set PLAYWRIGHT_CORE and, if needed, CHROME_PATH. See tests/m1/browser_ledger.js."""

    def test_overlay_in_a_real_browser(self):
        p = subprocess.run(["node", os.path.join(HERE, "browser_ledger.js")], capture_output=True, text=True,
                           timeout=300)
        if p.stdout.startswith("SKIP:"):
            self.skipTest(p.stdout.strip())
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-300:])
        self.assertIn(" 0 fail", p.stdout)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class PageRendering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p = subprocess.run(["node", os.path.join(HERE, "ledger_render_test.js")], capture_output=True, text=True,
                           encoding="utf-8")
        if p.returncode != 0:
            raise AssertionError(p.stderr[-600:])
        cls.r = json.loads(p.stdout)

    def test_hostile_text_renders_as_text_only(self):
        r = self.r
        self.assertTrue(r["drawn"])
        self.assertGreaterEqual(r["evilAsText"], 2, "description and category appear verbatim as text")
        self.assertTrue(r["evilInAnyText"])
        self.assertEqual(r["scriptElements"], 0, "no script/img/iframe element is ever created")
        self.assertTrue(r["controlsOk"], "month, owner, account and why? controls redraw without throwing")

    def test_all_ten_sections_in_order(self):
        self.assertEqual(self.r["sectionClasses"],
                         ["lsec lstrip", "lsec lsec-kpi", "lsec lsec-cash", "lsec lsec-budget", "lsec lsec-debt",
                          "lsec lsec-donut", "lsec lsec-bars", "lsec lsec-merch", "lsec lsec-acct", "lsec lsec-recent"])
        self.assertEqual((self.r["barCols"], self.r["merchRows"], self.r["accountCards"], self.r["txRows"]),
                         (12, 3, 2, 2))

    def test_bills_from_email_section(self):
        b = self.r["rooms"]["bills"]
        self.assertTrue(b["drawn"])
        self.assertEqual(b["order"][3], "lsec lsec-bills", "bills sit right after cash flow")
        self.assertEqual(b["rows"], ["trow bill-paid", "trow bill-minimum_paid", "trow bill-check", "trow bill-payment"])
        self.assertIn("paid · paid $123.45 on 2030-02-08 · emailed 2030-02-01", b["leaves"])
        self.assertIn("minimum paid · minimum $25.00 · paid $25.00 on 2030-02-10 · emailed 2030-01-25", b["leaves"])
        self.assertIn("no amount", b["leaves"])
        self.assertIn("check this one · emailed 2030-02-02", b["leaves"])
        self.assertTrue(any(t.startswith("<script>") or "<script>" in t for t in b["leaves"]), "hostile name stays text")
        self.assertEqual(b["emptyListDrawsNothing"], 0)

    def test_donut_angles_sum_to_360(self):
        r = self.r
        self.assertEqual(r["sliceCount"], 9)
        self.assertAlmostEqual(r["sliceSum"], 360, places=4)
        self.assertEqual([round(x, 9) for x in r["angleSums"]], [360, 360, 360, 360, 360, 0, 0])
        self.assertEqual(r["angleLens"], [3, 1, 4, 2, 3, 0, 0])

    def test_debt_service_group_gets_its_own_slice_colour(self):
        r = self.r
        self.assertEqual(len(r["sliceClasses"]), 9, "9 groups, each a slice")
        self.assertEqual(sorted(r["sliceClasses"]), sorted(r["dotClasses"]), "legend dots use the donut's colours (legend is sorted by size)")
        non_u = [c for c in r["sliceClasses"] if c != "slu"]
        self.assertEqual(non_u, ["sl%d" % i for i in range(8)], "8 named groups: eight different colours")
        self.assertEqual(r["sliceClasses"][-1], "slu")
        self.assertIn("Debt Service", r["legendNames"])
        with open(os.path.join(HERE, "..", "..", "web", "index.html"), encoding="utf-8") as fh:
            html = fh.read()
        for token in ("--c7:#3f8f8a", ".sl7{--c:var(--c7)}", "--c7:#5fb3ad"):
            self.assertIn(token, html, "light and Night both define the eighth slice colour")

    def test_donut_slices_are_proportional(self):
        self.assertEqual([round(x, 9) for x in self.r["anglesProportion"]], [90, 90, 180])

    def test_owner_toggle_changes_the_numbers(self):
        d = self.r["ownerDetail"]
        self.assertIn("$1,110.00", d["all"])
        self.assertIn("$1,088.00", d["cody"])
        self.assertIn("$1,022.00", d["partner"])
        self.assertIn("$1,000.00", d["joint"])

    def test_polish_singular_rows_and_merchant_prefix(self):
        r = self.r
        self.assertTrue(r["rowsSingular"] and r["rows12"])
        self.assertFalse(r["rowsPluralBug"], "never '1 rows'")
        self.assertIn("ACME", r["merchantNames"])
        self.assertIn("SHOP B", r["merchantNames"])
        self.assertNotIn("PURCHASE POS ACME", r["merchantNames"])
        self.assertIn("PURCHASE POS ACME", r["merchantStored"], "display only: the data is untouched")

    def test_every_dollar_amount_is_blurrable(self):
        self.assertGreater(self.r["dollarLeafCount"], 10)
        self.assertEqual(self.r["dollarLeavesWithoutAmt"], 0, "Hide $ (.amt) covers KPIs, legend and the rest")
        self.assertFalse(self.r["hasTitleWithMoney"], "no dollar figure hides in a tooltip")

    def test_empty_and_partial_json_say_no_snapshot_yet_without_throwing(self):
        for res in self.r["badResults"]:
            self.assertNotIn("threw", res)
            self.assertFalse(res["drawn"])
            self.assertEqual(res["text"], ["no snapshot yet"])
        self.assertEqual(len(self.r["badResults"]), 18, "includes schema 4 and a schema 3 without debt_monthly")

    def test_recent_meta_uses_category_and_stamp_says_utc(self):
        r = self.r["rooms"]
        self.assertTrue(r["recentMeta"][0].endswith(" · cody · Dining"), r["recentMeta"])
        self.assertTrue(r["recentMeta"][1].endswith(" · joint · Payroll"), r["recentMeta"])
        self.assertIn("2030-02-10 06:00 UTC", r["snapshotStamp"])

    def test_cash_flow_room(self):
        c = self.r["rooms"]["cash"]
        for want in ("$12,660.00", "$7,662.00", "$4,998.00"):    # 12-month in, out, net of the fixture
            self.assertIn(want, c)
        self.assertEqual(self.r["rooms"]["trendLines"], ["trend tr-in", "trend tr-out", "trend tr-net"])
        self.assertEqual(self.r["rooms"]["trendPointCounts"], [12, 12, 12])
        self.assertTrue(self.r["rooms"]["trendPointsFinite"])
        self.assertIn("0 months with net below zero", c)

    def test_budget_room_flags_only_groups_more_than_20_percent_over(self):
        rooms = self.r["rooms"]
        rows = {g: (flag, new, now, avg) for g, flag, new, now, avg in rooms["budgetRows"]}
        self.assertEqual(len(rooms["budgetBase"]), 3, "trailing average over the 3 full months before this one")
        self.assertEqual(rows["Dining"], (True, False, 5000, 2117))
        self.assertEqual(rows["Fuel & Auto"], (True, False, 3741, 3117))
        self.assertEqual(rows["Debt Service"], (False, False, 6140, 5117), "exactly at the limit is not flagged")
        self.assertEqual(rows["Groceries"][0], False)
        self.assertEqual(rooms["newRow"], [False, True, 0], "no history: new, never flagged")
        self.assertEqual(rooms["budgetFlagged"], 2)
        flagged_first = [g for g, flag, *_ in rooms["budgetRows"]][:2]
        self.assertEqual(sorted(flagged_first), ["Dining", "Fuel & Auto"], "flagged groups sort first")
        b = rooms["budget"]
        self.assertIn("over +136%", b)
        self.assertIn("2 groups are more than 20% over", b)
        self.assertIn("on pace", b)
        self.assertEqual(rooms["evilBudgetAsText"], 1, "a hostile group name is drawn as text")

    def test_debt_room(self):
        d = self.r["rooms"]["debt"]
        for want in ("$3,966.00", "$330.50", "$2,466.00", "$1,500.00"):   # total, average, debt payments, loan payments
            self.assertIn(want, d)
        self.assertEqual(self.r["rooms"]["debtBars"], 12)

    def test_room_empty_and_old_schema_states(self):
        r = self.r["rooms"]
        self.assertEqual(r["empty"]["cash"], ["Cash flow, 12 months", "no income or spending recorded in the last 12 months"])
        self.assertEqual(r["empty"]["budget"][-1], "no spending recorded this month or in the 3 months before")
        self.assertEqual(r["empty"]["debt"][-1], "no debt or loan payments recorded in the last 12 months")
        self.assertTrue(r["schema2Drawn"], "a schema 2 file still draws the whole dashboard")
        self.assertEqual(r["schema2Debt"][-1], "debt totals need snapshot schema 3: re-run tools/export_snapshot.py")

    def test_two_mounts_from_one_snapshot_are_independent(self):
        iso = self.r["isolation"]
        self.assertTrue(iso["aChanged"], "owner and month toggled in mount A")
        self.assertTrue(iso["bUntouched"], "mount B keeps its own month, owner and bars")
        self.assertTrue(iso["legendDiffers"] and iso["barsDiffer"])
        self.assertTrue(iso["bDefaults"])
        self.assertTrue(iso["dataUnchanged"], "render never mutates the snapshot object")

    def test_money_format(self):
        self.assertEqual(self.r["money"], ["-$49.99", "$1,234,567.89", "$0.05", "$0.00", "$0.00"])


class Hygiene(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
            return fh.read()

    def test_renderer_never_uses_html_injection(self):
        js = re.sub(r"/\*.*?\*/", "", self.read("web", "ledger.js"), flags=re.S)   # code, not comments
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(bad, js)

    def test_page_wiring_has_no_innerhtml_in_ledger_code(self):
        page = self.read("web", "index.html")
        self.assertIn('<script src="ledger.js"></script>', page)
        self.assertIn("data/ledger.json", page)
        start = page.index("/* ---------- ledger snapshot panel")
        block = page[start:page.index("$('ledClose').onclick=closeLedger;") + 40]
        self.assertNotIn("innerHTML", block)
        self.assertIn("CodyLedger.render", block)
        self.assertIn("no snapshot yet", self.read("web", "ledger.js"))

    def test_compose_mounts_web_readonly_on_tailscale_ip_only(self):
        c = self.read("docker-compose.yml")
        self.assertIn("./web:/usr/share/nginx/html:ro", c, "web/data is covered by the read-only mount")
        web = c[c.index("codyhq-web:"):c.index("networks:\n  codyhq-net:\n    name")]
        self.assertIn('"${TAILSCALE_IP:?}:5680:8080"', web)
        web = "\n".join(ln for ln in web.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("0.0.0.0", web)
        self.assertNotIn("PASSWORD", web, "no database credential reaches the web container")
        self.assertNotIn("codyhq-postgres", web.split("healthcheck")[0].replace("networks: [codyhq-net]", ""))

    def test_page_structure_and_theme_rules(self):
        page = self.read("web", "index.html")
        ids = re.findall(r'id="([^"]+)"', page)
        self.assertEqual([i for i in set(ids) if ids.count(i) > 1], [], "duplicate element ids")
        self.assertIn('id="ledgerOverlay"', page)
        self.assertIn('id="ledgerInline"', page, "the real dashboard is mounted inline in the barn room")
        for gone in ("sampleLedger", "Sample ledger", "Hardware Barn", "HARDWARE BARN", "Streamly", "Venmo",
                     "Domain Registrar", "mock data"):
            self.assertNotIn(gone, page)
        self.assertIn("Sample (design preview)", page, "Payload log card is labelled as a design sample")
        self.assertIn("function(){enter('barn')}", page, "the barn door only enters the barn")
        self.assertNotIn("enter().then", page)
        self.assertIn("prefers-reduced-motion:no-preference", page, "donut animation only when motion is allowed")
        self.assertIn("max-width:1200px", page)
        self.assertIn("$('tgL').focus()", page, "focus returns to the Ledger button on close")
        self.assertIn("aria-modal=\"true\"", page)
        css = page[page.index("/* ledger dashboard"):page.index("/* inbox */")]
        for token in ("var(--surface)", "var(--line)", "var(--brass)", "var(--rust)"):
            self.assertIn(token, css)
        self.assertIn("@media (max-width:640px)", css)
        # the overlay sits inside #app so the existing Hide $ toggle (.blur .amt) reaches it
        self.assertLess(page.index('id="app"'), page.index('id="ledgerOverlay"'))

    def test_escape_closes_overlay_from_a_document_level_listener(self):
        page = self.read("web", "index.html")
        m = re.search(r"document\.addEventListener\('keydown',function\(e\)\{(.*)\}\);", page)
        self.assertIsNotNone(m, "document-level keydown listener missing")
        body = m.group(1)
        self.assertIn("e.key==='Escape'", body)
        self.assertIn("!$('ledgerOverlay').hidden", body, "only while the overlay is open")
        self.assertIn("closeLedger()", body)
        self.assertIn("stage.addEventListener('keydown'", page, "the scene's own Esc handling is kept")

    def test_overlay_toggles_share_state_with_the_toolbar(self):
        page = self.read("web", "index.html")
        for needle in ('id="ledHide"', 'id="ledNight"', "function setBlur(on)", "function setNight(on)",
                       "['tgB','ledHide']", "['tgN','ledNight']", ".led-overlay.led-night"):
            self.assertIn(needle, page)
        self.assertNotIn("color:var(--focus);cursor:pointer;text-decoration:underline", page, "why? uses theme tokens")

    def test_view_config_is_committed_not_ignored(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git not available")
        r = subprocess.run([git, "-C", ROOT, "check-ignore", "-q", "config/ledger_view.json"])
        self.assertEqual(r.returncode, 1, "ledger_view.json must not be gitignored")

    def test_snapshot_file_is_ignored_and_not_tracked(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git not available")
        tracked = subprocess.run([git, "-C", ROOT, "ls-files", "web/data"], capture_output=True, text=True)
        self.assertEqual(tracked.stdout.strip(), "")
        ign = subprocess.run([git, "-C", ROOT, "check-ignore", "-q", "web/data/ledger.json"])
        self.assertEqual(ign.returncode, 0)
        self.assertIn("web/data/", self.read(".gitignore"))

    def test_docs_say_run_after_every_import(self):
        doc = self.read("docs", "SNAPSHOT.md")
        self.assertIn("after every import", doc.lower())
        self.assertIn("tools/export_snapshot.py", doc)



class EmailBills(unittest.TestCase):
    """The additive 'bills' key (docs/BILLS.md): synthetic rows as the SELECT returns them."""

    def b(self, **kw):
        base = {"biller": "synth_power", "kind": "bill", "amount_cents": 5000, "minimum_cents": None,
                "due_date": "2030-02-20", "event_date": "2030-02-01", "needs_review": False,
                "paid_cents": None, "paid_date": None}
        base.update(kw)
        return base

    def test_statuses_and_names(self):
        today = ex.datetime.date(2030, 2, 10)
        rows = ex.bill_rows([self.b(), self.b(due_date="2030-02-05"), self.b(paid_cents=5000, paid_date="2030-02-08"),
                             self.b(minimum_cents=1000, paid_cents=1000), self.b(amount_cents=None, needs_review=True),
                             self.b(kind="payment", due_date=None), self.b(amount_cents=0, minimum_cents=0)], today)
        self.assertEqual([r["status"] for r in rows],
                         ["due", "overdue", "paid", "minimum_paid", "check", "payment", "nothing_due"])
        self.assertEqual(rows[0]["biller"], "Synth Power")
        self.assertEqual(set(rows[0]), {"biller", "kind", "status", "amount_cents", "minimum_cents", "due_date", "date",
                                        "paid_cents", "paid_date"})

    def test_bad_rows_refuse_the_export(self):
        with self.assertRaises(ValueError):
            ex.bill_rows([self.b(biller="Not A Slug")], ex.datetime.date(2030, 2, 10))

    def test_sql_reads_bills_read_only(self):
        self.assertIn("FROM bills b LEFT JOIN bills p ON p.id = b.paid_by", ex.SQL)
        self.assertIn("BEGIN READ ONLY;", ex.SQL)

if __name__ == "__main__":
    unittest.main(verbosity=1)
