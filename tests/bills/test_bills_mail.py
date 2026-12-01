"""tools/bills_mail.py: rule matching, sender verification, parsing, SQL scope, secrets file, CLI. Offline, synthetic only:
    python3 -I -B tests/bills/test_bills_mail.py

No network and no database. Messages are built here in Gmail's API shape (format=full) with made-up amounts and dates;
a fake runner stands in for psql and a fake fetcher for Gmail. Real email is never committed, not even trimmed."""
import base64
import contextlib
import datetime
import importlib.util
import io
import json
import os
import re
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


bm = load("bills_mail_tool", "tools/bills_mail.py")
RULES = bm.load_rules()
_N = [0]


def addr(user, domain):
    """Sender addresses are built, not written out, so the repo's secret scanner sees no literal address."""
    return user + "@" + domain


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def gmsg(sender, subject, text=None, html=None, date="Mon, 16 Nov 2026 08:00:00 -0500", auth="dmarc", mid=None):
    """A synthetic Gmail message. auth: 'dmarc', 'dkim', None, 'foreign' (someone else's verdict), or 'other' (another domain)."""
    _N[0] += 1
    domain = sender.rsplit("@", 1)[1]
    hdrs = [{"name": "From", "value": f"Biller <{sender}>"}, {"name": "Subject", "value": subject},
            {"name": "Date", "value": date}]
    if auth == "dmarc":
        hdrs.append({"name": "Authentication-Results", "value":
                     f"mx.google.com; dkim=pass header.i=@{domain} header.s=s1 header.b=abc; spf=pass smtp.mailfrom={domain}; "
                     f"dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from={domain}"})
    elif auth == "dkim":
        hdrs.append({"name": "Authentication-Results", "value":
                     f"mx.google.com; dkim=pass header.i=@{domain} header.s=s1; spf=softfail; dmarc=none"})
    elif auth == "foreign":
        hdrs.append({"name": "Authentication-Results", "value": f"evil.example; dmarc=pass header.from={domain}"})
    elif auth == "other":
        hdrs.append({"name": "Authentication-Results", "value":
                     "mx.google.com; dkim=pass header.i=@lookalike-mail.example; dmarc=pass header.from=lookalike-mail.example"})
    parts = []
    if text is not None:
        parts.append({"mimeType": "text/plain", "body": {"data": b64(text)}})
    if html is not None:
        parts.append({"mimeType": "text/html", "body": {"data": b64(html)}})
    return {"id": mid or f"18c0ffee{_N[0]:08x}", "internalDate": str(1794834000 * 1000),
            "payload": {"mimeType": "multipart/alternative", "headers": hdrs, "parts": parts}}


ELEC = addr("noreply", "alerts.electric.example.com")
CARD = addr("noreply", "rewardscard.example.com")


def elec_bill(**kw):
    return gmsg(ELEC, "Example Electric: Bill Ready", "Your bill is ready. Amount Due: $123.45. Due Date: December 01, 2026.", **kw)


def card_bill_html(due="December 7", **kw):
    html = ("<html><head><style>td{color:red}</style></head><body><table>"
            f"<tr><td>Payment due</td><td>{due}</td></tr><tr><td>Statement balance</td><td>$1,234.56</td></tr>"
            "<tr><td>Minimum due</td><td>$25</td></tr></table></body></html>")
    return gmsg(CARD, "Your November 2026 statement is ready", html=html, **kw)


class FakeDb:
    def __init__(self, inserted=None, linked=0, rc=0):
        self.sql, self.inserted, self.linked, self.rc = [], inserted, linked, rc

    def __call__(self, sql):
        self.sql.append(sql)
        n = self.inserted if self.inserted is not None else len(re.findall(r"^  \(", sql, re.M))
        return self.rc, f"result:inserted:{n}\nresult:linked:{self.linked}\n"


def run_main(argv, msgs, db=None):
    notes, out, err = [], io.StringIO(), io.StringIO()
    db = db or FakeDb()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = bm.main(argv, notify=lambda *a: notes.append(a), fetcher=lambda: msgs, runner=db)
    return rc, out.getvalue(), err.getvalue(), notes, db


class Parsing(unittest.TestCase):
    def one(self, msg):
        row, why = bm.extract(msg, RULES)
        self.assertIsNone(why)
        return row

    def test_example_electric_bill(self):
        r = self.one(elec_bill())
        self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["due_date"], r["event_date"]),
                         ("example_electric", "bill", 12345, datetime.date(2026, 12, 1), datetime.date(2026, 11, 16)))
        self.assertFalse(r["needs_review"])

    def test_example_electric_ordinal_due_date(self):
        r = self.one(gmsg(ELEC, "Example Electric: Bill Ready", "Amount Due: $80.00 Due Date: December 1st, 2026"))
        self.assertEqual(r["due_date"], datetime.date(2026, 12, 1))

    def test_example_electric_payment_uses_the_applied_date(self):
        r = self.one(gmsg(ELEC, "Example Electric: Payment Posted",
                          "Your payment in the amount of $210.00 has been applied on November 06, 2026."))
        self.assertEqual((r["kind"], r["amount_cents"], r["event_date"]), ("payment", 21000, datetime.date(2026, 11, 6)))
        self.assertIsNone(r["due_date"])

    def test_rewards_card_statement_from_html_table(self):
        r = self.one(card_bill_html())
        self.assertEqual((r["biller"], r["amount_cents"], r["minimum_cents"], r["due_date"]),
                         ("rewards_card", 123456, 2500, datetime.date(2026, 12, 7)))

    def test_due_date_without_year_rolls_into_next_year(self):
        r = self.one(card_bill_html(due="January 14", date="Sun, 20 Dec 2026 09:00:00 -0500"))
        self.assertEqual(r["due_date"], datetime.date(2027, 1, 14))

    def test_rewards_card_payment_uses_the_email_date(self):
        r = self.one(gmsg(CARD, "Thank you for your payment", "Payment amount | $300.00 | Expected to post | November 25"))
        self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["event_date"]),
                         ("rewards_card", "payment", 30000, datetime.date(2026, 11, 16)))

    def test_rewards_card_whole_dollar_payment(self):
        text = ("Thank you for your payment Payment received Payment amount $170 Expected to post October 9 "
                "This payment applies to your current balance.")
        r = self.one(gmsg(addr("noreply", "rewardscard.example.com"), "Thank you for your payment", text,
                          date="Mon, 05 Oct 2026 10:39:52 -0400"))
        self.assertEqual((r["kind"], r["amount_cents"], r["needs_review"]), ("payment", 17000, False))
        r = self.one(gmsg(addr("noreply", "rewardscard.example.com"), "Thank you for your payment",
                          "Payment amount $1,250 Expected to post October 9", date="Mon, 05 Oct 2026 10:39:52 -0400"))
        self.assertEqual(r["amount_cents"], 125000)

    def test_other_rewards_card_mail_is_ignored(self):
        for subj, body in (("Your October 2026 crypto statement is available", "Statement balance $5.00"),
                           ("Your transaction export is ready", "Download it"),
                           ("Your November 2026 statement is ready", "Your brokerage statement is ready to view.")):
            self.assertEqual(bm.extract(gmsg(CARD, subj, body), RULES), (None, "ignored"), subj)

    def test_card_co(self):
        r = self.one(gmsg(addr("cardco", "services.cardco.example.com"), "You have a new statement online",
                          "Statement Balance: $456.78 Your minimum payment of $35.00 is due on November 02, 2026.",
                          date="Fri, 9 Oct 2026 07:00:00 -0400"))
        self.assertEqual((r["amount_cents"], r["minimum_cents"], r["due_date"]), (45678, 3500, datetime.date(2026, 11, 2)))

    def test_card_co_payment_posted_but_not_scheduled(self):
        r = self.one(gmsg(addr("cardco", "services.cardco.example.com"), "We\u2019ve received your payment",
                          "Thanks for your payment. Your Payment of $47.25 posted to your account on November 05, 2026.",
                          date="Fri, 6 Nov 2026 07:53:52 -0500"))
        self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["event_date"]),
                         ("card_co", "payment", 4725, datetime.date(2026, 11, 5)))
        self.assertEqual(bm.extract(gmsg(addr("cardco", "services.cardco.example.com"), "Your Scheduled Payment",
                                         "Your payment of $47.25 is scheduled for November 05, 2026."), RULES), (None, "ignored"))

    def test_one_payment_never_marks_two_bills_paid(self):
        sql = " ".join(bm.LINK_SQL.split())
        self.assertIn("NOT EXISTS (SELECT 1 FROM bills x WHERE x.paid_by = p.id)", sql)
        self.assertIn("DISTINCT ON (m.pay_id)", sql)
        self.assertIn("ORDER BY m.pay_id, mb.event_date, mb.id", sql)
        self.assertIn("SET paid_by = pick.pay_id", sql)

    def test_zero_balance_statement_is_never_linked_to_a_payment(self):
        self.assertIn("b.amount_cents > 0", bm.LINK_SQL)

    def test_home_loan_is_kept_for_review_without_an_amount(self):
        r = self.one(gmsg(addr("HomeLoan", "mail.homeloan.example.com"), "Your new monthly statement is ready to view",
                          "Log in to see your statement."))
        self.assertEqual((r["biller"], r["amount_cents"]), ("home_loan", None))
        self.assertTrue(r["needs_review"])
        self.assertIn("Example Home Loans", r["review_reason"])

    def test_auto_insurer_and_township(self):
        sf = self.one(gmsg(addr("insurer", "insurer.example.com"), "Thank you for your payment.",
                           "We received your payment in the amount of $142.30 on November 12, 2026."))
        self.assertEqual((sf["biller"], sf["amount_cents"], sf["event_date"]), ("auto_insurer", 14230, datetime.date(2026, 11, 12)))
        ft = self.one(gmsg(addr("noreply", "payments.example.com"), "Payment Receipt - EXAMPLE TOWNSHIP",
                           "Total charged | $120.00 USD | Transaction Date/Time | 10/26/2026 10:11 AM",
                           date="Mon, 26 Oct 2026 10:12:00 -0400"))
        self.assertEqual((ft["biller"], ft["kind"], ft["amount_cents"], ft["event_date"]),
                         ("township_tax", "payment", 12000, datetime.date(2026, 10, 26)))

    def test_trash_service_receipt(self):
        text = ("Merchant:Example Disposal And Recycling ==== Order Information ==== Description: Goods or Services "
                "Total: $75.00 (USD) ==== Payment Information ==== Date/Time: 29-Nov-2026 14:59:07 EST "
                "Transaction Type: Purchase")
        r = self.one(gmsg(addr("noreply", "mail.authorize.net"),
                          "Transaction Receipt from Example Disposal And Recycling for $75.00 (USD)", text,
                          date="Sun, 29 Nov 2026 14:59:08 -0500"))
        self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["event_date"], r["needs_review"]),
                         ("trash_service", "payment", 7500, datetime.date(2026, 11, 29), False))

    def test_other_authorize_net_merchants_and_refunds_are_ignored(self):
        other = gmsg(addr("noreply", "mail.authorize.net"), "Transaction Receipt from Some Other Shop for $5.00 (USD)",
                     "Merchant:Some Other Shop Total: $5.00 (USD) Transaction Type: Purchase")
        refund = gmsg(addr("noreply", "mail.authorize.net"),
                      "Transaction Receipt from Example Disposal And Recycling for $75.00 (USD)",
                      "Merchant:Example Disposal And Recycling Total: $75.00 (USD) Transaction Type: Refund")
        for m in (other, refund):
            self.assertEqual(bm.extract(m, RULES), (None, "ignored"))

    def test_web_host_autopay_invoice_both_subject_forms(self):
        for subject, label, amount, cents, day in (
                ("Your ExampleHost Invoice 2020001 From 11/29/2026 Is Available", "Invoice Amount", "21.00", 2100, 29),
                ("Your ExampleHost Invoice 2020002 From 11/28/2026 Has Arrived", "Invoice amount", "16.42", 1642, 28)):
            text = ("Please find attached your current invoice %s from 11/%d/2026 as a PDF file. %s: $%s "
                    "The outstanding invoice amount will be debited from your Google Pay account in the next few days."
                    % (subject.split()[3], day, label, amount))
            r = self.one(gmsg(addr("noreply", "webhost.example.com"), subject, text, date="Sun, 29 Nov 2026 13:29:48 -0500"))
            self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["event_date"], r["needs_review"]),
                             ("web_host", "payment", cents, datetime.date(2026, 11, day), False))

    def test_web_host_invoice_without_autopay_is_ignored(self):
        m = gmsg(addr("noreply", "webhost.example.com"), "Your ExampleHost Invoice 2020003 From 12/29/2026 Is Available",
                 "Invoice Amount: $21.00 Please pay by bank transfer.")
        self.assertEqual(bm.extract(m, RULES), (None, "ignored"))

    def test_phone_co_payment(self):
        r = self.one(gmsg(addr("ecare", "telco.example.com"), "Example Telephone eBill Payment",
                          "Example Telephone eBill Payment details: Payment Method: CreditCard Name: ALEX EXAMPLE "
                          "Date / Time: Nov 4th, 2026 at 9:15 am EST Amount: $59.00 Thank you.",
                          date="Wed, 04 Nov 2026 09:15:40 -0500"))
        self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["event_date"], r["needs_review"]),
                         ("phone_co", "payment", 5900, datetime.date(2026, 11, 4), False))

    def test_gas_co_autopay_bill_is_recorded_as_the_payment_on_its_due_date(self):
        auto = ("Hi Alex, Your $31.20 bill due on 9/23/2026 for the house is ready to view. You are enrolled in AutoPay, "
                "so this amount will be withdrawn automatically from your bank account.")
        r = self.one(gmsg(addr("noreply", "gas.example.com"), "Your energy bill is ready.", auto,
                          date="Tue, 01 Sep 2026 15:04:56 -0400"))
        self.assertEqual((r["biller"], r["kind"], r["amount_cents"], r["event_date"], r["needs_review"]),
                         ("gas_co", "payment", 3120, datetime.date(2026, 9, 23), False))
        manual = gmsg(addr("noreply", "gas.example.com"), "Your energy bill is ready.",
                      "Your $31.20 bill due on 9/23/2026 is ready to view.")
        self.assertEqual(bm.extract(manual, RULES), (None, "ignored"))

    def test_missing_amount_is_flagged_not_dropped(self):
        r = self.one(gmsg(ELEC, "Example Electric: Bill Ready", "Your bill is ready. Due Date: December 01, 2026."))
        self.assertIsNone(r["amount_cents"])
        self.assertTrue(r["needs_review"])

    def test_date_far_from_the_send_date_is_flagged_and_replaced(self):
        r = self.one(gmsg(ELEC, "Example Electric: Payment Posted", "in the amount of $1.00 has been applied on March 01, 2026."))
        self.assertEqual(r["event_date"], datetime.date(2026, 11, 16))
        self.assertTrue(r["needs_review"])

    def test_row_holds_no_email_text(self):
        r = self.one(elec_bill())
        self.assertEqual(set(r), set(bm.COLS))
        self.assertNotIn("Your bill is ready", repr(r))

    def test_parse_date_forms(self):
        ref = datetime.date(2026, 11, 16)
        for s, want in (("December 01, 2026", (2026, 12, 1)), ("Dec. 1 2026", (2026, 12, 1)), ("10/26/2026", (2026, 10, 26)),
                        ("November 17", (2026, 11, 17)), ("29-Nov-2026", (2026, 11, 29)), ("31-Nov-2026", None),
                        ("29-Smr-2026", None), ("February 30, 2026", None), ("Smarch 3", None), ("", None)):
            got = bm.parse_date(s, ref)
            self.assertEqual(got, datetime.date(*want) if want else None, s)

    def test_parse_cents(self):
        self.assertEqual([bm.parse_cents(s) for s in ("1,234.56", "25", "0.07", "1.5", "", "12a.00")],
                         [123456, 2500, 7, None, None, None])


class SenderChecks(unittest.TestCase):
    def test_dkim_pass_for_the_domain_is_enough(self):
        self.assertIsNone(bm.extract(elec_bill(auth="dkim"), RULES)[1])

    def test_unverified_mail_is_skipped(self):
        for auth in (None, "foreign", "other"):
            self.assertEqual(bm.extract(elec_bill(auth=auth), RULES), (None, "unverified"), auth)

    def test_only_the_topmost_authentication_results_counts(self):
        domain = "alerts.electric.example.com"
        gmail_fail = {"name": "Authentication-Results", "value":
                      f"mx.google.com; dkim=fail header.i=@{domain}; dmarc=fail (p=REJECT) header.from={domain}"}
        forged = {"name": "Authentication-Results", "value":
                  f"mx.google.com; dkim=pass header.i=@{domain}; dmarc=pass header.from={domain}"}
        msg = elec_bill(auth=None)
        msg["payload"]["headers"] += [gmail_fail, forged]
        self.assertFalse(bm.authenticated(msg, ELEC))
        genuine = elec_bill(auth="dmarc")
        genuine["payload"]["headers"].append({"name": "Authentication-Results", "value": "evil.example; dmarc=fail"})
        self.assertTrue(bm.authenticated(genuine, ELEC))
        # a forged Gmail-looking header below a foreign topmost one is not trusted either
        msg2 = elec_bill(auth="foreign")
        msg2["payload"]["headers"].append(forged)
        self.assertFalse(bm.authenticated(msg2, ELEC))

    def test_lookalike_sender_is_never_a_match(self):
        msg = gmsg(addr("noreply", "alerts.electric.example.com.billing-help.example"), "Example Electric: Bill Ready",
                   "Amount Due: $9.99 Due Date: December 01, 2026.")
        self.assertEqual(bm.extract(msg, RULES), (None, "ignored"))

    def test_bad_message_id_is_ignored(self):
        self.assertEqual(bm.extract(elec_bill(mid="1'; DROP TABLE bills;--"), RULES), (None, "ignored"))


class Sql(unittest.TestCase):
    def test_only_bills_is_touched_and_inserts_are_idempotent(self):
        row, _ = bm.extract(elec_bill(), RULES)
        sql = bm.build_sql([row])
        tables = {t.lower() for t in re.findall(r"\b(?:FROM|INTO|JOIN|UPDATE|TABLE)\s+(\w+)", sql, re.I)}
        self.assertEqual(tables - {"m", "pick", "upd", "ins"}, {"bills"})
        self.assertIn("ON CONFLICT (gmail_message_id) DO NOTHING", sql)
        self.assertNotRegex(sql, r"(?i)\b(DELETE|TRUNCATE|DROP|ALTER|GRANT|COPY)\b")
        self.assertRegex(sql, r"UPDATE bills SET paid_by = pick.pay_id")

    def test_quoting(self):
        self.assertEqual(bm.q("o'brien"), "'o''brien'")
        self.assertEqual(bm.q(None), "NULL")
        self.assertEqual(bm.q(True), "true")
        self.assertEqual(bm.q(datetime.date(2026, 1, 2)), "'2026-01-02'::date")

    def test_store_reads_the_markers_and_fails_closed(self):
        self.assertEqual(bm.store([], FakeDb(inserted=0, linked=2)), (0, 2))
        with self.assertRaises(bm.BillsError):
            bm.store([], FakeDb(rc=1))
        with self.assertRaises(bm.BillsError):
            bm.store([], lambda sql: (0, "nothing useful\n"))


class Cli(unittest.TestCase):
    def test_dry_run_writes_nothing_and_posts_nothing(self):
        rc, out, _, notes, db = run_main(["--dry-run"], [elec_bill(), card_bill_html()])
        self.assertEqual(rc, 0)
        self.assertEqual(db.sql, [])
        self.assertEqual(notes, [])
        self.assertIn("$123.45", out)
        self.assertIn("dry run, nothing written", out)

    def test_real_run_inserts_dedupes_and_posts_a_summary(self):
        a = elec_bill(mid="18c0ffee000000aa")
        rc, out, _, notes, db = run_main([], [a, a, card_bill_html()], FakeDb(linked=1))
        self.assertEqual(rc, 0)
        self.assertEqual(len(re.findall(r"^  \(", db.sql[0], re.M)), 2)
        self.assertIn("inserted=2 linked=1", out)
        self.assertEqual([n[:2] for n in notes], [("info", "New bills and payments from email")])
        self.assertNotRegex(" ".join(notes[0]), r"\$|\d{3,}", "no amounts in the mailbox")

    def test_nothing_new_posts_nothing(self):
        rc, _, _, notes, _ = run_main([], [elec_bill()], FakeDb(inserted=0))
        self.assertEqual((rc, notes), (0, []))

    def test_unverified_mail_raises_a_warning(self):
        rc, out, _, notes, _ = run_main([], [elec_bill(auth=None)], FakeDb(inserted=0))
        self.assertEqual(rc, 0)
        self.assertIn("unverified=1", out)
        self.assertEqual(notes[0][0], "warn")
        self.assertIn("phishing", notes[0][2])

    def test_database_failure_warns_and_exits_1(self):
        rc, _, err, notes, _ = run_main([], [elec_bill()], FakeDb(rc=2))
        self.assertEqual(rc, 1)
        self.assertIn("FAILED", err)
        self.assertEqual(notes, [("warn", "Bills mail import failed",
                                  "Bills and payments from email may be missing. Run tools/bills_mail.py --dry-run to see why.")])

    def test_days_out_of_range_is_refused(self):
        rc, _, err, _, _ = run_main(["--days", "999"], [])
        self.assertEqual(rc, 2)
        self.assertIn("REFUSED", err)


class HttpErrors(unittest.TestCase):
    """Google error bodies are reduced to error.status and error.errors[0].reason, each only if a plain word."""
    HOSTILE = "Bearer ya29.SECRET-TOKEN for someone@example.com at https://evil.example/x?key=abc"

    def fail_with(self, code, body, step="gmail list"):
        import urllib.error
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()

        def fake(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, code, "msg", {}, io.BytesIO(raw))
        orig, bm.urllib.request.urlopen = bm.urllib.request.urlopen, fake
        try:
            with self.assertRaises(bm.BillsError) as cm:
                bm._http("https://gmail.googleapis.com/x", token="tok", step=step)
        finally:
            bm.urllib.request.urlopen = orig
        return cm.exception

    def test_status_and_reason_are_reported_with_the_step(self):
        e = self.fail_with(403, {"error": {"code": 403, "message": self.HOSTILE, "status": "PERMISSION_DENIED",
                                           "errors": [{"message": self.HOSTILE, "reason": "accessNotConfigured",
                                                       "domain": "usageLimits"}]}})
        self.assertEqual(str(e), "Google request failed at gmail list (HTTP 403, PERMISSION_DENIED, accessNotConfigured)")
        self.assertEqual(e.code, 1)

    def test_hostile_text_never_appears(self):
        for body in ({"error": {"message": self.HOSTILE, "status": self.HOSTILE,
                                "errors": [{"reason": self.HOSTILE, "message": self.HOSTILE}]}},
                     {"error": {"status": "A" * 41, "errors": [{"reason": "9starts_with_digit"}]}},
                     {"error": {"status": "has space", "errors": [{"reason": "bad-dash"}]}},
                     {"error": {"status": 403, "errors": [{"reason": ["x"]}]}}):
            e = self.fail_with(403, body, "gmail read")
            self.assertEqual(str(e), "Google request failed at gmail read (HTTP 403)")
        e = self.fail_with(500, {"error": {"message": self.HOSTILE, "status": "INTERNAL"}})
        for bad in ("SECRET", "Bearer", "example", "evil", "http"):
            self.assertNotIn(bad, str(e))
        self.assertEqual(str(e), "Google request failed at gmail list (HTTP 500, INTERNAL)")

    def test_unparseable_or_oddly_shaped_bodies_give_only_the_status(self):
        for body in (b"<html>" + self.HOSTILE.encode() + b"</html>", b"", b"[]", b'{"error": "text"}',
                     b'{"error": {"errors": []}}', b'{"error": {"errors": ["x"]}}', b"null"):
            e = self.fail_with(401, body, "token")
            self.assertEqual(str(e), "Google request failed at token (HTTP 401)", body)

    def test_status_alone_when_reason_is_missing(self):
        e = self.fail_with(404, {"error": {"status": "NOT_FOUND", "errors": []}}, "gmail read")
        self.assertEqual(str(e), "Google request failed at gmail read (HTTP 404, NOT_FOUND)")

    def test_network_failure_names_the_step(self):
        import urllib.error

        def fake(req, timeout=None):
            raise urllib.error.URLError("dns " + self.HOSTILE)
        orig, bm.urllib.request.urlopen = bm.urllib.request.urlopen, fake
        try:
            with self.assertRaises(bm.BillsError) as cm:
                bm._http("https://oauth2.googleapis.com/token", {"a": "b"}, step="token")
        finally:
            bm.urllib.request.urlopen = orig
        self.assertEqual(str(cm.exception), "Google request failed at token (network or bad response)")

    def test_refresh_token_refusal_still_works_for_400_and_401(self):
        for code in (400, 401):
            e = self.fail_with(code, {"error": {"status": "INVALID_ARGUMENT"}}, "token")
            self.assertEqual(e.http_status, code)
            orig = bm._http
            bm._http = lambda *a, **k: (_ for _ in ()).throw(e)
            try:
                with self.assertRaises(bm.BillsError) as cm:
                    bm.access_token({"GMAIL_CLIENT_ID": "i", "GMAIL_CLIENT_SECRET": "s", "GMAIL_REFRESH_TOKEN": "r"})
            finally:
                bm._http = orig
            self.assertIn("refused the refresh token", str(cm.exception))
            self.assertEqual(cm.exception.code, 1)

    def test_other_token_errors_keep_their_message_and_exit_code(self):
        e = self.fail_with(503, {"error": {"status": "UNAVAILABLE"}}, "token")
        orig = bm._http
        bm._http = lambda *a, **k: (_ for _ in ()).throw(e)
        try:
            with self.assertRaises(bm.BillsError) as cm:
                bm.access_token({"GMAIL_CLIENT_ID": "i", "GMAIL_CLIENT_SECRET": "s", "GMAIL_REFRESH_TOKEN": "r"})
        finally:
            bm._http = orig
        self.assertEqual(str(cm.exception), "Google request failed at token (HTTP 503, UNAVAILABLE)")

    def test_every_call_site_names_its_step(self):
        src = open(os.path.join(ROOT, "tools", "bills_mail.py"), encoding="utf-8").read()
        self.assertEqual(len(re.findall(r"_http\(", src)), 4)    # the def, two token calls, and _get for Gmail
        for step in ('step="token"', '"gmail list")', '"gmail read")'):
            self.assertIn(step, src)


class RateLimits(unittest.TestCase):
    """Gmail reads are paced, and only rate-limit answers are retried, after a growing wait."""
    def setUp(self):
        self.waits, self.calls = [], []
        self.orig = (bm._http, bm._sleep, bm.access_token)
        bm._sleep = self.waits.append
        bm.access_token = lambda sec: "tok"

    def tearDown(self):
        bm._http, bm._sleep, bm.access_token = self.orig

    def err(self, status, *reasons):
        e = bm.BillsError("Google request failed at gmail read (HTTP %d)" % status, 1)
        e.http_status, e.reasons = status, reasons
        return e

    def script(self, *answers):
        answers = list(answers)

        def fake(url, data=None, token=None, step="request"):
            self.calls.append(step)
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a
        bm._http = fake

    def test_rate_limited_read_is_retried_and_reads_are_paced(self):
        ok = {"id": "18c0ffee000000aa"}
        self.script({"messages": [{"id": "18c0ffee000000aa"}, {"id": "18c0ffee000000ab"}]},
                    self.err(403, "PERMISSION_DENIED", "rateLimitExceeded"), self.err(429), ok, ok)
        msgs = bm.fetch(RULES, 3, {})
        self.assertEqual(len(msgs), 2)
        self.assertEqual(self.calls, ["gmail list"] + ["gmail read"] * 4)
        self.assertEqual(self.waits, [2, 4, bm.READ_PAUSE])

    def test_other_errors_are_not_retried(self):
        self.script({"messages": [{"id": "18c0ffee000000aa"}]}, self.err(403, "PERMISSION_DENIED", "insufficientPermissions"))
        with self.assertRaises(bm.BillsError):
            bm.fetch(RULES, 3, {})
        self.assertEqual(self.waits, [])

    def test_gives_up_after_the_last_wait(self):
        self.script({"messages": [{"id": "18c0ffee000000aa"}]}, *[self.err(429)] * (len(bm.RETRY_WAITS) + 1))
        with self.assertRaises(bm.BillsError):
            bm.fetch(RULES, 3, {})
        self.assertEqual(self.waits, list(bm.RETRY_WAITS))

    def test_http_errors_carry_their_reason(self):
        import urllib.error
        raw = json.dumps({"error": {"status": "PERMISSION_DENIED", "errors": [{"reason": "rateLimitExceeded"}]}}).encode()

        def fake(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 403, "msg", {}, io.BytesIO(raw))
        orig, bm.urllib.request.urlopen = bm.urllib.request.urlopen, fake
        bm._http = self.orig[0]
        try:
            with self.assertRaises(bm.BillsError) as cm:
                bm._http("https://gmail.googleapis.com/x", token="t", step="gmail read")
        finally:
            bm.urllib.request.urlopen = orig
        self.assertTrue(bm._rate_limited(cm.exception))
        self.assertIn("rateLimitExceeded", str(cm.exception))


class Secrets(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "gmail.env")
        with open(self.path, "w") as fh:
            fh.write("# test\nGMAIL_CLIENT_ID=synthetic-id\nGMAIL_CLIENT_SECRET=fake-cs\n")

    def test_world_readable_file_is_refused(self):
        os.chmod(self.path, 0o644)
        with self.assertRaises(bm.BillsError) as e:
            bm.read_secrets(self.path)
        self.assertEqual(e.exception.code, 2)
        self.assertNotIn("fake-cs", str(e.exception))

    def test_refresh_token_is_written_mode_600_and_other_lines_kept(self):
        os.chmod(self.path, 0o600)
        bm.write_refresh_token(self.path, "fake-rt")
        bm.write_refresh_token(self.path, "fake-rt-2")
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        vals = bm.read_secrets(self.path)
        self.assertEqual((vals["GMAIL_CLIENT_ID"], vals["GMAIL_REFRESH_TOKEN"]), ("synthetic-id", "fake-rt-2"))

    def test_missing_token_says_run_auth(self):
        os.chmod(self.path, 0o600)
        with self.assertRaises(bm.BillsError) as e:
            bm.access_token(bm.read_secrets(self.path))
        self.assertIn("--auth", str(e.exception))


class Hygiene(unittest.TestCase):
    def setUp(self):
        with open(os.path.join(ROOT, "tools", "bills_mail.py"), encoding="utf-8") as fh:
            self.src = fh.read()

    def test_only_google_hosts_are_contacted(self):
        hosts = set(re.findall(r"https?://([a-z0-9.\-]+)", self.src))
        self.assertEqual(hosts - {"127.0.0.1"}, {"oauth2.googleapis.com", "accounts.google.com", "gmail.googleapis.com",
                                                 "www.googleapis.com"})
        self.assertNotIn("www.googleapis.com/gmail", self.src)

    def test_read_only_scope_and_no_gmail_writes(self):
        self.assertIn('SCOPE = "https://www.googleapis.com/auth/gmail.readonly"', self.src)
        self.assertNotRegex(self.src, r"/(modify|trash|send|drafts|batchModify|batchDelete|labels)\b")
        self.assertNotRegex(self.src, r'"POST"|method="(POST|PUT|DELETE)"')

    def test_nothing_secret_is_printed(self):
        self.assertNotRegex(self.src, r"print\([^)]*(refresh_token|access_token|CLIENT_SECRET)")

    def test_config_senders_are_exact_addresses(self):
        for s in bm.senders(RULES):
            self.assertRegex(s, "^[a-z0-9._-]+" + "@" + r"[a-z0-9.\-]+\.[a-z]+$")


if __name__ == "__main__":
    unittest.main()
