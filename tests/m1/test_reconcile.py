#!/usr/bin/env python3
"""Reconcile drills on synthetic data. Run:  python3 -I -B tests/m1/test_reconcile.py

A statement is imported into an in-memory ledger, then the read-only checks are run against it, then the
ledger is damaged in specific ways and each check must notice. The SQL the Postgres backend would send is
checked for read-only shape; it is NOT executed here (needs the VPS).
"""
import copy
import datetime
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import test_statement_pdf as T  # noqa: E402  (synthetic statement text builders)
from importer import reconcile as rc  # noqa: E402
from importer import statement_pdf as sp  # noqa: E402
from importer.core import Adapter, ImporterError, MemoryStore, run_import  # noqa: E402

BANK = Adapter.load(os.path.join(ROOT, "config", "adapters", "bank_csv.json"))
CHK_NAME = "Example Bank/Checking"
HDR = b"Date,Description,Category,Amount,Split,Tags\n"


def loaded(text=T.CHECKING):
    stores = {}
    sp.import_statement(text, T.TITLES, lambda n: stores.setdefault(n, MemoryStore()))
    return stores


def statement(stores, text=T.CHECKING):
    return rc.reconcile_statement(text, T.TITLES, rc.MemoryLedger(stores))


class StatementReconcile(unittest.TestCase):
    def test_clean_is_all_ok(self):
        lines, code = statement(loaded())
        self.assertEqual(code, 0)
        self.assertIn(f"[{CHK_NAME}] ledger_rows=3 statement_rows=3 credits=ok debits=ok fees_in_debits: no", lines)
        self.assertFalse(any("delta" in ln for ln in lines))

    def test_dropped_ledger_row_is_a_mismatch_with_delta(self):
        stores = loaded()
        st = stores[CHK_NAME]
        victim = next(k for k, r in st.rows.items() if r.amount_cents == -4999)
        del st.rows[victim]
        lines, code = statement(stores)
        self.assertEqual(code, 1)
        self.assertIn("debits=MISMATCH", lines[1])
        self.assertIn("credits=ok", lines[1])
        self.assertIn("  debits_delta_cents=-4999", lines)

    def test_dropped_credit_row(self):
        stores = loaded()
        st = stores[CHK_NAME]
        del st.rows[next(k for k, r in st.rows.items() if r.amount_cents > 0)]
        lines, code = statement(stores)
        self.assertEqual(code, 1)
        self.assertIn("credits=MISMATCH", lines[1])
        self.assertIn("  credits_delta_cents=-100000", lines)

    def test_one_cent_change_is_a_mismatch(self):
        for pick, flag, delta in ((lambda r: r.amount_cents == -999, "debits", "+1"),
                                  (lambda r: r.amount_cents == 100000, "credits", "-1")):
            stores = loaded()
            row = next(r for r in stores[CHK_NAME].rows.values() if pick(r))
            row.amount_cents -= 1
            lines, code = statement(stores)
            self.assertEqual(code, 1)
            self.assertIn(f"{flag}=MISMATCH", lines[1])
            self.assertIn(f"  {flag}_delta_cents={delta}", lines)

    def test_row_outside_period_or_needs_review_is_not_counted(self):
        stores = loaded()
        st = stores[CHK_NAME]
        base = next(iter(st.rows.values()))
        for i, (d, nr) in enumerate(((datetime.date(2030, 3, 1), False), (datetime.date(2030, 1, 20), True))):
            r = copy.copy(base)
            r.posted_date, r.needs_review, r.amount_cents, r.dedupe_key = d, nr, -777, f"x{i}"
            st.rows[(CHK_NAME, f"x{i}", 1)] = r
        self.assertEqual(statement(stores)[1], 0)

    def test_fees_in_debits_yes_adds_fees(self):
        t = T.block(T.CHK, T.TOKEN_C, [("01/12", "P", 50000)], [("01/15", "SHOP", 1000)], fees=500,
                    fee_rows_in_debits=True, override={"deb": 1000, "end": 10000 + 50000 - 1000 - 500})
        lines, code = statement(loaded(t), t)
        self.assertEqual(code, 0, lines)
        self.assertIn("fees_in_debits: yes", lines[1])

    def test_gate_failure_is_refused(self):
        bad = T.CHECKING.replace("1,000.00", "1,000.01", 1)
        with self.assertRaises(ImporterError):
            statement(loaded(), bad)

    def test_unknown_account_refused(self):
        with self.assertRaises(ImporterError):
            statement({}, T.CHECKING)

    def test_two_accounts_each_reported(self):
        sav = T.block(T.SAV, T.TOKEN_S, [("01/20", "INTEREST", 12)], [("01/21", "XFER", 5000)], beg=100000)
        text = T.CHECKING + sav
        lines, code = statement(loaded(text), text)
        self.assertEqual(code, 0)
        self.assertEqual(sum(1 for ln in lines if ln.startswith("[Example Bank/")), 2)


class Health(unittest.TestCase):
    def test_clean(self):
        lines, code = rc.health_report(rc.MemoryLedger(loaded()))
        self.assertEqual(code, 0)
        self.assertIn(f"[{CHK_NAME}] rows=3 min_date=2030-01-12 max_date=2030-01-16", lines)
        self.assertIn("  kind_unknown=3 null_posted_date=0 occurrence_idx_gaps=0", lines)
        self.assertIn("health: ok", lines)

    def test_gap_is_a_problem(self):
        stores = loaded(T.block(T.CHK, T.TOKEN_C, [], [("01/15", "COFFEE", 450)] * 3))
        st = stores[CHK_NAME]
        del st.rows[next(k for k in st.rows if k[2] == 2)]          # idx 1 and 3 remain: a gap
        lines, code = rc.health_report(rc.MemoryLedger(stores))
        self.assertEqual(code, 1)
        self.assertIn("occurrence_idx_gaps=1", "\n".join(lines))
        self.assertIn("health: PROBLEM", lines)

    def test_needs_review_and_null_dates_counted_by_reason(self):
        stores = {}
        run_import(BANK, HDR + b"13/45/30,BAD,Other,-5.00,,\n1/2/30,,Other,-5.00,,\n1/5/30,OK,Other,-1.00,,\n",
                   CHK_NAME, "cody", stores.setdefault(CHK_NAME, MemoryStore()))
        lines, code = rc.health_report(rc.MemoryLedger(stores))
        text = "\n".join(lines)
        self.assertEqual(code, 0)
        self.assertIn("needs_review: empty_description=1, unparseable_date=1", text)
        self.assertIn("null_posted_date=1", text)

    def test_no_row_content_in_output(self):
        lines, _ = rc.health_report(rc.MemoryLedger(loaded()))
        for needle in ("PAYROLL", "SAMPLE", "49.99", "4999"):
            self.assertNotIn(needle, "\n".join(lines))


class FileCompare(unittest.TestCase):
    CSV = HDR + b"1/12/30,EXAMPLE PAYROLL,Other,1000.00,,\n1/15/30,SAMPLE MART,Other,-49.99,,\n"

    def compare(self, stores, data=None):
        return rc.reconcile_file(BANK, data or self.CSV, CHK_NAME, None, rc.MemoryLedger(stores))

    def test_csv_matches_its_own_import(self):
        stores = {}
        run_import(BANK, self.CSV, CHK_NAME, "cody", stores.setdefault(CHK_NAME, MemoryStore()))
        lines, code = self.compare(stores)
        self.assertEqual(code, 0)
        self.assertIn("file_rows_not_in_ledger=0 ledger_rows_in_range_not_in_file=0", lines[0])

    def test_file_row_missing_from_ledger(self):
        stores = {}
        run_import(BANK, HDR + b"1/12/30,EXAMPLE PAYROLL,Other,1000.00,,\n", CHK_NAME, "cody",
                   stores.setdefault(CHK_NAME, MemoryStore()))
        lines, code = self.compare(stores)
        self.assertEqual(code, 1)
        self.assertIn("file_rows_not_in_ledger=1 ledger_rows_in_range_not_in_file=0", lines[0])

    def test_same_activity_from_a_second_source_is_caught(self):
        stores = loaded()                                          # source 1: the statement
        st = stores[CHK_NAME]
        run_import(BANK, HDR + b"1/15/30,SAMPLE MART PURCHASE DEBIT CARD,Other,-49.99,,\n", CHK_NAME, "cody", st)
        # source 2 (CSV) has the same purchase under a different description: the ledger now holds it twice
        stmt_lines, stmt_code = statement(stores)
        self.assertEqual(stmt_code, 1)
        self.assertIn("debits=MISMATCH", stmt_lines[1])
        self.assertIn("  debits_delta_cents=+4999", stmt_lines)
        csv = HDR + b"1/15/30,SAMPLE MART PURCHASE DEBIT CARD,Other,-49.99,,\n"
        lines, code = self.compare(stores, csv)
        self.assertEqual(code, 1)
        self.assertIn("file_rows_not_in_ledger=0", lines[0])
        self.assertNotIn("ledger_rows_in_range_not_in_file=0", lines[0])
        self.assertIn("compare: MISMATCH", lines)

    def test_file_without_dated_rows_refused(self):
        with self.assertRaises(ImporterError):
            self.compare({CHK_NAME: MemoryStore()}, HDR + b"13/45/30,BAD,Other,-5.00,,\n")


class SqlShape(unittest.TestCase):
    def ledger(self, answers):
        sent = []

        def runner(sql):
            sent.append(sql)
            for k, v in answers.items():
                if k in sql:
                    return 0, v
            return 0, ""
        return rc.PsqlLedger(runner=runner), sent

    def test_every_query_is_read_only(self):
        led, sent = self.ledger({
            "FROM accounts WHERE institution": "5\n",
            "'p'": "p|3|100000|5998\n",
            "'rows'": "rows|3|2030-01-12|2030-01-16\nreview|empty_description|1\nunknown_kind|3\nnull_date|0\ngaps|0\n",
            "WITH f(k, i)": "f|0|0\n",
            "ORDER BY id": "5|Example Bank|Checking\n",
        })
        h = led.resolve("Example Bank/Checking")
        led.period_totals(h, datetime.date(2030, 1, 11), datetime.date(2030, 2, 10))
        led.health(h)
        led.file_compare(h, datetime.date(2030, 1, 1), datetime.date(2030, 1, 2), [("a" * 64, 1)])
        led.accounts()
        self.assertEqual(len(sent), 5)
        for sql in sent:
            self.assertIn("BEGIN READ ONLY;", sql)
            self.assertTrue(sql.rstrip().endswith("COMMIT;"))
            for verb in ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "DROP", "ALTER", "GRANT", "CREATE"):
                self.assertNotRegex(sql, rf"\b{verb}\b")

    def test_statement_through_psql_ledger(self):
        led, _ = self.ledger({"FROM accounts WHERE institution": "5\n", "'p'": "p|3|100000|5998\n"})
        lines, code = rc.reconcile_statement(T.CHECKING, T.TITLES, led)
        self.assertEqual(code, 0, lines)

    def test_psql_failure_is_suppressed(self):
        led = rc.PsqlLedger(runner=lambda sql: (1, "ERROR: row contains (CANARYVALUE)"))
        with self.assertRaises(ImporterError) as c:
            led.resolve("A/B")
        self.assertNotIn("CANARY", str(c.exception))


class AccountsParsing(unittest.TestCase):
    def test_three_accounts_names_exact_even_when_last_line_ends_in_newline(self):
        for out in ("1|Example Bank|Checking\n2|Example Bank|Savings\n3|Synth Bank|Last Account\n",
                    "1|Example Bank|Checking\n2|Example Bank|Savings\n3|Synth Bank|Last Account"):
            led = rc.PsqlLedger(runner=lambda sql, out=out: (0, out))
            self.assertEqual([h.name for h in led.accounts()],
                             ["Example Bank/Checking", "Example Bank/Savings", "Synth Bank/Last Account"])
            self.assertNotIn("\n", "".join(h.name for h in led.accounts()))
            self.assertEqual([h.ref for h in led.accounts()], [1, 2, 3])


class Cli(unittest.TestCase):
    def test_exit_codes(self):
        stores = loaded()
        orig = sp.extract_text
        self.addCleanup(setattr, sp, "extract_text", orig)
        cfg = os.path.join(ROOT, "config", "adapters", "bank_pdf.json")

        def go(text, args):
            sp.extract_text = lambda p: text
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = rc.main(args, ledger=rc.MemoryLedger(stores))
            return code, out.getvalue(), err.getvalue()
        self.assertEqual(go(T.CHECKING, ["--statement", "x.pdf", "--adapter", cfg])[0], 0)
        del stores[CHK_NAME].rows[next(iter(stores[CHK_NAME].rows))]
        code, out, _ = go(T.CHECKING, ["--statement", "x.pdf", "--adapter", cfg])
        self.assertEqual(code, 1)
        self.assertIn("MISMATCH", out)
        code, out, err = go(T.CHECKING.replace("1,000.00", "1,000.01", 1), ["--statement", "x.pdf", "--adapter", cfg])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("REFUSED", err)
        self.assertEqual(go("", ["--health"])[0], 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
