#!/usr/bin/env python3
"""Importer core tests. Stdlib only, no database, synthetic data generated at run time.

Run:  python3 -I -B tests/m1/test_importer.py
Proves the parsing/dedupe/quarantine/report logic and the SQL the Postgres store would send.
Does NOT prove the SQL executes on Postgres 16: that needs a live database (tests/m1/roles_schema.sh).
"""
import io
import os
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fixtures  # noqa: E402
from importer import core  # noqa: E402
from importer import __main__ as cli  # noqa: E402
from importer.core import Adapter, ImporterError, MemoryStore, run_import  # noqa: E402
from importer.store_psql import PsqlStore, build_script, q  # noqa: E402

# A made-up source with a status column, so pending/declined/unknown handling is exercised in the core
# regardless of which real adapters exist.
CARD = Adapter.from_config({
    "name": "testcard",
    "columns": {"date": "When", "description": "Merchant", "amount": "Amt", "source_category": "Kind"},
    "required": ["date", "description", "amount"],
    "date_formats": ["%m/%d/%y", "%m/%d/%Y"],
    "amount_sign": -1,
    "status_column": "State",
    "status_map": {"posted": "posted", "pending": "pending", "declined": "declined"},
})
CHECKING = Adapter.from_config({
    "name": "testchecking",
    "columns": {"date": "Date", "description": "Description", "amount": "Amount", "source_category": "Category",
                "split": "Split", "tags": "Tags"},
    "required": ["date", "description", "amount"],
    "date_formats": ["%m/%d/%y"],
})
KEY = "Synth Bank/Checking"


def card_csv(rows):
    out = ["When,Merchant,Amt,Kind,State"]
    out += [",".join(r) for r in rows]
    return ("\n".join(out) + "\n").encode()


def imp(adapter, data, store=None, dry=False):
    store = store if store is not None else MemoryStore()
    return run_import(adapter, data, KEY, "cody", store, "f.csv", dry_run=dry), store


class Amounts(unittest.TestCase):
    def test_parse(self):
        cases = {"-12.34": -1234, "$1,234.50": 123450, "(5.00)": -500, "+3.1": 310, "7": 700, "0.05": 5,
                 "12.345": None, "1e3": None, "": None, "abc": None, "--1": None, ".5": None, "1,2,3": None, "12,34": None,
                 "1,234": 123400, "-1,234,567.89": -123456789}
        for s, want in cases.items():
            self.assertEqual(core.parse_amount_cents(s), want, repr(s))

    def test_dates(self):
        f = ("%m/%d/%y",)
        self.assertEqual(str(core.parse_date("1/5/24", f)), "2024-01-05")
        self.assertEqual(str(core.parse_date("12/31/29", f)), "2029-12-31")
        self.assertIsNone(core.parse_date("13/45/24", f))
        self.assertIsNone(core.parse_date("", f))
        self.assertIsNone(core.parse_date("1/5/2024", f), "4-digit year is not this format: do not guess")


class Dedupe(unittest.TestCase):
    def test_occurrence_and_max_zero_n_minus_m(self):
        three = [["1/5/30", "ACME GROCERY", "10.00", "x", "Posted"]] * 3
        two = three[:2]
        r1, st = imp(CARD, card_csv(two))
        self.assertEqual((r1.rows_read, r1.rows_inserted, r1.rows_skipped), (2, 2, 0))
        r2, _ = imp(CARD, card_csv(three), st)               # n=3 in file, m=2 in DB -> insert 1
        self.assertEqual((r2.rows_inserted, r2.skipped_reasons["already_imported"]), (1, 2))
        r3, _ = imp(CARD, card_csv(two), st)                 # n=2, m=3 -> insert 0, never negative
        self.assertEqual((r3.rows_inserted, r3.rows_skipped), (0, 2))
        self.assertTrue(all(r.invariant_ok() for r in (r1, r2, r3)))

    def test_same_day_identical_rows_are_all_kept(self):
        r, st = imp(CARD, card_csv([["1/5/30", "X SHOP", "5.00", "", "Posted"]] * 4))
        self.assertEqual(r.rows_inserted, 4)
        self.assertEqual(sorted(k[2] for k in st.rows), [1, 2, 3, 4])

    def test_reimport_is_noop(self):
        data = card_csv([["1/5/30", "A", "1.00", "", "Posted"], ["1/6/30", "B", "2.00", "", "Posted"]])
        _, st = imp(CARD, data)
        r, _ = imp(CARD, data, st)
        self.assertEqual((r.rows_inserted, r.rows_skipped, r.rows_quarantined), (0, 2, 0))

    def test_key_ignores_case_and_spacing_but_not_amount_or_date(self):
        a = core.dedupe_key(KEY, "2030-01-05", "ACME  Grocery", -100)
        self.assertEqual(a, core.dedupe_key(KEY, "2030-01-05", "acme grocery", -100))
        self.assertNotEqual(a, core.dedupe_key(KEY, "2030-01-05", "acme grocery", -101))
        self.assertNotEqual(a, core.dedupe_key(KEY, "2030-01-06", "acme grocery", -100))
        self.assertNotEqual(a, core.dedupe_key("Other/Acct", "2030-01-05", "acme grocery", -100))


class Status(unittest.TestCase):
    def test_pending_and_declined_skipped_never_stored(self):
        data = card_csv([["1/5/30", "A", "1.00", "", "Posted"], ["1/5/30", "B", "2.00", "", "Pending"],
                         ["1/5/30", "C", "3.00", "", "Declined"], ["1/6/30", "D", "4.00", "", "pending"]])
        r, st = imp(CARD, data)
        self.assertEqual((r.rows_read, r.rows_inserted, r.rows_skipped), (4, 1, 3))
        self.assertEqual((r.skipped_reasons["pending"], r.skipped_reasons["declined"]), (2, 1))
        self.assertEqual(len(st.rows), 1)
        self.assertTrue(all(row.status == "posted" for row in st.rows.values()))

    def test_unknown_status_is_quarantined_not_guessed(self):
        r, st = imp(CARD, card_csv([["1/5/30", "A", "1.00", "", "Reversed"]]))
        self.assertEqual((r.rows_inserted, r.rows_quarantined), (0, 1))
        self.assertEqual(r.quarantine_reasons["unknown_status"], 1)
        (row,) = st.rows.values()
        self.assertTrue(row.needs_review)

    def test_pending_then_posted_gives_exactly_one_row_and_reimport_is_noop(self):
        pend = card_csv([["1/5/30", "A SHOP", "9.99", "", "Pending"]])
        post = card_csv([["1/7/30", "A SHOP", "9.99", "", "Posted"]])   # posted date can differ
        _, st = imp(CARD, pend)
        self.assertEqual(len(st.rows), 0)
        imp(CARD, post, st)
        imp(CARD, post, st)
        self.assertEqual(len(st.rows), 1)


class Sign(unittest.TestCase):
    def test_amount_sign_flip(self):
        _, st = imp(CARD, card_csv([["1/5/30", "A", "10.00", "", "Posted"], ["1/6/30", "PAYMENT", "-10.00", "", "Posted"]]))
        self.assertEqual(sorted(r.amount_cents for r in st.rows.values()), [-1000, 1000])
        by_desc = {r.raw_description: r.amount_cents for r in st.rows.values()}
        self.assertEqual(by_desc["A"], -1000, "charge reported positive becomes money out")


class Quarantine(unittest.TestCase):
    def test_bad_rows_stored_for_review_with_reason(self):
        body = b"Date,Description,Category,Amount,Split,Tags\n" \
               b"13/45/30,BAD DATE,Other,-5.00,,\n" \
               b"1/2/30,BAD AMT,Other,12.345,,\n" \
               b"1/3/30,,Other,-5.00,,\n" \
               b"1/4/30,SHORT,Other\n" \
               b"1/5/30,GOOD ROW,Other,-1.00,,\n"
        r, st = imp(CHECKING, body)
        self.assertEqual((r.rows_read, r.rows_inserted, r.rows_quarantined, r.rows_skipped), (5, 1, 4, 0))
        self.assertEqual(dict(r.quarantine_reasons),
                         {"unparseable_date": 1, "unparseable_amount": 1, "empty_description": 1, "ragged_row": 1})
        self.assertTrue(r.invariant_ok())
        for row in st.rows.values():   # mirrors the 001 CHECK: NULL date only when needs_review
            self.assertTrue(row.posted_date is not None or row.needs_review)
        self.assertEqual(sum(1 for x in st.rows.values() if x.needs_review), 4)
        r2, _ = imp(CHECKING, body, st)
        self.assertEqual((r2.rows_inserted, r2.rows_quarantined, r2.skipped_reasons["already_imported"]), (0, 0, 5))

    def test_identical_bad_rows_get_distinct_occurrence_idx(self):
        body = b"Date,Description,Category,Amount,Split,Tags\n" + b"13/45/30,SAME BAD,Other,-5.00,,\n" * 3
        r, st = imp(CHECKING, body)
        self.assertEqual(r.rows_quarantined, 3)
        self.assertEqual(sorted(k[2] for k in st.rows), [1, 2, 3])


class Privacy(unittest.TestCase):
    def test_long_digit_runs_masked_and_account_columns_dropped(self):
        acct, card = "9" * 14, "4" + "1" * 15
        body = ("Date,Description,Category,Amount,Split,Tags,AcctRef\n"
                f"1/5/30,PAYMENT {card} THANKS,Other,-1.00,,,{acct}\n"
                f"1/6/30,PLAIN,Other,-2.00,,,{acct}\n").encode()
        r, st = imp(CHECKING, body)
        self.assertEqual(r.dropped_columns, 1)
        self.assertEqual(r.masked_values, 1)
        blob = repr([vars(x) for x in st.rows.values()]) + "\n".join(r.lines())
        self.assertNotIn(card, blob)
        self.assertNotIn(acct, blob)
        self.assertIn("[num]", blob)

    def test_report_never_contains_row_content(self):
        canary = "CANARYMERCHANTQ7"
        body = card_csv([["1/5/30", canary, "1234.56", "CANARYCAT", "Posted"], ["1/6/30", canary, "1.00", "", "Pending"]])
        r, _ = imp(CARD, body)
        text = "\n".join(r.lines())
        for needle in (canary, "CANARYCAT", "1234", "2030", "1/5/30"):
            self.assertNotIn(needle, text)

    def test_tags_and_split_kept(self):
        body = b"Date,Description,Category,Amount,Split,Tags\n1/5/30,X,Other,-1.00,Split,\"a; b\"\n"
        _, st = imp(CHECKING, body)
        (row,) = st.rows.values()
        self.assertEqual(sorted(row.tags), ["a", "b", "split:Split"])
        self.assertEqual(row.source_category, "Other")
        self.assertEqual(row.kind, "unknown", "category hints never decide kind")


class Refusals(unittest.TestCase):
    def test_header_mismatch(self):
        with self.assertRaises(ImporterError) as c:
            imp(CHECKING, b"Posted,Memo,Value\nCANARYROW,1,2\n")
        self.assertIn("missing columns", str(c.exception))
        self.assertNotIn("CANARYROW", str(c.exception))

    def test_not_utf8_empty_duplicate_header(self):
        for data in (b"\xff\xfe\x00bad", b"", b"Date,Date,Description,Amount\n1,2,3,4\n"):
            with self.assertRaises(ImporterError):
                imp(CHECKING, data)

    def test_bom_is_accepted(self):
        _, st = imp(CHECKING, b"\xef\xbb\xbfDate,Description,Category,Amount,Split,Tags\n1/5/30,X,Other,-1.00,,\n")
        self.assertEqual(len(st.rows), 1)

    def test_bad_adapter_configs(self):
        base = {"name": "x", "columns": {"date": "D", "description": "E", "amount": "A"}, "date_formats": ["%m/%d/%y"]}
        Adapter.from_config(base)
        for patch in ({"amount_sign": 2}, {"status_column": "S"}, {"required": ["date", "nope"]},
                      {"status_column": "S", "status_map": {"x": "weird"}}, {"date_formats": None}):
            with self.assertRaises(ImporterError):
                Adapter.from_config({**base, **patch})
        with self.assertRaises(ImporterError):
            Adapter.from_config({"name": "x"})

    def test_owner_validated(self):
        with self.assertRaises(ImporterError):
            run_import(CHECKING, b"Date,Description,Amount\n", KEY, "mallory", MemoryStore())


class SqlAndStore(unittest.TestCase):
    def rows(self):
        _, st = imp(CHECKING, b"Date,Description,Category,Amount,Split,Tags\n"
                              b"1/5/30,O'REILLY \\ AUTO :imp_id,Other,-1.00,,\n"
                              b"13/45/30,BAD,Other,-5.00,,\n")
        return list(st.rows.values())

    def test_script_shape_and_escaping(self):
        s = build_script(7, "testchecking", "a" * 64, "f.csv", 3, {"pending": 1}, self.rows(), dry_run=False)
        self.assertIn("ON CONFLICT (account_id, dedupe_key, occurrence_idx) DO NOTHING", s)
        self.assertTrue(s.rstrip().endswith("COMMIT;"))
        self.assertIn("BEGIN;", s)
        self.assertIn("'O''REILLY \\ AUTO :imp_id'", s)       # quote doubled, backslash literal
        self.assertNotIn("DELETE", s.upper().replace("DELETE_", ""))
        self.assertIn("rows_skipped = 1 + (2 - (SELECT count(*) FROM ins))", s)
        d = build_script(7, "testchecking", "a" * 64, "f.csv", 3, {}, self.rows(), dry_run=True)
        self.assertTrue(d.rstrip().endswith("ROLLBACK;"))
        self.assertNotIn("COMMIT;", d)

    def test_no_meta_command_can_start_a_line_from_data(self):
        _, st = imp(CHECKING, b"Date,Description,Category,Amount,Split,Tags\n"
                              b"1/5/30,\"line one\n\\! id\",Other,-1.00,,\n")
        s = build_script(1, "t", "a" * 64, "f", 1, {}, list(st.rows.values()), False)
        for line in s.splitlines():
            if line.startswith("\\"):
                self.assertIn(line.split()[0], ("\\set", "\\gset"), line)
        self.assertEqual(sum(1 for ln in s.splitlines() if ln.startswith("\\!")), 0)

    def test_empty_rows_script(self):
        s = build_script(7, "t", "a" * 64, "f.csv", 2, {"pending": 2}, [], False)
        self.assertNotIn("INSERT INTO transactions", s)
        self.assertIn("rows_skipped = 2", s)

    def test_psql_store_roundtrip_with_fake_runner(self):
        calls = []

        def runner(sql):
            calls.append(sql)
            if sql.startswith("SELECT id, owner"):
                return 0, "5|joint\n"
            return 0, "c|2|1|0\n"

        st = PsqlStore("Synth Bank", "Checking", runner=runner)
        r = run_import(CHECKING, b"Date,Description,Category,Amount,Split,Tags\n1/5/30,A,Other,-1.00,,\n"
                                  b"1/6/30,B,Other,-2.00,,\n", "Synth Bank/Checking", "joint", st, "stmt12345678.csv")
        self.assertEqual(st.owner if st.owner else None, "joint")
        self.assertEqual((r.rows_inserted, r.rows_skipped, r.rows_quarantined), (2, 1, 0))
        self.assertIn("stmt#.csv", calls[-1], "4+ digit runs in the stored file name are masked")

    def test_psql_failure_prints_nothing_from_server(self):
        def runner(sql):
            return 1, "ERROR: Failing row contains (CANARYVALUE)"
        st = PsqlStore("Synth Bank", "Checking", runner=runner)
        with self.assertRaises(ImporterError) as c:
            st.lookup_account()
        self.assertNotIn("CANARY", str(c.exception))

    def test_missing_account_refused(self):
        st = PsqlStore("Nope", "Nope", runner=lambda sql: (0, ""))
        with self.assertRaises(ImporterError):
            st.lookup_account()

    def test_quote_helper(self):
        self.assertEqual(q(None), "NULL")
        self.assertEqual(q("a'b\x00c"), "'a''bc'")


class ReviewFixes(unittest.TestCase):
    HDR = b"Date,Description,Category,Amount,Split,Tags\n"

    def test_dedupe_keys_come_from_account_id_not_name(self):
        data = self.HDR + b"1/5/30,A,Other,-1.00,,\n1/6/30,B,Other,-2.00,,\n13/45/30,BAD,Other,-5.00,,\n"
        sent = []
        for inst, name in (("Synth Bank", "Checking"), ("Synth Bank", "Renamed Checking")):
            def runner(sql, sent=sent):
                if sql.startswith("SELECT id, owner"):
                    return 0, "5|cody\n"
                sent.append(sql)
                return 0, "c|2|0|1\nq|unparseable_date|1|0\n"
            run_import(CHECKING, data, f"{inst}/{name}", "cody", PsqlStore(inst, name, runner=runner))
        keys = [sorted(re.findall(r"'([0-9a-f]{64}|q-[0-9a-f]{64})'", s)) for s in sent]
        self.assertTrue(keys[0])
        self.assertEqual(keys[0], keys[1], "renaming the account must not change any dedupe key")
        other = []

        def runner2(sql):
            if sql.startswith("SELECT id, owner"):
                return 0, "6|cody\n"
            other.append(sql)
            return 0, "c|2|0|1\nq|unparseable_date|1|0\n"
        run_import(CHECKING, data, "Synth Bank/Checking", "cody", PsqlStore("Synth Bank", "Checking", runner=runner2))
        self.assertNotEqual(keys[0], sorted(re.findall(r"'([0-9a-f]{64}|q-[0-9a-f]{64})'", other[0])))

    def test_clean_text_strips_format_and_control_characters(self):
        s = "ACME‮EVIL​ ⁦X⁩﻿\x00\x07\tSHOP\x7f"
        self.assertEqual(core.clean_text(s), "ACMEEVIL X SHOP")
        _, st = imp(CHECKING, self.HDR + "1/5/30,PAY‮LATER,Cat​X,-1.00,,t‮1\n".encode())
        (row,) = st.rows.values()
        self.assertEqual((row.raw_description, row.source_category, row.tags), ("PAYLATER", "CatX", ["t1"]))

    def test_dedupe_ignores_invisible_characters(self):
        _, st = imp(CHECKING, self.HDR + b"1/5/30,SHOP,Other,-1.00,,\n")
        r, _ = imp(CHECKING, self.HDR + "1/5/30,SH​OP,Other,-1.00,,\n".encode(), st)
        self.assertEqual((r.rows_inserted, r.skipped_reasons["already_imported"]), (0, 1))

    def test_reimport_reports_only_newly_quarantined_reasons(self):
        a = self.HDR + b"13/45/30,BAD DATE,Other,-5.00,,\n1/2/30,BAD AMT,Other,12.345,,\n1/5/30,OK,Other,-1.00,,\n"
        r1, st = imp(CHECKING, a)
        self.assertEqual(dict(r1.quarantine_reasons), {"unparseable_date": 1, "unparseable_amount": 1})
        r2, _ = imp(CHECKING, a, st)
        self.assertEqual((r2.rows_quarantined, dict(r2.quarantine_reasons)), (0, {}))
        self.assertEqual(r2.skipped_reasons["already_imported"], 3)
        self.assertFalse(any(ln.strip().startswith("quarantined:") for ln in r2.lines()))
        b = a + b"1/3/30,,Other,-5.00,,\n"                       # one genuinely new bad row
        r3, _ = imp(CHECKING, b, st)
        self.assertEqual(dict(r3.quarantine_reasons), {"empty_description": 1})
        self.assertEqual((r3.rows_read, r3.rows_skipped, r3.rows_quarantined), (4, 3, 1))
        self.assertTrue(r3.invariant_ok())

    def test_psql_reimport_reports_reasons_from_new_rows_only(self):
        def runner(sql):
            if sql.startswith("SELECT id, owner"):
                return 0, "5|cody\n"
            return 0, "c|0|2|0\n"
        r = run_import(CHECKING, self.HDR + b"13/45/30,BAD,Other,-5.00,,\n1/5/30,OK,Other,-1.00,,\n", KEY, "cody",
                       PsqlStore("Synth Bank", "Checking", runner=runner))
        self.assertEqual((r.rows_inserted, r.rows_quarantined, dict(r.quarantine_reasons)), (0, 0, {}))
        self.assertEqual(r.skipped_reasons["already_imported"], 2)
        self.assertTrue(r.invariant_ok())

    def test_script_uses_data_modifying_cte_and_tags_output(self):
        s = build_script(7, "t", "a" * 64, "f.csv", 2, {}, [], False)
        self.assertIn("SELECT 'c',", s)
        _, st = imp(CHECKING, self.HDR + b"1/5/30,A,Other,-1.00,,\n")
        s2 = build_script(7, "t", "a" * 64, "f.csv", 1, {}, list(st.rows.values()), False)
        self.assertIn("upd AS (UPDATE imports", s2)
        self.assertIn("SELECT 'q',", s2)


class CliAndFixtures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cfg = os.path.join(self.tmp.name, "adapter.json")
        with open(self.cfg, "w", encoding="utf-8") as fh:
            fh.write('{"name":"testchecking","columns":{"date":"Date","description":"Description",'
                     '"amount":"Amount","source_category":"Category","split":"Split","tags":"Tags"},'
                     '"date_formats":["%m/%d/%y"]}')

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_fixture_generator_is_deterministic(self):
        a = fixtures.gen_checking(42)
        self.assertEqual(a, fixtures.gen_checking(42))
        self.assertNotEqual(a, fixtures.gen_checking(43))

    def test_overlapping_files_exact_counts_and_idempotency(self):
        info = fixtures.make_overlapping_files(7, self.tmp.name)
        store = MemoryStore()
        with open(info["a"], "rb") as fh:
            a = fh.read()
        with open(info["b"], "rb") as fh:
            b = fh.read()
        ra = run_import(CHECKING, a, KEY, "cody", store, "a.csv")
        self.assertEqual(ra.rows_inserted, info["truth_a"])
        self.assertEqual(ra.rows_quarantined, info["bad_rows"])
        rb = run_import(CHECKING, b, KEY, "cody", store, "b.csv")
        self.assertEqual(rb.rows_inserted, info["truth_b"] - info["overlap"], "overlap is not double-counted")
        good = sum(1 for r in store.rows.values() if not r.needs_review)
        self.assertEqual(good, info["truth_total"])
        for data in (a, b):
            again = run_import(CHECKING, data, KEY, "cody", store, "x.csv")
            self.assertEqual((again.rows_inserted, again.rows_quarantined), (0, 0))
            self.assertTrue(again.invariant_ok())
        self.assertTrue(ra.invariant_ok() and rb.invariant_ok())
        self.assertGreaterEqual(ra.masked_values, 1, "the 16-digit lookalike was masked")
        self.assertFalse(any("0" * 13 in r.raw_description for r in store.rows.values()))

    def test_cli_dry_parse_and_refusals(self):
        info = fixtures.make_overlapping_files(3, self.tmp.name)
        rc, out, err = self.run_cli("--adapter", self.cfg, "--account", "Synth Bank/Checking", "--file", info["a"],
                                    "--db", "none", "--owner", "cody")
        self.assertEqual(rc, 0, err)
        self.assertIn("rows_read=", out)
        self.assertIn("quarantined:ragged_row=1", out)
        for needle in ("ACME", "NORTHWIND", "2030", "a.csv"):
            self.assertNotIn(needle, out + err)
        rc, _, err = self.run_cli("--adapter", self.cfg, "--account", "NoSlash", "--file", info["a"], "--db", "none",
                                  "--owner", "cody")
        self.assertEqual(rc, 2)
        bad = os.path.join(self.tmp.name, "bad.csv")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("X,Y\nCANARYROW,1\n")
        rc, out, err = self.run_cli("--adapter", self.cfg, "--account", "S/C", "--file", bad, "--db", "none",
                                    "--owner", "cody")
        self.assertEqual(rc, 2)
        self.assertNotIn("CANARYROW", out + err)
        rc, _, _ = self.run_cli("--adapter", self.cfg, "--account", "S/C", "--file", bad, "--db", "none")
        self.assertEqual(rc, 2, "--db none without --owner refused")


if __name__ == "__main__":
    unittest.main(verbosity=1)
