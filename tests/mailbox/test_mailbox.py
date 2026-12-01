"""tools/mailbox.py: scrubbing, validation, dedupe and cap wiring, SQL scope, CLI. Offline, synthetic data only:
    python3 -I -B tests/mailbox/test_mailbox.py

No database. FakeDb stands in for psql: it reads the source and title back out of the generated statement and applies the
dedupe / cap rules the statement states (unread, same source and title, 24 h; 20 per source per 24 h), so these tests prove the
Python side and the statement's parameters, not Postgres itself (that first runs on the VPS: --test-message)."""
import contextlib
import importlib.util
import io
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *rel.split("/")))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


mb = load("mailbox_tool", "tools/mailbox.py")


def source_text():
    with open(os.path.join(ROOT, "tools", "mailbox.py"), encoding="utf-8") as fh:
        return fh.read()

TABLE_REFS = re.compile(r"\b(?:FROM|INTO|JOIN|UPDATE|TABLE)\s+(\w+)", re.I)


class FakeDb:
    """runner(sql) -> (rc, out). rows: dicts source, title, read, age_h."""

    def __init__(self, rows=(), rc=0):
        self.rows, self.rc, self.sql = [dict(r) for r in rows], rc, []

    def __call__(self, sql):
        self.sql.append(sql)
        if self.rc:
            return self.rc, ""
        s, t = re.search(r"WHERE source = '((?:[^']|'')*)' AND title = '((?:[^']|'')*)' AND read_at IS NULL", sql).groups()
        s, t = s.replace("''", "'"), t.replace("''", "'")
        hours = int(re.search(r"interval '(\d+) hours'", sql).group(1))
        cap = int(re.search(r"\(SELECT n FROM cnt\) < (\d+)", sql).group(1))
        recent = [r for r in self.rows if r["source"] == s and r["age_h"] < hours]
        if any(r["title"] == t and not r["read"] for r in recent):
            return 0, "result:duplicate\n"
        if len(recent) >= cap:
            return 0, "result:capped\n"
        self.rows.append({"source": s, "title": t, "read": False, "age_h": 0})
        return 0, "result:inserted\n"


class Scrub(unittest.TestCase):
    CASES = [
        ("Card 1234567890 declined", "Card [number] declined"),
        ("ending 1234", "ending [number]"),
        ("ref 123 ok", "ref 123 ok"),                                   # three digits are not an identifier
        ("call 555-123-4567 now", "call [number] now"),
        ("acct 1234-5678", "acct [number]"),
        ("mail me@example.com please", "mail [email] please"),
        ("see https://example.com/a?b=1 and www.example.org", "see [url] and [url]"),
        ("balance xxxx9876 low", "balance [number] low"),
        ("transfer to John Smith failed", "transfer to [name] failed"),
        ("hello Mr. Jones Brown", "hello [name]"),
        ("ZELLE JANE ROE paid", "[name] paid"),
        ("Weather snapshot failed", "Weather snapshot failed"),
        ("Finance Barn ledger CSV OFX", "Finance Barn ledger CSV OFX"),
        ("12 transactions categorized, 3 need review", "12 transactions categorized, 3 need review"),
        ("tab\tand\x00nul\x07bell‮flip", "tab and nul bell flip"),
        ("line1\nline2", "line1 line2"),
        ("back\\slash", "back slash"),
        ("１２３４５ fullwidth", "[number] fullwidth"),
        ("", ""),
        (None, ""),
    ]

    def test_cases(self):
        for raw, want in self.CASES:
            self.assertEqual(mb.scrub(raw, 120), want, repr(raw))

    def test_caps(self):
        self.assertEqual(len(mb.scrub("a" * 500, mb.MAX_TITLE)), 120)
        self.assertEqual(len(mb.scrub("b" * 5000, mb.MAX_BODY, keep_newlines=True)), 1000)

    def test_body_keeps_paragraph_breaks_but_not_controls(self):
        self.assertEqual(mb.scrub("a\n\n\n\nb\x00 c", 100, keep_newlines=True), "a\n\nb c")

    def test_no_digit_run_of_four_survives_any_shape(self):
        for raw in ("1234", "12 34 56 78", "1-2-3-4-5-6-7", "x" + "9" * 30, "a1b2c3d4", "0000"):
            out = mb.scrub(raw, 200)
            self.assertFalse(re.search(r"\d{4}", out), (raw, out))


class Validation(unittest.TestCase):
    def test_severity(self):
        for bad in ("ok", "INFO", "", None, "red"):
            with self.assertRaises(mb.MailboxError) as c:
                mb.post("src", bad, "t", runner=FakeDb())
            self.assertEqual(c.exception.code, 2)
        for good in mb.SEVERITIES:
            self.assertEqual(mb.post("src", good, "t " + good, runner=FakeDb()), "inserted")

    def test_link(self):
        for good in (None, "", "#blind", "/ledger", "/a/b?c=1#d", "#"):
            mb.check_link(good)
        for bad in ("https://evil.example", "//evil.example", "/\\evil.example", "javascript:alert(1)", "blind", "mailto:a@b.c",
                    "/a b", "/<x>", "/" + "a" * 300, 5):
            with self.assertRaises(mb.MailboxError, msg=repr(bad)):
                mb.check_link(bad)

    def test_source_is_a_short_lowercase_word(self):
        self.assertEqual(mb.check_source(" Weather "), "weather")
        for bad in ("", "a b", "x'; DROP TABLE mailbox;--", "9lives", "a" * 41, None):
            with self.assertRaises(mb.MailboxError, msg=repr(bad)):
                mb.check_source(bad)

    def test_empty_title_after_scrubbing_is_refused(self):
        with self.assertRaises(mb.MailboxError):
            mb.post("src", "info", "\x00\x01  ", runner=FakeDb())

    def test_refusal_never_reaches_the_database(self):
        db = FakeDb()
        for args in (("src", "bad", "t"), ("src", "info", "t", "", "http://x.example")):
            with self.assertRaises(mb.MailboxError):
                mb.post(*args, runner=db)
        self.assertEqual(db.sql, [])


class DedupeAndCap(unittest.TestCase):
    def test_unread_duplicate_in_24h_is_skipped(self):
        db = FakeDb([{"source": "weather", "title": "Weather snapshot failed", "read": False, "age_h": 3}])
        self.assertEqual(mb.post("weather", "warn", "Weather snapshot failed", runner=db), "duplicate")
        self.assertEqual(len(db.rows), 1)

    def test_read_or_old_or_other_source_is_not_a_duplicate(self):
        for row in ({"source": "weather", "title": "T", "read": True, "age_h": 1},
                    {"source": "weather", "title": "T", "read": False, "age_h": 25},
                    {"source": "ledger", "title": "T", "read": False, "age_h": 1},
                    {"source": "weather", "title": "Other", "read": False, "age_h": 1}):
            self.assertEqual(mb.post("weather", "warn", "T", runner=FakeDb([row])), "inserted", row)

    def test_scrubbed_title_is_what_is_compared(self):
        db = FakeDb()
        self.assertEqual(mb.post("src", "warn", "Failed 11111", runner=db), "inserted")
        self.assertEqual(mb.post("src", "warn", "Failed 22222", runner=db), "duplicate")

    def test_daily_cap_is_20_per_source(self):
        db = FakeDb()
        got = [mb.post("busy", "info", "message %d" % i, runner=db) for i in range(25)]
        self.assertEqual(got.count("inserted"), 20)
        self.assertEqual(got[20:], ["capped"] * 5)
        self.assertEqual(mb.post("quiet", "info", "message 0", runner=db), "inserted")

    def test_rows_older_than_a_day_do_not_count_toward_the_cap(self):
        db = FakeDb([{"source": "busy", "title": "old %d" % i, "read": True, "age_h": 30} for i in range(20)])
        self.assertEqual(mb.post("busy", "info", "fresh", runner=db), "inserted")

    def test_statement_states_the_rules(self):
        sql = mb.build_post_sql("src", "warn", "t", "b", "#x")
        for frag in ("read_at IS NULL", "interval '24 hours'", "< 20", "NOT EXISTS (SELECT 1 FROM dup)"):
            self.assertIn(frag, sql)


class Failure(unittest.TestCase):
    def test_database_failure_is_a_short_safe_error(self):
        with self.assertRaises(mb.MailboxError) as c:
            mb.post("src", "info", "secret-ish title", runner=FakeDb(rc=1))
        self.assertEqual(c.exception.code, 1)
        self.assertNotIn("title", str(c.exception))

    def test_unparseable_output_is_a_failure(self):
        with self.assertRaises(mb.MailboxError):
            mb.post("src", "info", "t", runner=lambda sql: (0, "garbage"))

    def test_notify_never_raises(self):
        def boom(sql):
            raise RuntimeError("psql exploded")
        self.assertFalse(mb.notify("src", "info", "t", runner=boom))
        self.assertFalse(mb.notify("src", "nonsense", "t", runner=FakeDb()))
        self.assertFalse(mb.notify("src", "info", "t", runner=FakeDb(rc=1)))
        self.assertTrue(mb.notify("src", "info", "t", runner=FakeDb()))
        self.assertFalse(mb.notify("src", "info", "t", runner=lambda s: (0, "result:duplicate")))

    def test_docker_missing_is_a_clean_failure(self):
        orig = mb.subprocess.run

        def no_docker(*a, **k):
            raise OSError("no docker")
        mb.subprocess.run = no_docker
        try:
            self.assertEqual(mb.docker_psql("select 1;"), (127, ""))
        finally:
            mb.subprocess.run = orig


class SqlScope(unittest.TestCase):
    HOSTILE = "x'); DROP TABLE mailbox; --"

    def sqls(self):
        t, b = mb.prepare("src", "crit", self.HOSTILE, self.HOSTILE + "\n\\! echo hi\n", "#a")[2:4]
        return [mb.build_post_sql("src", "info", "T", "", None), mb.build_post_sql("src", "crit", t, b, "#a")]

    def test_only_insert_and_select_and_only_mailbox(self):
        for sql in self.sqls():
            code = re.sub(r"'(?:[^']|'')*'", "''", sql)       # judge the statement, not the data in it
            self.assertEqual(set(TABLE_REFS.findall(code)) - {"dup", "cnt", "ins"}, {"mailbox"})
            for word in ("UPDATE", "DELETE", "DROP", "ALTER", "TRUNCATE", "CREATE", "GRANT", "COPY", "REVOKE", "DO", "CALL"):
                self.assertIsNone(re.search(r"\b%s\b" % word, code, re.I), word)
            self.assertEqual(len(re.findall(r"\bINSERT\b", code, re.I)), 1)
            self.assertEqual(len(re.findall(r"\bINSERT INTO mailbox\b", code)), 1)

    def test_hostile_text_cannot_add_a_backslash_or_leave_its_literal(self):
        for sql in self.sqls():
            # the only backslashes are the two psql settings at the top: none came from data
            self.assertEqual(len(re.findall(r"\\", sql)), 2)
        self.assertEqual(re.sub(r"'(?:[^']|'')*'", "", mb.q(self.HOSTILE)), "")   # one complete literal, nothing outside it

    def test_runs_as_the_app_role_with_the_password_inside_the_container(self):
        src = source_text()
        self.assertIn("-U codyhq_app", src)
        self.assertIn("PW_VAR=CODYHQ_APP_PASSWORD", src)
        self.assertNotIn("codyhq_api", src)
        self.assertIn("stderr=subprocess.PIPE", src)
        self.assertNotRegex(src, r"print\([^)]*\.stderr")   # psql stderr is captured and dropped

    def test_stdlib_only(self):
        src = source_text()
        mods = set(re.findall(r"^(?:import|from)\s+(\w+)", src, re.M))
        self.assertTrue(mods <= {"argparse", "re", "subprocess", "sys", "unicodedata"}, mods)


class Cli(unittest.TestCase):
    def run_cli(self, argv, db):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = mb.main(argv, runner=db)
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def test_post(self):
        db = FakeDb()
        rc, out, err = self.run_cli(["post", "--source", "weather", "--severity", "warn", "--title", "Weather snapshot failed",
                                     "--link", "#blind"], db)
        self.assertEqual((rc, out.strip(), err), (0, "mailbox: inserted", ""))
        again = self.run_cli(["post", "--source", "weather", "--severity", "warn", "--title", "Weather snapshot failed"], db)
        self.assertEqual((again[0], again[1].strip()), (0, "mailbox: duplicate"))

    def test_test_message_both_spellings(self):
        for argv in (["--test-message"], ["post", "--test-message"]):
            db = FakeDb()
            rc, out, _ = self.run_cli(argv, db)
            self.assertEqual((rc, out.strip()), (0, "mailbox: inserted"))
            self.assertEqual((db.rows[0]["source"], db.rows[0]["title"]), ("farmhouse", "Mailbox is live"))
            self.assertIn("'info'", db.sql[0])

    def test_refusals_and_failures_exit_non_zero_with_short_messages(self):
        rc, out, err = self.run_cli(["post", "--source", "x", "--severity", "warn", "--title", "t", "--link", "https://e.example"], FakeDb())
        self.assertEqual((rc, out), (2, ""))
        self.assertTrue(err.startswith("REFUSED:") and len(err) < 120)
        rc, out, err = self.run_cli(["post", "--source", "x", "--severity", "warn", "--title", "t"], FakeDb(rc=1))
        self.assertEqual((rc, out), (1, ""))
        self.assertTrue(err.startswith("FAILED:") and len(err) < 120)
        self.assertNotEqual(self.run_cli(["post", "--source", "x"], FakeDb())[0], 0)
        self.assertNotEqual(self.run_cli(["post", "--source", "x", "--severity", "fatal", "--title", "t"], FakeDb())[0], 0)


if __name__ == "__main__":
    unittest.main()
