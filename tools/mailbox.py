#!/usr/bin/env python3
"""Farmhouse mailbox producer: one scrubbed row per event.   python3 -I -B tools/mailbox.py post --source X --severity warn --title "..."

A small library (post, notify) plus a CLI. The HQ API only ever marks rows read; every row is inserted here, by the app
role (codyhq_app, which already has INSERT and SELECT on mailbox), the same way categorize.py talks to Postgres.

Rules:
- severity is info, warn or crit. link is "#..." or "/..." only (an in-page or same-site path, never an external URL).
- title and body are scrubbed BEFORE they leave this process: control characters stripped, emails, URLs, digit runs of
  4+ (and phone/account-shaped digit groups), masked account tokens and anything that looks like a person name are replaced
  by a placeholder; title capped at 120 characters, body at 1000.
- best-effort dedupe, no unique index: an UNREAD row with the same source and title from the last 24 hours means the insert
  is skipped; at most 20 inserts per source per rolling 24 hours. Both are one statement, so a race can let a rare
  duplicate through. That is accepted.
- the SQL only ever INSERTs into and SELECTs from mailbox. The password is read inside the container from its own env, psql
  stderr is never printed, and a failure is a short message and a non-zero exit.
- callers must never depend on this: use notify(), which cannot raise, and move on.
Exit: 0 posted or skipped (duplicate, capped), 1 database failure, 2 refused (bad severity, link or text).
"""
import argparse
import re
import subprocess
import sys
import unicodedata

CONTAINER = "codyhq-postgres"
SEVERITIES = ("info", "warn", "crit")
MAX_TITLE = 120
MAX_BODY = 1000
MAX_SOURCE = 40
DEDUPE_HOURS = 24
DAILY_CAP = 20


class MailboxError(Exception):
    """Safe to print: never contains message content. code is the exit status for the CLI."""

    def __init__(self, msg, code=2):
        Exception.__init__(self, msg)
        self.code = code


# ---- scrubbing (pure) ---------------------------------------------------------------------------------
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)+")
_URL = re.compile(r"(?:https?://|www\.)\S+", re.I)
_GROUP = re.compile(r"\d(?:[ .\-]?\d){6,}")                  # 7+ digits with single separators: phone, account, card
_RUN = re.compile(r"\d{4,}")
_MASKED = re.compile(r"(?<![A-Za-z0-9])(?:[xX]{2,}[\d\-]+|[*•]{2,}[\d\-]*)")   # xxxx1234, ****1234 account masks
_HONORIFIC = re.compile(r"\b(?:Mr|Mrs|Ms|Mx|Miss|Dr|Prof)\.?[ \t]+[A-Z][A-Za-z'\-]+(?:[ \t]+[A-Z][A-Za-z'\-]+)*")
_TITLE_NAME = re.compile(r"\b[A-Z][a-z]+(?:'[A-Za-z]+)?(?:[ \t]+[A-Z][a-z]+(?:'[A-Za-z]+)?)+\b")   # two or more Capitalized Words
_CAPS_NAME = re.compile(r"\b[A-Z]{3,}(?:[ \t]+[A-Z]{3,})+\b")                                      # JOHN SMITH
_BS = re.compile(r"\\")
# Capitalized words that are HQ's own vocabulary or common acronyms: not people, so not worth a placeholder.
_SAFE = {w.lower() for w in (
    "Farmhouse Handyman Finance Barn Ledger Deer Blind Market Stall Garage Greenhouse Kitchen Workshop Tower Silo Gym Study House Budget "
    "Office Debt Desk Vault Weather Mailbox Homestead Mailbox Snapshot "
    "CSV OFX PDF API HTTP HTTPS NWS SQL HQ JSON CRON UTC OK DB URL ERROR FAILED WARN INFO CRIT").split()}


def _name_sub(m):
    words = re.findall(r"[A-Za-z']+", m.group(0))
    return m.group(0) if all(w.lower() in _SAFE for w in words) else "[name]"


def scrub(text, limit, keep_newlines=False):
    """The only form in which text may be inserted. Never raises on odd input."""
    s = unicodedata.normalize("NFKC", str(text if text is not None else ""))
    s = "".join(c if (c == "\n" and keep_newlines) else
                (" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") or c in "\t\r\n" else c) for c in s)
    s = _BS.sub(" ", s)
    s = _EMAIL.sub("[email]", s)
    s = _URL.sub("[url]", s)
    s = _MASKED.sub("[number]", s)
    s = _GROUP.sub("[number]", s)
    s = _RUN.sub("[number]", s)
    s = _HONORIFIC.sub("[name]", s)
    s = _TITLE_NAME.sub(_name_sub, s)
    s = _CAPS_NAME.sub(_name_sub, s)
    if keep_newlines:
        s = "\n".join(" ".join(line.split()) for line in s.split("\n")).strip("\n")
        s = re.sub(r"\n{3,}", "\n\n", s)
    else:
        s = " ".join(s.split())
    return s[:limit].strip()


_LINK = re.compile(r"[#/](?![/\\])[A-Za-z0-9._~:/?#=&%+\-]{0,199}")


def check_link(link):
    if link is None or link == "":
        return None
    if not isinstance(link, str) or not _LINK.fullmatch(link):
        raise MailboxError("link must start with # or / and contain no host")
    return link


def check_source(source):
    s = str(source if source is not None else "").strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9_.\-]{0,%d}" % (MAX_SOURCE - 1), s):
        raise MailboxError("source must be a short lowercase word")
    return s


def prepare(source, severity, title, body="", link=None):
    """Validate and scrub. Returns (source, severity, title, body, link) or raises MailboxError."""
    if severity not in SEVERITIES:
        raise MailboxError("severity must be info, warn or crit")
    source = check_source(source)
    link = check_link(link)
    title = scrub(title, MAX_TITLE)
    body = scrub(body, MAX_BODY, keep_newlines=True)
    if not title:
        raise MailboxError("title is empty after scrubbing")
    return source, severity, title, body, link


# ---- SQL (INSERT into and SELECT from mailbox, nothing else) ------------------------------------------
def q(value):
    if value is None:
        return "NULL"
    return "'" + str(value).replace("\x00", "").replace("'", "''") + "'"


def build_post_sql(source, severity, title, body, link):
    return (
        "\\set VERBOSITY terse\n\\set ON_ERROR_STOP on\nBEGIN;\n"
        "WITH dup AS (SELECT 1 FROM mailbox WHERE source = {s} AND title = {t} AND read_at IS NULL\n"
        "    AND ts > now() - interval '{h} hours' LIMIT 1),\n"
        "  cnt AS (SELECT count(*) AS n FROM mailbox WHERE source = {s} AND ts > now() - interval '{h} hours'),\n"
        "  ins AS (INSERT INTO mailbox (source, severity, title, body_scrubbed, link)\n"
        "    SELECT {s}, {v}, {t}, {b}, {l}\n"
        "    WHERE NOT EXISTS (SELECT 1 FROM dup) AND (SELECT n FROM cnt) < {cap} RETURNING id)\n"
        "SELECT CASE WHEN EXISTS (SELECT 1 FROM ins) THEN 'result:inserted'\n"
        "  WHEN EXISTS (SELECT 1 FROM dup) THEN 'result:duplicate' ELSE 'result:capped' END;\n"
        "COMMIT;\n"
    ).format(s=q(source), v=q(severity), t=q(title), b=q(body), l=q(link), h=DEDUPE_HOURS, cap=DAILY_CAP)


def docker_psql(sql):
    try:
        p = subprocess.run(
            ["docker", "exec", "-i", "-e", "PW_VAR=CODYHQ_APP_PASSWORD", CONTAINER, "sh", "-c",
             'PGPASSWORD="$(printenv "$PW_VAR")" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 '
             '-h codyhq-postgres -U codyhq_app -d codyhq -f -'],
            input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    except (OSError, subprocess.SubprocessError):         # docker missing or hung: a clean failure, not a traceback
        return 127, ""
    return p.returncode, p.stdout.decode("utf-8", "replace")


def post(source, severity, title, body="", link=None, runner=None):
    """Insert one scrubbed row unless it is a duplicate or the source is capped. Returns 'inserted', 'duplicate' or
    'capped'. Raises MailboxError (code 2 refused, 1 database failure); the message is always safe to print."""
    args = prepare(source, severity, title, body, link)
    rc, out = (runner or docker_psql)(build_post_sql(*args))
    m = re.search(r"^result:(inserted|duplicate|capped)$", out, re.M)
    if rc != 0 or not m:
        raise MailboxError("mailbox insert failed (details suppressed)", 1)
    return m.group(1)


def notify(source, severity, title, body="", link=None, runner=None):
    """For tools that must never break because of the mailbox: returns True if a row was inserted, False otherwise."""
    try:
        return post(source, severity, title, body, link, runner) == "inserted"
    except Exception:
        return False


# ---- CLI ----------------------------------------------------------------------------------------------
def main(argv=None, runner=None):
    ap = argparse.ArgumentParser(prog="mailbox")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("post", help="insert one mailbox row")
    p.add_argument("--source")
    p.add_argument("--severity", choices=SEVERITIES)
    p.add_argument("--title")
    p.add_argument("--body", default="")
    p.add_argument("--link")
    p.add_argument("--test-message", action="store_true", help='post one info row "Mailbox is live" from source farmhouse')
    ap.add_argument("--test-message", dest="top_test", action="store_true", help="same as post --test-message")
    a = ap.parse_args(argv)
    test = a.top_test or (a.cmd == "post" and a.test_message)
    try:
        if test:
            res = post("farmhouse", "info", "Mailbox is live", "Test message from tools/mailbox.py.", None, runner)
        elif a.cmd == "post" and a.source and a.severity and a.title:
            res = post(a.source, a.severity, a.title, a.body, a.link, runner)
        else:
            ap.error("post needs --source, --severity and --title (or use --test-message)")
    except MailboxError as e:
        print(("REFUSED: " if e.code == 2 else "FAILED: ") + str(e), file=sys.stderr)
        return e.code
    print("mailbox: " + res)
    return 0


if __name__ == "__main__":
    sys.exit(main())
