"""The mailbox docs say what the code does: the cron lines, the numbers, the deviation, and that nothing migrates.
    python3 -I -B tests/mailbox/test_docs.py"""
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


class Docs(unittest.TestCase):
    def test_weather_cron_falls_back_to_the_mailbox_cli(self):
        doc = read("docs", "WEATHER.md")
        line = next(ln for ln in doc.splitlines() if ln.startswith("*/30 * * * * root"))
        self.assertRegex(line, r"tools/weather_snapshot\.py >> /var/log/codyhq-weather\.log 2>&1 \|\| ")
        self.assertIn('tools/mailbox.py post --source weather --severity warn --title "Weather snapshot failed" --link "#blind"', line)
        self.assertNotIn("weather_snapshot.py\n", read("tools", "weather_snapshot.py").split("import")[0] and "")   # placeholder: see next test

    def test_weather_collector_has_no_database_or_mailbox_dependency(self):
        src = read("tools", "weather_snapshot.py")
        self.assertNotRegex(src, r"mailbox|psql|docker|postgres", "the collector stays free of the database")

    def test_mailbox_doc_has_the_watch_cron_and_the_numbers(self):
        doc = read("docs", "MAILBOX.md")
        self.assertIn("17 * * * * root cd /opt/codyhq && /usr/bin/python3 -I -B tools/mailbox_watch.py --only weather >> /var/log/codyhq-mailbox-watch.log 2>&1", doc)
        self.assertIn("17 9 * * 1 root cd /opt/codyhq && /usr/bin/python3 -I -B tools/mailbox_watch.py --only ledger >> /var/log/codyhq-mailbox-watch.log 2>&1", doc)
        self.assertNotIn("72 hours", doc)
        for fact in ("6 days", "3 hours", "--only weather", "--only ledger", "20 inserts per `source`", "24 hours", "120 characters", "1000", "Nothing here. The farm is quiet."):
            self.assertIn(fact, doc)
        self.assertIn("independent of the database", doc)
        self.assertIn("no migration, no new table and no new container", doc)

    def test_buildings_rows_are_updated(self):
        doc = read("docs", "BUILDINGS.md")
        row = next(ln for ln in doc.splitlines() if ln.startswith("| **Farmhouse: mailbox**"))
        self.assertIn("**operable**", row)
        self.assertIn("no `mailbox.json` exporter", row)
        self.assertNotIn("hard-coded", row)
        handyman = next(ln for ln in doc.splitlines() if ln.startswith("| **Handyman"))
        self.assertIn("independent of the database", handyman)

    def test_no_migration_was_added_for_the_mailbox(self):
        names = sorted(os.listdir(os.path.join(ROOT, "db", "migrations")))
        self.assertEqual(names[:4], ["001_core_ledger.sql", "002_platform.sql", "003_suggestions.sql", "004_notebook.sql"])
        for later in names[4:]:      # later features may add tables, but never change the mailbox's
            self.assertNotRegex(read("db", "migrations", later), r"(?i)\bmailbox\b", later)

if __name__ == "__main__":
    unittest.main()
