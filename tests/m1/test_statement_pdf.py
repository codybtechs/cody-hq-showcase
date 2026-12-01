#!/usr/bin/env python3
"""Example Bank statement importer tests. Synthetic `pdftotext -layout`-shaped text built at run time.

Run:  python3 -I -B tests/m1/test_statement_pdf.py
No real statement is read; every name, number and amount below is invented.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from importer import __main__ as cli  # noqa: E402
from importer import statement_pdf as sp  # noqa: E402
from importer.core import ImporterError, MemoryStore  # noqa: E402

CFG = os.path.join(ROOT, "config", "adapters", "bank_pdf.json")
with open(CFG, encoding="utf-8") as _fh:
    TITLES = json.load(_fh)["accounts"]
CHK, SAV = "Everyday Checking Account", "Basic Savings Account"
TOKEN_C, TOKEN_S = "-------1234", "-------5678"


def amt(c):
    return f"{c // 100:,}.{c % 100:02d}"


def block(title, token, credits, debits, beg=10000, fees=0, period="01/11/30 to 02/10/30", fee_rows_in_debits=False,
          override=None, wrapped=(), extra_in_section=(), before_sections=()):
    """credits/debits: [(MM/DD, description, cents)]. Totals are computed so the gate passes unless overridden."""
    d_rows = list(debits)
    c_sum = sum(c for _, _, c in credits)
    d_sum = sum(c for _, _, c in d_rows)
    if fee_rows_in_debits:
        d_rows.append(("01/31", "MONTHLY SERVICE FEE", fees))
        d_listed = d_sum
    else:
        d_listed = d_sum
    end = beg + c_sum - d_listed - fees
    s = {"beg": beg, "cred": c_sum, "deb": d_listed, "fees": fees, "end": end}
    s.update(override or {})
    marker = f"Account: {token}"
    pad = " " * 22
    out = [f"{title:<52}{marker}",
           f"Statement Activity From:        Beginning Balance            ${amt(s['beg'])}",
           f"{period:<32}Credits (+)                  {amt(s['cred'])}",
           f"{'':<32}Debits (-)                     {amt(s['deb'])}",
           f"{'':<32}Total Fees (-)                   {amt(s['fees'])}",
           f"{'':<32}Ending Balance               ${amt(s['end'])}"]
    out += list(before_sections)
    out.append(f"{'Deposit / Credit Activity (+)':<52}{marker}")
    out += [f"{d}   {desc:<60}{amt(c):>12}" for d, desc, c in credits]
    out += list(extra_in_section)
    out.append(f"{'Other Withdrawal / Debit Activity (-)':<52}{marker}")
    for d, desc, c in d_rows:
        if (d, desc) in wrapped:
            out.append(f"{d}   {desc}")
            out.append(f"{'XXXXXXXXXXXX1234':>26}{amt(c):>40}")
        else:
            out.append(f"{d}   {desc:<60}{amt(c):>12}")
    short = title.replace(" Account", "").replace("Basic Savings", "Basic Savings")
    out.append(f"{short + ' Balance Activity':<52}{marker}")
    out.append("Date   Balance   Date   Balance   Date   Balance")
    out.append("01/12  1,100.00  01/15  1,050.01  01/16  1,040.02")
    return "\n".join(out) + "\n"


CHECKING = block(
    CHK, TOKEN_C,
    credits=[("01/12", "EXAMPLE PAYROLL 123456 1234567890123ZD", 100000)],
    debits=[("01/15", "PURCHASE SAMPLE MART 1234 SAMPLE MART 1234 TOWN ST XXXXXXXXXXXX1234", 4999),
            ("01/16", "PURCHASE LONG NAME STORE LONG NAME STORE CITY ST", 999)],
    fees=500, wrapped={("01/16", "PURCHASE LONG NAME STORE LONG NAME STORE CITY ST")})


def run(text, stores=None, dry=False):
    stores = stores if stores is not None else {}
    lines, ok = sp.import_statement(text, TITLES, lambda n: stores.setdefault(n, MemoryStore()),
                                    "stmt.pdf", dry_run=dry)
    return lines, ok, stores


def rows(store):
    return {r.raw_description: (str(r.posted_date), r.amount_cents) for r in store.rows.values()}


class Config(unittest.TestCase):
    def test_config_titles_only(self):
        self.assertEqual(set(TITLES.values()), {"Example Bank/Checking", "Example Bank/Savings"})
        with open(CFG, encoding="utf-8") as fh:
            import re
            self.assertIsNone(re.search(r"\d{4,}", fh.read()))


class Parsing(unittest.TestCase):
    def test_signs_wrapped_amount_collapse_and_tail(self):
        lines, ok, stores = run(CHECKING)
        self.assertTrue(ok)
        got = rows(stores["Example Bank/Checking"])
        self.assertEqual(got["EXAMPLE PAYROLL 123456 [num]ZD"], ("2030-01-12", 100000))        # credit: +
        self.assertEqual(got["PURCHASE SAMPLE MART 1234 TOWN ST"], ("2030-01-15", -4999))       # debit: -, tail+dup gone
        self.assertEqual(got["PURCHASE LONG NAME STORE CITY ST"], ("2030-01-16", -999))         # wrapped amount
        self.assertEqual(len(got), 3)
        self.assertIn("  gate: credits=ok debits=ok balance=ok fees_in_debits: no", lines)
        self.assertTrue(all(r.status == "posted" and not r.needs_review
                            for r in stores["Example Bank/Checking"].rows.values()))

    def test_year_rollover_dec_to_jan(self):
        t = block(CHK, TOKEN_C, [("01/05", "PAYROLL", 5000)], [("12/20", "SHOP A", 1000), ("12/31", "SHOP B", 100)],
                  period="12/11/29 to 01/10/30")
        _, ok, stores = run(t)
        got = rows(stores["Example Bank/Checking"])
        self.assertEqual((got["PAYROLL"][0], got["SHOP A"][0], got["SHOP B"][0]),
                         ("2030-01-05", "2029-12-20", "2029-12-31"))

    def test_balance_activity_table_is_skipped(self):
        _, ok, stores = run(CHECKING)
        self.assertEqual(len(stores["Example Bank/Checking"].rows), 3, "the three balance-table dates are not rows")

    def test_same_day_identical_rows_kept(self):
        t = block(CHK, TOKEN_C, [], [("01/15", "COFFEE", 450)] * 3)
        _, _, stores = run(t)
        self.assertEqual(sorted(k[2] for k in stores["Example Bank/Checking"].rows), [1, 2, 3])

    def test_account_number_never_in_rows_or_report(self):
        lines, _, stores = run(CHECKING)
        blob = "\n".join(lines) + repr([vars(r) for s in stores.values() for r in s.rows.values()])
        for needle in ("-------", "5678", "XXXX", "Asterisk", "SAMPLE MART"):
            self.assertNotIn(needle, "|".join(lines))
        self.assertNotIn("-------", blob)
        self.assertNotIn("XXXXXXXXXXXX", blob)


class Refusals(unittest.TestCase):
    def refused(self, text, expect):
        calls = []

        def store_for(name):
            calls.append(name)
            return MemoryStore()
        with self.assertRaises(ImporterError) as c:
            sp.import_statement(text, TITLES, store_for)
        self.assertEqual(calls, [], "refused before any store is touched: no database writes")
        self.assertIn(expect, str(c.exception))
        for secret in ("EXAMPLE PAYROLL", "SAMPLE MART", "1,000.00", "-------", "Asterisk"):
            self.assertNotIn(secret, str(c.exception))

    def test_stray_date_line_outside_section(self):
        t = block(CHK, TOKEN_C, [("01/12", "PAYROLL", 5000)], [], before_sections=["01/20   STRAY LINE   9.99"])
        self.refused(t, "date_line_outside_section=1")

    def test_unparseable_row_inside_section(self):
        t = block(CHK, TOKEN_C, [("01/12", "PAYROLL", 5000)], [], extra_in_section=["01/13   NO AMOUNT HERE"])
        self.refused(t, "unparseable_row=1")

    def test_date_outside_period_is_unparsed(self):
        t = block(CHK, TOKEN_C, [("03/12", "PAYROLL", 5000)], [])
        self.refused(t, "unparseable_row=1")

    def test_credit_total_mismatch(self):
        self.refused(block(CHK, TOKEN_C, [("01/12", "P", 5000)], [], override={"cred": 5001}), "credits_sum")

    def test_debit_total_mismatch(self):
        self.refused(block(CHK, TOKEN_C, [], [("01/12", "P", 5000)], override={"deb": 4000}), "debits_sum")

    def test_balance_equation_mismatch(self):
        self.refused(block(CHK, TOKEN_C, [("01/12", "P", 5000)], [], override={"end": 1}), "balance_equation")

    def test_one_bad_block_refuses_the_whole_file(self):
        good = block(CHK, TOKEN_C, [("01/12", "P", 5000)], [])
        bad = block(SAV, TOKEN_S, [("01/12", "Q", 7000)], [], override={"cred": 1})
        self.refused(good + bad, "block2_gate_failed")

    def test_unmapped_title_and_empty_input(self):
        self.refused(block("Mystery Account", TOKEN_C, [("01/12", "P", 5000)], []), "unmapped_account_titles=1")
        self.refused("nothing here\n", "no_account_blocks")

    def test_missing_summary(self):
        t = block(CHK, TOKEN_C, [("01/12", "P", 5000)], []).replace("Ending Balance", "Closing Balance")
        self.refused(t, "summary_missing")


class Fees(unittest.TestCase):
    def test_fees_outside_debit_section(self):
        t = block(CHK, TOKEN_C, [("01/12", "P", 50000)], [("01/15", "SHOP", 1000)], fees=500)
        lines, ok, _ = run(t)
        self.assertTrue(ok)
        self.assertIn("  gate: credits=ok debits=ok balance=ok fees_in_debits: no", lines)

    def test_fees_listed_inside_debit_section(self):
        t = block(CHK, TOKEN_C, [("01/12", "P", 50000)], [("01/15", "SHOP", 1000)], fees=500,
                  fee_rows_in_debits=True, override={"deb": 1000, "end": 10000 + 50000 - 1000 - 500})
        lines, ok, stores = run(t)
        self.assertTrue(ok)
        self.assertIn("  gate: credits=ok debits=ok balance=ok fees_in_debits: yes", lines)
        self.assertEqual(rows(stores["Example Bank/Checking"])["MONTHLY SERVICE FEE"][1], -500)

    def test_neither_way_refuses(self):
        t = block(CHK, TOKEN_C, [("01/12", "P", 50000)], [("01/15", "SHOP", 1000)], fees=500,
                  fee_rows_in_debits=True, override={"deb": 1000 - 7, "end": 10000 + 50000 - (1000 - 7) - 500})
        with self.assertRaises(ImporterError):
            run(t)


class Store(unittest.TestCase):
    def test_duplicate_import_is_a_noop(self):
        _, _, stores = run(CHECKING)
        lines, ok, _ = run(CHECKING, stores)
        self.assertTrue(ok)
        self.assertIn("rows_read=3 inserted=0 skipped=3 quarantined=0", "\n".join(lines))
        self.assertIn("  skipped:already_imported=3", lines)
        self.assertEqual(len(stores["Example Bank/Checking"].rows), 3)

    def test_two_blocks_route_to_two_accounts(self):
        sav = block(SAV, TOKEN_S, [("01/20", "INTEREST SAMPLE", 12)], [("01/21", "TRANSFER OUT", 5000)],
                    beg=100000)
        lines, ok, stores = run(CHECKING + sav)
        self.assertTrue(ok)
        self.assertEqual(set(stores), {"Example Bank/Checking", "Example Bank/Savings"})
        self.assertEqual(len(stores["Example Bank/Checking"].rows), 3)
        self.assertEqual(rows(stores["Example Bank/Savings"]),
                         {"INTEREST SAMPLE": ("2030-01-20", 12), "TRANSFER OUT": ("2030-01-21", -5000)})
        self.assertIn("[Example Bank/Savings]", lines)

    def test_dry_run_commits_nothing(self):
        lines, ok, stores = run(CHECKING, dry=True)
        self.assertTrue(ok)
        self.assertEqual(len(stores["Example Bank/Checking"].rows), 0)
        self.assertIn("dry run", "\n".join(lines))

    def test_psql_store_gets_account_id_keys(self):
        from importer.store_psql import PsqlStore
        sent = []

        def runner(sql):
            if sql.startswith("SELECT id, owner"):
                return 0, "9|joint\n"
            sent.append(sql)
            return 0, "c|3|0|0\n"
        lines, ok = sp.import_statement(CHECKING, TITLES, lambda n: PsqlStore(*n.split("/"), runner=runner))
        self.assertTrue(ok)
        self.assertEqual(len(sent), 1)
        self.assertIn("ON CONFLICT (account_id, dedupe_key, occurrence_idx) DO NOTHING", sent[0])
        self.assertIn("'joint'", sent[0], "owner comes from the account row")


class Only(unittest.TestCase):
    SAV_BLOCK = block(SAV, TOKEN_S, [("01/20", "INTEREST SAMPLE", 12)], [("01/21", "TRANSFER OUT", 5000)],
                      beg=100000)

    def go(self, text, only, stores=None):
        stores = stores if stores is not None else {}
        lines, ok = sp.import_statement(text, TITLES, lambda n: stores.setdefault(n, MemoryStore()),
                                        "stmt.pdf", only=only)
        return lines, ok, stores

    def test_only_one_block_is_written_other_reported_as_filtered(self):
        lines, ok, stores = self.go(CHECKING + self.SAV_BLOCK, "Example Bank/Savings")
        self.assertTrue(ok)
        self.assertEqual(set(stores), {"Example Bank/Savings"}, "the other account's store is never touched")
        self.assertEqual(len(stores["Example Bank/Savings"].rows), 2)
        text = "\n".join(lines)
        self.assertIn("[Example Bank/Checking]\n  skipped_by_filter: rows=3", text)
        self.assertIn("rows_read=2 inserted=2", text)
        self.assertNotIn("PAYROLL", text)

    def test_gate_failure_in_the_other_block_still_refuses_everything(self):
        bad_checking = block(CHK, TOKEN_C, [("01/12", "P", 5000)], [], override={"cred": 1})
        calls = []

        def store_for(name):
            calls.append(name)
            return MemoryStore()
        with self.assertRaises(ImporterError) as c:
            sp.import_statement(bad_checking + self.SAV_BLOCK, TITLES, store_for, only="Example Bank/Savings")
        self.assertEqual(calls, [])
        self.assertIn("block1_gate_failed=credits_sum", str(c.exception))

    def test_unknown_name_refuses(self):
        for name in ("Example Bank/Nope", "example bank/savings", ""):
            with self.assertRaises(ImporterError) as c:
                self.go(CHECKING + self.SAV_BLOCK, name)
            self.assertIn("--only matches no account block", str(c.exception))
        with self.assertRaises(ImporterError):
            self.go(CHECKING, "Example Bank/Savings")          # mapped in config, absent from this statement

    def test_rerun_is_a_noop(self):
        _, _, stores = self.go(CHECKING + self.SAV_BLOCK, "Example Bank/Savings")
        lines, ok, _ = self.go(CHECKING + self.SAV_BLOCK, "Example Bank/Savings", stores)
        self.assertTrue(ok)
        self.assertIn("rows_read=2 inserted=0 skipped=2 quarantined=0", "\n".join(lines))
        self.assertEqual(len(stores["Example Bank/Savings"].rows), 2)

    def test_cli_only(self):
        orig = sp.extract_text
        sp.extract_text = lambda path: CHECKING + self.SAV_BLOCK
        self.addCleanup(setattr, sp, "extract_text", orig)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["--adapter", CFG, "--file", "x.pdf", "--db", "none", "--owner", "joint",
                           "--only", "Example Bank/Savings"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("skipped_by_filter", out.getvalue())
        err2 = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err2):
            rc = cli.main(["--adapter", CFG, "--file", "x.pdf", "--db", "none", "--owner", "joint",
                           "--only", "Example Bank/Nope"])
        self.assertEqual(rc, 2)


class Cli(unittest.TestCase):
    def go(self, text, extra=()):
        orig = sp.extract_text
        sp.extract_text = lambda path: text
        self.addCleanup(setattr, sp, "extract_text", orig)
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["--adapter", CFG, "--file", "x.pdf", "--db", "none", "--owner", "joint", *extra])
        return rc, out.getvalue(), err.getvalue()

    def test_ok_prints_counts_only(self):
        rc, out, err = self.go(CHECKING)
        self.assertEqual(rc, 0, err)
        self.assertIn("rows_read=3 inserted=3", out)
        for needle in ("PAYROLL", "SAMPLE", "4999", "49.99", "2030", "-------"):
            self.assertNotIn(needle, out + err)

    def test_refusal_is_exit_2_with_counts(self):
        rc, out, err = self.go(CHECKING.replace("1,000.00", "1,000.01", 1))
        self.assertEqual((rc, out), (2, ""))
        self.assertIn("REFUSED: statement refused, nothing written", err)


# PDF smoke test: skipped on purpose. No PDF generator (reportlab/fpdf) is installed, and a real statement
# is never used. The pdftotext boundary is the single `extract_text` function, patched in the CLI tests.


if __name__ == "__main__":
    unittest.main(verbosity=1)
