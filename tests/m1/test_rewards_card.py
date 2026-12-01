#!/usr/bin/env python3
"""Rewards Card adapter tests: committed config against synthetic card-shaped files.

Run:  python3 -I -B tests/m1/test_rewards_card.py
Everything is generated at run time from a seed with made-up names; no real file is ever read.
"""
import csv
import io
import os
import random
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from importer import __main__ as cli  # noqa: E402
from importer.core import (Adapter, ImporterError, MemoryStore, count_balance_breaks, load_owner_map,  # noqa: E402
                           run_import)

CFG = os.path.join(ROOT, "config", "adapters", "rewards_card.json")
EXAMPLE_OWNERS = os.path.join(ROOT, "config", "owners.example.yaml")
HDR = ["Date", "Time", "Cardholder", "Amount", "Points", "Balance", "Status", "Type", "Merchant", "Description"]
ADAPTER = Adapter.load(CFG)
KEY = "Synth Card/Gold"
ALEX, SAM, STRANGER = "Alex Example", "Sam Sample", "Casey Unlisted"
OWNERS = {"alex example": "cody", "sam sample": "partner"}


def money(c):
    return f"{'-' if c < 0 else ''}{abs(c) // 100}.{abs(c) % 100:02d}"


def build(items, start_balance=50000, newest_first=True, sign=1, before=False):
    """items: oldest-first list of dicts(date, holder, cents, status, desc, type). Posted rows move the
    running balance (what is owed); the Balance after each posted row is written to the file."""
    bal, rows = start_balance, []
    for it in items:
        st = it.get("status", "Posted")
        shown = bal
        if st == "Posted":
            bal += sign * it["cents"]
            shown = shown if before else bal
        rows.append([it["date"], "10:00:00", it.get("holder", ALEX), money(it["cents"]), "12345678",
                     money(shown) if st == "Posted" else "", st, it.get("type", "Purchase"), "MERCHCANARY",
                     it.get("desc", "ACME SHOP")])
    return rows[::-1] if newest_first else rows


def to_bytes(rows, header=HDR):
    buf = io.StringIO(newline="")
    w = csv.writer(buf)
    w.writerow(header)
    w.writerows(rows)
    return buf.getvalue().encode()


def run(rows, store=None, owners=OWNERS):
    store = store if store is not None else MemoryStore()
    return run_import(ADAPTER, to_bytes(rows), KEY, "joint", store, "rh.csv", owner_map=owners), store


def synthetic(seed=3, n=30):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        pay = rng.random() < 0.15
        out.append({"date": f"2030-02-{1 + i // 2:02d}", "holder": rng.choice([ALEX, SAM]),
                    "cents": -rng.randint(1000, 20000) if pay else rng.randint(150, 15000),
                    "desc": rng.choice(["ACME GROCERY", "NORTHWIND FUEL", "CONTOSO COFFEE"]) + f" {i}",
                    "type": "Payment" if pay else "Purchase"})
    return out


class Config(unittest.TestCase):
    def test_shape(self):
        self.assertEqual(ADAPTER.amount_sign, -1)
        self.assertEqual(ADAPTER.date_formats, ("%Y-%m-%d",))
        self.assertEqual(ADAPTER.status_column, "Status")
        self.assertEqual(ADAPTER.columns["description"], "Description")
        self.assertEqual(ADAPTER.columns["source_category"], "Type")
        for ignored in ("Merchant", "Points", "Time"):
            self.assertNotIn(ignored, ADAPTER.columns.values(), "never mapped, so never stored")
        with open(CFG, encoding="utf-8") as fh:
            self.assertIsNone(re.search(r"\d{4,}", fh.read()))

    def test_example_owner_map_parses_and_is_fake(self):
        m = load_owner_map(EXAMPLE_OWNERS)
        self.assertEqual(set(m.values()), {"cody", "partner", "joint"})


class Signs(unittest.TestCase):
    def test_purchases_become_negative_payments_positive(self):
        rows = build([{"date": "2030-02-01", "cents": 1250, "desc": "BUY"},
                      {"date": "2030-02-02", "cents": -5000, "desc": "PAY", "type": "Payment"}])
        r, st = run(rows)
        by = {x.raw_description: x.amount_cents for x in st.rows.values()}
        self.assertEqual(by, {"BUY": -1250, "PAY": 5000})
        self.assertEqual({x.source_category for x in st.rows.values()}, {"Purchase", "Payment"})


class Statuses(unittest.TestCase):
    def test_pending_declined_other(self):
        items = [
            {"date": "2030-02-01", "cents": 1000, "desc": "KEEP"},
            {"date": "2030-02-02", "cents": 2000, "desc": "WAIT", "status": "Pending"},
            {"date": "2030-02-02", "cents": 3000, "desc": "NOPE", "status": "Declined"},
            {"date": "2030-02-03", "cents": 0, "desc": "", "status": "Other"},          # ignored_zero_other
            {"date": "2030-02-03", "cents": 0, "desc": "", "status": "Other"},
            {"date": "2030-02-04", "cents": 700, "desc": "", "status": "Other"},        # nonzero -> quarantine
            {"date": "2030-02-04", "cents": 0, "desc": "HAS TEXT", "status": "Other"},  # described -> quarantine
            {"date": "2030-02-05", "cents": 500, "desc": "ODD", "status": "Reversed"},
            {"date": "2030-02-06", "cents": 100, "desc": "lower", "status": "posted"},
        ]
        r, st = run(build(items))
        self.assertEqual((r.rows_read, r.rows_inserted, r.rows_skipped, r.rows_quarantined), (9, 2, 4, 3))
        self.assertEqual(dict(r.skipped_reasons), {"pending": 1, "declined": 1, "ignored_zero_other": 2})
        self.assertEqual(dict(r.quarantine_reasons), {"unknown_status": 3})
        self.assertTrue(r.invariant_ok())
        self.assertEqual({x.raw_description for x in st.rows.values() if not x.needs_review}, {"KEEP", "lower"})
        self.assertTrue(all(x.status == "posted" for x in st.rows.values()), "pending is never stored")


class Owners(unittest.TestCase):
    def test_two_cardholders_and_unmapped(self):
        items = [{"date": "2030-02-01", "cents": 100, "desc": "A", "holder": ALEX},
                 {"date": "2030-02-01", "cents": 200, "desc": "B", "holder": SAM},
                 {"date": "2030-02-02", "cents": 300, "desc": "C", "holder": "  sam   SAMPLE "},
                 {"date": "2030-02-02", "cents": 400, "desc": "D", "holder": STRANGER}]
        r, st = run(build(items))
        by = {x.raw_description: x.owner for x in st.rows.values() if not x.needs_review}
        self.assertEqual(by, {"A": "cody", "B": "partner", "C": "partner"})
        self.assertEqual(dict(r.quarantine_reasons), {"unmapped_cardholder": 1})
        q = [x for x in st.rows.values() if x.needs_review]
        self.assertEqual((len(q), q[0].review_reason, q[0].owner), (1, "unmapped_cardholder", "joint"))
        blob = repr([vars(x) for x in st.rows.values()]) + "\n".join(r.lines())
        for name in (ALEX, SAM, STRANGER, "Casey", "Alex", "Sample", "sam   SAMPLE"):
            self.assertNotIn(name, blob, "a cardholder name is never stored or printed")

    def test_same_day_identical_rows(self):
        same = {"date": "2030-02-01", "cents": 999, "desc": "COFFEE"}
        items = [{**same}, {**same}, {**same, "holder": SAM}, {**same, "holder": SAM}, {**same}]
        r, st = run(build(items))
        self.assertEqual(r.rows_inserted, 5)
        self.assertEqual(sorted((x.owner, k[2]) for k, x in st.rows.items()),
                         [("cody", 1), ("cody", 2), ("cody", 3), ("partner", 1), ("partner", 2)])
        again, _ = run(build(items), st)
        self.assertEqual((again.rows_inserted, again.skipped_reasons["already_imported"]), (0, 5))
        fewer, _ = run(build(items[:2]), st)
        self.assertEqual(fewer.rows_inserted, 0)

    def test_missing_map_refused(self):
        with self.assertRaises(ImporterError):
            run_import(ADAPTER, to_bytes(build(synthetic(n=2))), KEY, "joint", MemoryStore())

    def test_owner_map_errors_name_lines_not_names(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "o.yaml")
            for text in ("Casey Unlisted: robot\n", "just a line\n", "A B: cody\na   b: partner\n", "# nothing\n"):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write(text)
                with self.assertRaises(ImporterError) as c:
                    load_owner_map(p)
                self.assertNotIn("Casey", str(c.exception))
            with self.assertRaises(ImporterError):
                load_owner_map(os.path.join(d, "missing.yaml"))


class NothingExtraStored(unittest.TestCase):
    def test_merchant_points_time_balance_not_stored_or_printed(self):
        rows = build([{"date": "2030-02-01", "cents": 4321, "desc": "ACME SHOP"}])
        r, st = run(rows)
        (row,) = st.rows.values()
        blob = repr(vars(row)) + "\n".join(r.lines())
        for needle in ("MERCHCANARY", "12345678", "10:00", "93321", "933.21", "54321", "543.21"):
            self.assertNotIn(needle, blob)
        self.assertFalse(hasattr(row, "balance"))


class BalanceChain(unittest.TestCase):
    def test_chain_ok_with_pending_and_declined_interleaved(self):
        items = synthetic()
        items.insert(5, {"date": "2030-02-03", "cents": 777, "desc": "P", "status": "Pending"})
        items.insert(9, {"date": "2030-02-05", "cents": 888, "desc": "D", "status": "Declined"})
        r, _ = run(build(items))
        self.assertEqual(r.balance_breaks, 0)
        self.assertIn("  balance_chain: ok", r.lines())

    def test_other_conventions_are_breaks_not_accepted(self):
        items = synthetic()
        self.assertEqual(run(build(items))[0].balance_breaks, 0)
        for kw in ({"newest_first": False}, {"sign": -1}, {"before": True}):
            r, _ = run(build(items, **kw))
            self.assertGreater(r.balance_breaks, 5, kw)
            self.assertIn(f"  balance_chain: {r.balance_breaks} breaks", r.lines())
            self.assertTrue(r.invariant_ok(), "rows still import; only the report flags it")

    def test_broken_chain_counts_breaks(self):
        rows = build(synthetic(n=12))
        rows[5][5] = money(1234567)                       # one balance in the middle is wrong
        r, _ = run(rows)
        self.assertEqual(r.balance_breaks, 2)
        self.assertIn("  balance_chain: 2 breaks", r.lines())
        self.assertTrue(r.invariant_ok(), "a broken chain is reported, it does not block the import")

    def test_dropped_row_and_unparseable_balance_are_breaks(self):
        rows = build(synthetic(n=12))
        del rows[4]
        self.assertGreaterEqual(run(rows)[0].balance_breaks, 1)
        rows = build(synthetic(n=12))
        rows[3][5] = "n/a"
        self.assertGreaterEqual(run(rows)[0].balance_breaks, 1)

    def test_pure_function(self):
        self.assertEqual(count_balance_breaks([]), 0)
        self.assertEqual(count_balance_breaks([(100, 300)]), 0)
        self.assertEqual(count_balance_breaks([(100, 300), (50, 200), (150, 150)]), 0)
        self.assertEqual(count_balance_breaks([(100, 300), (50, 999), (150, 150)]), 2)


class Cli(unittest.TestCase):
    def test_end_to_end_offline(self):
        with tempfile.TemporaryDirectory() as d:
            csv_p, own_p = os.path.join(d, "rh.csv"), os.path.join(d, "owners.yaml")
            with open(csv_p, "wb") as fh:
                fh.write(to_bytes(build(synthetic(n=10))))
            with open(own_p, "w", encoding="utf-8") as fh:
                fh.write(f"{ALEX}: cody\n{SAM}: partner\n")
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                rc = cli.main(["--adapter", CFG, "--account", KEY, "--file", csv_p, "--db", "none",
                               "--owner", "joint", "--owners", own_p])
            self.assertEqual(rc, 0, err.getvalue())
            self.assertIn("balance_chain: ok", out.getvalue())
            self.assertIn("inserted=10", out.getvalue())
            self.assertNotIn(ALEX, out.getvalue() + err.getvalue())
            err2 = io.StringIO()
            with redirect_stdout(io.StringIO()), redirect_stderr(err2):
                rc = cli.main(["--adapter", CFG, "--account", KEY, "--file", csv_p, "--db", "none",
                               "--owner", "joint", "--owners", os.path.join(d, "absent.yaml")])
            self.assertEqual(rc, 2)
            self.assertIn("owner map", err2.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=1)
