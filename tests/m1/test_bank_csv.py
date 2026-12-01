#!/usr/bin/env python3
"""Example Bank adapter tests: the committed config against synthetic bank-export-shaped files.

Run:  python3 -I -B tests/m1/test_bank_csv.py
The config holds header NAMES only. Everything else here is generated at run time from a seed.
Real files in /root/codyhq-imports/ are never read by any test.
"""
import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fixtures  # noqa: E402
from importer.core import Adapter, ImporterError, MemoryStore, run_import  # noqa: E402

CFG = os.path.join(ROOT, "config", "adapters", "bank_csv.json")
HDR = ("Date", "Description", "Category", "Amount", "Split", "Tags")
KEY = "Example Bank/Checking"
ADAPTER = Adapter.load(CFG)


def run(data, store=None, owner="cody"):
    store = store if store is not None else MemoryStore()
    return run_import(ADAPTER, data, KEY, owner, store, "h.csv"), store


class BankCsvConfig(unittest.TestCase):
    def test_config_shape(self):
        with open(CFG, encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(raw["columns"], {"date": "Date", "description": "Description", "source_category": "Category",
                                          "amount": "Amount", "split": "Split", "tags": "Tags"})
        self.assertEqual(ADAPTER.amount_sign, 1, "Example Bank amounts are already signed: negative = out")
        self.assertEqual(ADAPTER.status_column, "", "no status column in this export")
        self.assertEqual(ADAPTER.date_formats, ("%m/%d/%y",))

    def test_config_contains_no_values_or_numbers(self):
        with open(CFG, encoding="utf-8") as fh:
            text = fh.read()
        import re
        self.assertIsNone(re.search(r"\d{4,}", text), "no long digit runs in the config")


class BankCsvImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_two_overlapping_files_exact_counts(self):
        info = fixtures.make_overlapping_files(11, self.tmp.name, header=HDR)
        store = MemoryStore()
        with open(info["a"], "rb") as fa, open(info["b"], "rb") as fb:
            a, b = fa.read(), fb.read()
        ra, _ = run(a, store)
        rb, _ = run(b, store)
        self.assertEqual(ra.rows_inserted, info["truth_a"])
        self.assertEqual(rb.rows_inserted, info["truth_b"] - info["overlap"])
        self.assertEqual(ra.rows_quarantined, info["bad_rows"])
        self.assertEqual(sum(1 for r in store.rows.values() if not r.needs_review), info["truth_total"])
        self.assertEqual(dict(ra.quarantine_reasons), {"unparseable_date": 1, "unparseable_amount": 1,
                                                       "empty_description": 1, "ragged_row": 1})
        for data in (a, b):
            again, _ = run(data, store)
            self.assertEqual((again.rows_inserted, again.rows_quarantined), (0, 0))
        self.assertEqual(ra.skipped_reasons.get("pending", 0), 0, "this adapter has nothing to mark pending")

    def test_sign_is_taken_as_is(self):
        _, st = run(b"Date,Description,Category,Amount,Split,Tags\n"
                    b"1/5/30,OUT,Other,-12.50,,\n1/6/30,IN,Other,100.00,,\n")
        by = {r.raw_description: r.amount_cents for r in st.rows.values()}
        self.assertEqual(by, {"OUT": -1250, "IN": 10000})

    def test_dates_not_zero_padded_and_four_digit_year_quarantined(self):
        r, st = run(b"Date,Description,Category,Amount,Split,Tags\n"
                    b"1/5/30,A,Other,-1.00,,\n12/31/30,B,Other,-1.00,,\n1/5/2030,C,Other,-1.00,,\n")
        self.assertEqual((r.rows_inserted, r.rows_quarantined), (2, 1))
        self.assertEqual(r.quarantine_reasons["unparseable_date"], 1)
        self.assertEqual(sorted(str(x.posted_date) for x in st.rows.values() if x.posted_date),
                         ["2030-01-05", "2030-12-31"])

    def test_category_is_a_hint_only_and_split_tags_kept(self):
        _, st = run(b"Date,Description,Category,Amount,Split,Tags\n1/5/30,X,Groceries,-1.00,Split,\"t1,t2\"\n")
        (row,) = st.rows.values()
        self.assertEqual(row.source_category, "Groceries")
        self.assertEqual((row.kind, row.category_id if hasattr(row, "category_id") else None), ("unknown", None))
        self.assertEqual(sorted(row.tags), ["split:Split", "t1", "t2"])

    def test_columns_matched_by_name_not_position(self):
        r, st = run(b"Amount,Tags,Date,Split,Description,Category\n-3.00,,1/5/30,,SHUFFLED HDR,Other\n")
        self.assertEqual(r.rows_inserted, 1)
        (row,) = st.rows.values()
        self.assertEqual((row.amount_cents, row.raw_description), (-300, "SHUFFLED HDR"))

    def test_owner_comes_from_the_account_not_the_file(self):
        _, st = run(b"Date,Description,Category,Amount,Split,Tags\n1/5/30,X,Other,-1.00,,\n", owner="partner")
        self.assertEqual({r.owner for r in st.rows.values()}, {"partner"})

    def test_unknown_extra_account_number_column_is_dropped(self):
        n = "7" * 10
        r, st = run(("Date,Description,Category,Amount,Split,Tags,Account\n"
                     f"1/5/30,X,Other,-1.00,,,{n}\n").encode())
        self.assertEqual(r.dropped_columns, 1)
        self.assertNotIn(n, repr([vars(x) for x in st.rows.values()]))

    def test_wrong_header_refused_without_echoing_rows(self):
        with self.assertRaises(ImporterError) as c:
            run(b"Posting Date,Memo,Value\nCANARYROW,1,2\n")
        self.assertNotIn("CANARYROW", str(c.exception))
        self.assertIn("date", str(c.exception))


if __name__ == "__main__":
    unittest.main(verbosity=1)
