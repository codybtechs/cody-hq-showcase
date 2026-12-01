"""Unit test for health/alert.py message construction. No network, no .env."""
import importlib.util
import os
import unittest

ALERT = os.path.join(os.path.dirname(__file__), "..", "..", "health", "alert.py")
spec = importlib.util.spec_from_file_location("alert", ALERT)
alert = importlib.util.module_from_spec(spec)
spec.loader.exec_module(alert)


class BuildMessageTests(unittest.TestCase):
    def make(self, subject="CRITICAL: 1 check(s) failing", body="body"):
        return alert.build_message("sender@mail.example.org", "to@example.org", subject, body)

    def test_unique_message_ids_even_when_built_back_to_back(self):
        ids = {self.make()["Message-ID"] for _ in range(500)}
        self.assertEqual(len(ids), 500)

    def test_message_id_uses_sender_domain_and_angle_brackets(self):
        mid = self.make()["Message-ID"]
        self.assertTrue(mid.startswith("<") and mid.endswith("@mail.example.org>"), mid)

    def test_same_subject_and_body_still_differ(self):
        a, b = self.make(), self.make()
        self.assertNotEqual(a["Message-ID"], b["Message-ID"])
        self.assertNotEqual(a.get_content(), b.get_content())  # per-alert id in the footer

    def test_required_headers_present(self):
        m = self.make()
        self.assertEqual(m["Auto-Submitted"], "auto-generated")
        self.assertEqual(m["X-Auto-Response-Suppress"], "All")
        wire = m.as_string()
        self.assertRegex(wire, r"(?m)^Date: \w{3}, \d{2} \w{3} \d{4} \d{2}:\d{2}:\d{2} (\+0000|GMT)$")
        self.assertRegex(wire, r"(?m)^Message-ID: <[^>]+@mail\.example\.org>$")

    def test_stable_subject_prefix(self):
        for s in ("CRITICAL: 2 check(s) failing", "RECOVERED: all checks passing", "TEST: alert path check (ignore)"):
            self.assertTrue(self.make(subject=s)["Subject"].startswith("[Cody HQ] " + s.split(":")[0] + ":"))

    def test_body_is_preserved_and_has_alert_id(self):
        m = self.make(body="line one\nline two\n")
        text = m.get_content()
        self.assertIn("line one\nline two", text)
        self.assertIn("Cody HQ alert id:", text)


if __name__ == "__main__":
    unittest.main()
