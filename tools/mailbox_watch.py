#!/usr/bin/env python3
"""Stale-snapshot watcher (hourly cron):  python3 -I -B tools/mailbox_watch.py [--dry-run]

Looks at the modification time of two files and nothing else (it never opens them, so no secret or figure is read):
  - the ledger snapshot  web/data/ledger.json                       older than 6 days   -> warn row   (checked weekly)
  - the weather snapshot data/weather/weather_snapshot.json         older than 3 hours  -> warn row   (checked hourly)
--only ledger|weather runs one check, so each gets its own cron schedule (docs/MAILBOX.md).
A missing file counts as stale. Rows go through tools/mailbox.py, so its dedupe (one unread row per title per 24 hours)
and daily cap apply and an hourly run cannot flood the inbox. This tool is separate from the out-of-band health timer in
ops/, which deliberately does not depend on the database.
Exit: 0 checked (rows posted or not), 1 a row could not be posted (mailbox or database unavailable).
"""
import argparse
import importlib.util
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LEDGER = os.path.join(ROOT, "web", "data", "ledger.json")
WEATHER = os.environ.get("CODYHQ_WEATHER_OUT") or os.path.join(ROOT, "data", "weather", "weather_snapshot.json")
# name, title (fixed text: it is the dedupe key), advice, link, max age in hours
CHECKS = (
    ("ledger", "Ledger snapshot is out of date", "Import your latest bank files, then run tools/export_snapshot.py.", None, 144),
    ("weather", "Weather snapshot is out of date", "The weather collector may be failing. See docs/WEATHER.md.", "#blind", 3),
)


def _mailbox():
    spec = importlib.util.spec_from_file_location(
        "codyhq_mailbox", os.path.join(os.path.dirname(os.path.abspath(__file__)), "mailbox.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def age_hours(path, now):
    """Hours since the file was last written, or None if it is missing or unreadable."""
    try:
        return max(0.0, (now - os.stat(path).st_mtime) / 3600.0)
    except OSError:
        return None


def stale(paths, now, only=None):
    """[(name, title, body, link, age_or_None)] for every file past its limit (only: restrict to one check name)."""
    out = []
    for name, title, advice, link, limit in CHECKS:
        if only and name != only:
            continue
        age = age_hours(paths[name], now)
        if age is None:
            out.append((name, title, "The file is missing. " + advice, link, None))
        elif age > limit:
            out.append((name, title, "Last written %d hours ago (limit %d). %s" % (age, limit, advice), link, age))
    return out


def main(argv=None, now=None, post=None):
    ap = argparse.ArgumentParser(prog="mailbox_watch")
    ap.add_argument("--ledger", default=LEDGER)
    ap.add_argument("--weather", default=WEATHER)
    ap.add_argument("--only", choices=[c[0] for c in CHECKS], help="run just this check (default: all)")
    ap.add_argument("--dry-run", action="store_true", help="print what would be posted; post nothing")
    a = ap.parse_args(argv)
    found = stale({"ledger": a.ledger, "weather": a.weather}, time.time() if now is None else now, a.only)
    for name in (c[0] for c in CHECKS if not a.only or c[0] == a.only):
        hit = [f for f in found if f[0] == name]
        print("mailbox_watch: %s %s" % (name, "STALE" if hit else "ok"))
    rc = 0
    for name, title, body, link, _ in found:
        if a.dry_run:
            continue
        try:
            (post or _mailbox().post)("watch", "warn", title, body, link)
        except Exception:                 # MailboxError or an import problem: say so briefly, keep checking
            print("mailbox_watch: could not post the %s row (details suppressed)" % name, file=sys.stderr)
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
