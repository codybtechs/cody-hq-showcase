"""tools/mailbox_watch.py: file ages only, warn rows through the mailbox tool. Offline, synthetic files in a temp directory:
    python3 -I -B tests/mailbox/test_watch.py"""
import contextlib
import importlib.util
import io
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
spec = importlib.util.spec_from_file_location("mailbox_watch", os.path.join(ROOT, "tools", "mailbox_watch.py"))
mw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mw)

NOW = 1_900_000_000.0
HOUR = 3600.0


class Watch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ledger, self.weather = os.path.join(self.d, "ledger.json"), os.path.join(self.d, "weather.json")

    def touch(self, path, hours_old):
        with open(path, "w") as fh:
            fh.write("{}")
        os.utime(path, (NOW - hours_old * HOUR, NOW - hours_old * HOUR))

    def run_watch(self, *extra):
        posts = []
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mw.main(["--ledger", self.ledger, "--weather", self.weather] + list(extra), now=NOW,
                         post=lambda *a: posts.append(a) or "inserted")
        return rc, posts, out.getvalue(), err.getvalue()

    def test_fresh_files_post_nothing(self):
        self.touch(self.ledger, 143)
        self.touch(self.weather, 2.9)
        rc, posts, out, _ = self.run_watch()
        self.assertEqual((rc, posts), (0, []))
        self.assertIn("ledger ok", out)
        self.assertIn("weather ok", out)

    def test_ledger_past_6_days_warns(self):
        self.touch(self.ledger, 145)
        self.touch(self.weather, 1)
        rc, posts, _, _ = self.run_watch()
        self.assertEqual(rc, 0)
        self.assertEqual([p[:4] for p in posts], [("watch", "warn", "Ledger snapshot is out of date", posts[0][3])])
        self.assertIn("145 hours ago (limit 144)", posts[0][3])

    def test_weather_past_3_hours_warns_with_the_blind_link(self):
        self.touch(self.ledger, 1)
        self.touch(self.weather, 3.5)
        _, posts, _, _ = self.run_watch()
        self.assertEqual([(p[1], p[2], p[4]) for p in posts], [("warn", "Weather snapshot is out of date", "#blind")])

    def test_both_stale_and_missing_files_count(self):
        self.touch(self.ledger, 200)           # weather file does not exist
        _, posts, out, _ = self.run_watch()
        self.assertEqual([p[2] for p in posts], ["Ledger snapshot is out of date", "Weather snapshot is out of date"])
        self.assertIn("The file is missing.", posts[1][3])
        self.assertIn("weather STALE", out)

    def test_only_runs_one_check(self):
        self.touch(self.ledger, 200)
        self.touch(self.weather, 200)
        _, posts, out, _ = self.run_watch("--only", "ledger")
        self.assertEqual([p[2] for p in posts], ["Ledger snapshot is out of date"])
        self.assertIn("ledger STALE", out)
        self.assertNotIn("weather", out)
        _, posts, out, _ = self.run_watch("--only", "weather")
        self.assertEqual([p[2] for p in posts], ["Weather snapshot is out of date"])
        self.assertIn("weather STALE", out)
        self.assertNotIn("ledger", out)

    def test_dry_run_posts_nothing(self):
        _, posts, out, _ = self.run_watch("--dry-run")
        self.assertEqual(posts, [])
        self.assertIn("STALE", out)

    def test_titles_are_fixed_text_so_dedupe_works(self):
        self.touch(self.ledger, 200)
        self.touch(self.weather, 200)
        first = self.run_watch()[1]
        self.touch(self.ledger, 250)
        self.assertEqual([p[2] for p in first], [p[2] for p in self.run_watch()[1]])

    def test_a_post_failure_is_short_and_nonfatal_to_the_other_check(self):
        self.touch(self.ledger, 200)
        self.touch(self.weather, 200)
        tried = []

        def failing(*a):
            tried.append(a)
            raise RuntimeError("secret detail 4111111111111111")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = mw.main(["--ledger", self.ledger, "--weather", self.weather], now=NOW, post=failing)
        self.assertEqual((rc, len(tried)), (1, 2))
        self.assertNotIn("4111", out.getvalue() + err.getvalue())

    def test_posts_pass_the_real_mailbox_validation(self):
        mb = mw._mailbox()
        for name, title, advice, link, limit in mw.CHECKS:
            args = mb.prepare("watch", "warn", title, "Last written 80 hours ago (limit %d). %s" % (limit, advice), link)
            self.assertEqual(args[2], title, "scrubbing must leave the dedupe title unchanged")

    def test_reads_mtimes_only(self):
        with open(os.path.join(ROOT, "tools", "mailbox_watch.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertNotRegex(src, r"\bopen\(")
        self.assertIn("os.stat", src)
        self.assertTrue(set(re.findall(r"^(?:import|from)\s+(\w+)", src, re.M)) <= {"argparse", "importlib", "os", "sys", "time"})


if __name__ == "__main__":
    unittest.main()
