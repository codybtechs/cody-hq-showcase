#!/usr/bin/env python3
"""Runs the node and browser suites of the notebook and the Deer blind from one place, so `python -m unittest discover -s tests/api`
covers everything. The browser one skips with its reason unless playwright-core and a Chromium-family browser are found
(PLAYWRIGHT_CORE, CHROME_PATH), like tests/market/browser_market.js."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Node(unittest.TestCase):
    def test_sun_and_moon_against_known_dates(self):
        p = subprocess.run(["node", os.path.join(HERE, "skycalc_test.js")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-500:])
        self.assertRegex(p.stdout, r"\d+ pass 0 fail")

    def test_typed_times_become_strict_24_hour(self):
        p = subprocess.run(["node", os.path.join(HERE, "notebook_time_test.js")], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-500:])
        self.assertRegex(p.stdout, r"\d+ pass 0 fail")

    def test_the_notebook_and_the_deer_blind_in_a_real_browser(self):
        p = subprocess.run(["node", os.path.join(HERE, "browser_blind.js")], capture_output=True, text=True, encoding="utf-8", timeout=420)
        if p.stdout.startswith("SKIP:"):
            self.skipTest(p.stdout.strip())
        self.assertEqual(p.returncode, 0, p.stdout[-2500:] + p.stderr[-300:])
        self.assertIn(" 0 fail", p.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
