#!/usr/bin/env python3
"""Bills and payment confirmations from Cody's Gmail into the HQ `bills` table.   python3 -I -B tools/bills_mail.py

Spec and write exception: docs/BILLS.md. In short:
- READS Gmail with the gmail.readonly scope only, for the senders in config/billers.json, newest N days (default 3).
- WRITES only `bills` rows, as codyhq_app: INSERT ... ON CONFLICT (gmail_message_id) DO NOTHING, then links a bill to
  the same biller's payment that covered it (UPDATE bills.paid_by). Nothing else in the database is touched; nothing is
  ever paid, scheduled, sent, labelled, archived or deleted in Gmail.
- Stores no email text: biller slug, kind, cents, dates and the Gmail message id only.
- An email is used only if Gmail's own Authentication-Results says it really came from the sender's domain (DMARC pass,
  or DKIM pass for that domain). Look-alike or spoofed mail is counted and skipped, never stored.
- The only network calls are to oauth2.googleapis.com and gmail.googleapis.com. The OAuth client and refresh token live in
  /opt/codyhq/secrets/gmail.env (mode 600, owned by the user running this); they are never printed or logged.

Usage:
  bills_mail.py                    import the last 3 days (the cron line)
  bills_mail.py --days 60          one-time backfill
  bills_mail.py --dry-run          parse and print what WOULD be stored; no database writes, no mailbox row
  bills_mail.py --auth             one-time consent in a browser; writes GMAIL_REFRESH_TOKEN into the secrets file
Exit: 0 ok, 1 Gmail or database failure, 2 refused (config, secrets file, arguments).
"""
import argparse
import base64
import datetime
import email.utils
import hashlib
import html
import http.server
import importlib.util
import json
import os
import re
import secrets as pysecrets
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONTAINER = "codyhq-postgres"
DEFAULT_CONFIG = os.path.join(ROOT, "config", "billers.json")
GMAIL_ENV = "/opt/codyhq/secrets/gmail.env"
TOKEN_URL = "https://oauth2.googleapis.com/token"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
USER_AGENT = "codyhq-bills/1"
TIMEOUT = 30
MAX_DAYS = 120
MAX_MESSAGES = 500
MAX_CENTS = 10_000_000          # $100,000: anything bigger is kept but flagged, not trusted
AUTH_PORT = 8765
MSG_ID = re.compile(r"^[0-9a-f]{8,32}$")
SLUG = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
FIELDS = ("amount", "minimum", "due", "date")
MONTHS = {m.lower(): i for i, m in enumerate(
    ("January February March April May June July August September October November December").split(), 1)}


class BillsError(Exception):
    """Safe to print: never contains email content, tokens or amounts. code is the CLI exit status."""

    def __init__(self, msg, code=1):
        Exception.__init__(self, msg)
        self.code = code


# ---- config (pure) ------------------------------------------------------------------------------------
def load_rules(path=DEFAULT_CONFIG):
    try:
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        rules = []
        for r in raw["rules"]:
            if not SLUG.match(r["biller"]) or r["kind"] not in ("bill", "payment"):
                raise ValueError
            sender = r["sender"]["user"].strip().lower() + "@" + r["sender"]["domain"].strip().lower()
            rule = {"biller": r["biller"], "kind": r["kind"], "from": sender,
                    "subject": re.compile(r["subject"]), "require": re.compile(r["require"]) if r.get("require") else None,
                    "review_reason": (r.get("review_reason") or "")[:120] or None}
            if not re.fullmatch(r"[a-z0-9._\-]+@[a-z0-9\-]+(\.[a-z0-9\-]+)+", rule["from"]):
                raise ValueError
            for f in FIELDS:
                rule[f] = re.compile(r[f]) if r.get(f) else None
            rules.append(rule)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, re.error):
        raise BillsError("config/billers.json is missing or invalid", 2)
    if not rules:
        raise BillsError("config/billers.json has no rules", 2)
    return rules


def senders(rules):
    return sorted({r["from"] for r in rules})


# ---- message parsing (pure) ---------------------------------------------------------------------------
def header(msg, name):
    for h in msg.get("payload", {}).get("headers", []) or []:
        if str(h.get("name", "")).lower() == name.lower():
            return str(h.get("value", ""))
    return ""


def headers(msg, name):
    return [str(h.get("value", "")) for h in msg.get("payload", {}).get("headers", []) or []
            if str(h.get("name", "")).lower() == name.lower()]


def _b64(data):
    try:
        return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
    except (ValueError, TypeError):
        return ""


def _strip_html(s):
    s = re.sub(r"(?is)<(style|script|head)\b.*?</\1\s*>", " ", s)
    s = re.sub(r"(?s)<[^>]*>", " ", s)
    return html.unescape(s)


def body_text(msg):
    """Plain and HTML parts, tags stripped, pipes and whitespace collapsed. Kept in memory only, never stored."""
    plain, rich, stack = [], [], [msg.get("payload", {})]
    while stack:
        part = stack.pop(0)
        stack.extend(part.get("parts", []) or [])
        data = (part.get("body") or {}).get("data")
        if not data:
            continue
        mime = str(part.get("mimeType", "")).lower()
        if mime == "text/plain":
            plain.append(_b64(data))
        elif mime == "text/html":
            rich.append(_strip_html(_b64(data)))
    text = " \n ".join(plain + rich)
    return " ".join(text.replace("|", " ").replace(" ", " ").split())


def sender_address(msg):
    return email.utils.parseaddr(header(msg, "From"))[1].strip().lower()


def _org(domain):
    return ".".join(domain.lower().strip(".").split(".")[-2:])


def authenticated(msg, addr):
    """True only if Gmail's own Authentication-Results vouches for the sender's domain.
    Gmail prepends its header, so only the topmost one is trusted; any later copy came from the sender."""
    org = _org(addr.rsplit("@", 1)[-1])
    ars = headers(msg, "Authentication-Results")
    if not ars or not ars[0].strip().lower().startswith("mx.google.com;"):
        return False
    low = ars[0].lower()
    m = re.search(r"dmarc=pass\b[^;]*header\.from=([a-z0-9.\-]+)", low)
    if m and _org(m.group(1)) == org:
        return True
    for d in re.findall(r"dkim=pass\b[^;]*?header\.(?:i=@|d=)([a-z0-9.\-]+)", low):
        if _org(d) == org:
            return True
    return False


def email_date(msg):
    d = header(msg, "Date")
    try:
        dt = email.utils.parsedate_to_datetime(d)
        if dt is not None:
            return dt.date()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return datetime.datetime.fromtimestamp(int(msg["internalDate"]) / 1000, datetime.timezone.utc).date()
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def parse_cents(s):
    try:
        v = s.replace(",", "")
        whole, _, frac = v.partition(".")
        if not whole.isdigit() or (frac and not (frac.isdigit() and len(frac) == 2)):
            return None
        return int(whole) * 100 + (int(frac) if frac else 0)
    except (AttributeError, ValueError):
        return None


def parse_date(s, ref):
    """'December 01, 2026', 'December 1st, 2026', 'Dec. 1 2026', '10/26/2026', '29-Nov-2026', or 'November 17' (year
    from ref, rolled into next year when that lands more than 60 days before the email)."""
    if not s:
        return None
    s = s.strip()
    try:
        m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
        if m:
            return datetime.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        m = re.fullmatch(r"(\d{1,2})-([A-Za-z]{3})-(\d{4})", s)
        if m:
            month = next((v for k, v in MONTHS.items() if k.startswith(m.group(2).lower())), None)
            return datetime.date(int(m.group(3)), month, int(m.group(1))) if month else None
        m = re.fullmatch(r"([A-Za-z]+)\.? (\d{1,2})(?:st|nd|rd|th)?(?:,? (\d{4}))?", s)
        if not m:
            return None
        name = m.group(1).lower()
        month = MONTHS.get(name) or next((v for k, v in MONTHS.items() if len(name) >= 3 and k.startswith(name)), None)
        if not month:
            return None
        if m.group(3):
            return datetime.date(int(m.group(3)), month, int(m.group(2)))
        if ref is None:
            return None
        d = datetime.date(ref.year, month, int(m.group(2)))
        return d.replace(year=ref.year + 1) if d < ref - datetime.timedelta(days=60) else d
    except ValueError:
        return None


def match_rule(msg, rules, text=None):
    addr, subject = sender_address(msg), header(msg, "Subject")
    for r in rules:
        if addr != r["from"] or not r["subject"].search(subject):
            continue
        if r["require"] is not None:
            text = body_text(msg) if text is None else text
            if not r["require"].search(text):
                continue
        return r
    return None


def _grab(rx, text):
    if rx is None:
        return None
    m = rx.search(text)
    return m.group(1) if m else None


def extract(msg, rules):
    """One Gmail message (format=full) -> a row dict, or (None, reason) where reason is 'ignored' or 'unverified'."""
    mid = str(msg.get("id", ""))
    if not MSG_ID.match(mid):
        return None, "ignored"
    rule = match_rule(msg, rules)
    if rule is None:
        return None, "ignored"
    if not authenticated(msg, rule["from"]):
        return None, "unverified"
    sent = email_date(msg)
    if sent is None:
        return None, "ignored"
    text = body_text(msg)
    reasons = []
    amount = parse_cents(_grab(rule["amount"], text) or "")
    minimum = parse_cents(_grab(rule["minimum"], text) or "") if rule["kind"] == "bill" else None
    due = parse_date(_grab(rule["due"], text), sent) if rule["kind"] == "bill" else None
    event = parse_date(_grab(rule["date"], text), sent) or sent
    if rule["review_reason"]:
        reasons.append(rule["review_reason"])
    elif amount is None:
        reasons.append("amount not found in the email")
    if amount is not None and amount > MAX_CENTS:
        reasons.append("amount looks too large; check it")
    if rule["kind"] == "bill" and due is None and not rule["review_reason"]:
        reasons.append("due date not found in the email")
    if minimum is not None and amount is not None and minimum > amount:
        reasons.append("minimum is larger than the balance")
    if abs((event - sent).days) > 45:
        reasons.append("date in the email is far from when it was sent")
        event = sent
    return {"gmail_message_id": mid, "biller": rule["biller"], "kind": rule["kind"], "amount_cents": amount,
            "minimum_cents": minimum, "due_date": due, "event_date": event,
            "needs_review": bool(reasons), "review_reason": "; ".join(reasons)[:120] or None}, None


# ---- SQL (INSERT into bills, UPDATE bills.paid_by, SELECT; nothing else) ------------------------------
def q(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, datetime.date):
        return "'" + value.isoformat() + "'::date"
    return "'" + str(value).replace("\x00", "").replace("'", "''") + "'"


COLS = ("gmail_message_id", "biller", "kind", "amount_cents", "minimum_cents", "due_date", "event_date",
        "needs_review", "review_reason")

# A bill is linked to the first payment from the same biller made on or after the bill email and no later than 10 days
# past the due date, that is at least the minimum due (or the balance when there is no minimum). The snapshot tells
# "paid" from "minimum paid" by comparing the two amounts. One payment never marks two bills paid: payments already
# used are excluded, and within one statement each payment goes to the oldest bill only (the next bill takes its own
# payment on a later run). A wrong link is fixed by UPDATE of paid_by; nothing is lost.
LINK_SQL = (
    "WITH m AS (SELECT b.id AS bill_id,\n"
    "    (SELECT p.id FROM bills p WHERE p.kind = 'payment' AND p.biller = b.biller AND p.amount_cents IS NOT NULL\n"
    "       AND NOT p.needs_review AND p.event_date >= b.event_date\n"
    "       AND p.event_date <= COALESCE(b.due_date, b.event_date + 45) + 10\n"
    "       AND p.amount_cents >= COALESCE(b.minimum_cents, b.amount_cents)\n"
    "       AND NOT EXISTS (SELECT 1 FROM bills x WHERE x.paid_by = p.id)\n"
    "     ORDER BY p.event_date, p.id LIMIT 1) AS pay_id\n"
    "  FROM bills b WHERE b.kind = 'bill' AND b.paid_by IS NULL AND b.amount_cents > 0),\n"
    "  pick AS (SELECT DISTINCT ON (m.pay_id) m.bill_id, m.pay_id FROM m JOIN bills mb ON mb.id = m.bill_id\n"
    "    WHERE m.pay_id IS NOT NULL ORDER BY m.pay_id, mb.event_date, mb.id),\n"
    "  upd AS (UPDATE bills SET paid_by = pick.pay_id FROM pick WHERE bills.id = pick.bill_id\n"
    "    RETURNING bills.id)\n"
    "SELECT 'result:linked:' || count(*) FROM upd;\n")


def build_sql(rows):
    out = ["\\set VERBOSITY terse", "\\set ON_ERROR_STOP on", "BEGIN;"]
    if rows:
        values = ",\n  ".join("(" + ", ".join(q(r[c]) for c in COLS) + ")" for r in rows)
        out.append("WITH ins AS (INSERT INTO bills (" + ", ".join(COLS) + ") VALUES\n  " + values +
                   "\n  ON CONFLICT (gmail_message_id) DO NOTHING RETURNING id)\n"
                   "SELECT 'result:inserted:' || count(*) FROM ins;")
    else:
        out.append("SELECT 'result:inserted:0';")
    out.append(LINK_SQL.rstrip())
    out.append("COMMIT;")
    return "\n".join(out) + "\n"


def docker_psql(sql):
    try:
        p = subprocess.run(
            ["docker", "exec", "-i", "-e", "PW_VAR=CODYHQ_APP_PASSWORD", CONTAINER, "sh", "-c",
             'PGPASSWORD="$(printenv "$PW_VAR")" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 '
             '-h codyhq-postgres -U codyhq_app -d codyhq -f -'],
            input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return p.returncode, p.stdout.decode("utf-8", "replace")


def store(rows, runner=None):
    rc, out = (runner or docker_psql)(build_sql(rows))
    ins = re.search(r"^result:inserted:(\d+)$", out, re.M)
    lnk = re.search(r"^result:linked:(\d+)$", out, re.M)
    if rc != 0 or not ins or not lnk:
        raise BillsError("database write failed (details suppressed)", 1)
    return int(ins.group(1)), int(lnk.group(1))


# ---- secrets file -------------------------------------------------------------------------------------
def read_secrets(path):
    try:
        st = os.stat(path)
    except OSError:
        raise BillsError(f"secrets file not found: {path} (see docs/BILLS.md, setup)", 2)
    if os.name == "posix" and (st.st_mode & 0o077 or st.st_uid != os.getuid()):
        raise BillsError(f"refusing {path}: it must be mode 600 and owned by the user running this", 2)
    vals = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    vals[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        raise BillsError(f"cannot read {path}", 2)
    for k in ("GMAIL_CLIENT_ID", "GMAIL_CLIENT_SECRET"):
        if not vals.get(k):
            raise BillsError(f"{k} is missing from the secrets file", 2)
    return vals


def write_refresh_token(path, token):
    """Rewrite the secrets file with GMAIL_REFRESH_TOKEN set, atomically, mode 600. Other lines are kept as they are."""
    with open(path, encoding="utf-8") as fh:
        lines = [ln for ln in fh.read().splitlines() if not ln.strip().startswith("GMAIL_REFRESH_TOKEN=")]
    lines.append("GMAIL_REFRESH_TOKEN=" + token)
    fd, tmp = tempfile.mkstemp(prefix=".gmail-", dir=os.path.dirname(path))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ---- Gmail (network) ----------------------------------------------------------------------------------
SAFE_WORD = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")


def _error_words(e):
    """Only error.status and error.errors[0].reason from a Google error body, each kept only if it is a plain word.
    Message text and every other field are dropped on purpose: they can echo request or account details."""
    try:
        err = json.loads(e.read().decode("utf-8")).get("error")
        words = [err.get("status"), (err.get("errors") or [{}])[0].get("reason")]
    except (OSError, ValueError, AttributeError, IndexError, TypeError):
        return []
    return [w for w in words if isinstance(w, str) and SAFE_WORD.match(w)]


def _http(url, data=None, token=None, step="request"):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data else None,
                                 headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        words = _error_words(e)
        err = BillsError("Google request failed at %s (%s)" % (step, ", ".join([f"HTTP {e.code}"] + words)), 1)
        err.http_status = e.code
        err.reasons = tuple(words)
        raise err
    except (urllib.error.URLError, socket.timeout, OSError, ValueError):
        raise BillsError(f"Google request failed at {step} (network or bad response)", 1)


def access_token(sec):
    if not sec.get("GMAIL_REFRESH_TOKEN"):
        raise BillsError("no GMAIL_REFRESH_TOKEN yet: run tools/bills_mail.py --auth once", 2)
    try:
        r = _http(TOKEN_URL, {"client_id": sec["GMAIL_CLIENT_ID"], "client_secret": sec["GMAIL_CLIENT_SECRET"],
                              "refresh_token": sec["GMAIL_REFRESH_TOKEN"], "grant_type": "refresh_token"}, step="token")
    except BillsError as e:
        if getattr(e, "http_status", None) in (400, 401):
            raise BillsError("Google refused the refresh token: run tools/bills_mail.py --auth again", 1)
        raise
    if SCOPE not in str(r.get("scope", "")).split() or not r.get("access_token"):
        raise BillsError("token does not have the gmail.readonly scope", 2)
    return r["access_token"]


# Gmail limits how fast one user's messages can be read. Reads are paced, and a rate-limit answer (HTTP 429, or 403
# with a rate-limit reason) is retried after a growing wait. Any other error still fails the run at once.
READ_PAUSE = 0.2
RATE_REASONS = {"rateLimitExceeded", "userRateLimitExceeded", "RESOURCE_EXHAUSTED"}
RETRY_WAITS = (2, 4, 8, 16, 32)
_sleep = time.sleep


def _rate_limited(e):
    return getattr(e, "http_status", None) == 429 or (
        getattr(e, "http_status", None) == 403 and bool(RATE_REASONS & set(getattr(e, "reasons", ()))))


def _get(url, tok, step):
    for wait in RETRY_WAITS + (None,):
        try:
            return _http(url, token=tok, step=step)
        except BillsError as e:
            if wait is None or not _rate_limited(e):
                raise
            _sleep(wait)


def gmail_query(rules, days):
    return "from:(" + " OR ".join(senders(rules)) + f") newer_than:{days}d"


def fetch(rules, days, sec):
    tok = access_token(sec)
    ids, page = [], None
    while len(ids) < MAX_MESSAGES:
        params = {"q": gmail_query(rules, days), "maxResults": 100, "includeSpamTrash": "false"}
        if page:
            params["pageToken"] = page
        r = _get(GMAIL + "/messages?" + urllib.parse.urlencode(params), tok, "gmail list")
        ids += [m["id"] for m in r.get("messages", []) if MSG_ID.match(str(m.get("id", "")))]
        page = r.get("nextPageToken")
        if not page:
            break
    msgs = []
    for i, mid in enumerate(ids[:MAX_MESSAGES]):
        if i:
            _sleep(READ_PAUSE)
        msgs.append(_get(f"{GMAIL}/messages/{mid}?format=full", tok, "gmail read"))
    return msgs


# ---- one-time consent (--auth) ------------------------------------------------------------------------
def auth(secrets_path, port=AUTH_PORT):
    """Loopback OAuth with PKCE. The VPS has no browser: forward the port first (docs/BILLS.md), then open the URL."""
    sec = read_secrets(secrets_path)
    verifier = pysecrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(24)
    redirect = f"http://127.0.0.1:{port}/"
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": sec["GMAIL_CLIENT_ID"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    got = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            ok = qs.get("state", [""])[0] == state and "code" in qs
            if ok:
                got["code"] = qs["code"][0]
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab." if ok else b"That did not work. Run --auth again.")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
    srv.timeout = 300
    print("Open this URL in the browser on the machine that forwards port %d, and allow read-only Gmail access:\n\n%s\n"
          % (port, url))
    srv.handle_request()
    srv.server_close()
    if "code" not in got:
        raise BillsError("no consent received (wrong state, denied, or timed out after 5 minutes)", 1)
    r = _http(TOKEN_URL, {"client_id": sec["GMAIL_CLIENT_ID"], "client_secret": sec["GMAIL_CLIENT_SECRET"],
                          "code": got["code"], "code_verifier": verifier, "grant_type": "authorization_code",
                          "redirect_uri": redirect}, step="token")
    if not r.get("refresh_token") or SCOPE not in str(r.get("scope", "")).split():
        raise BillsError("Google returned no read-only refresh token; run --auth again", 1)
    write_refresh_token(secrets_path, r["refresh_token"])
    print("Saved GMAIL_REFRESH_TOKEN to " + secrets_path + " (mode 600). The token was not printed.")


# ---- run ----------------------------------------------------------------------------------------------
def run(days, dry_run=False, rules=None, fetcher=None, runner=None, secrets_path=GMAIL_ENV):
    rules = rules or load_rules()
    msgs = (fetcher or (lambda: fetch(rules, days, read_secrets(secrets_path))))()
    rows, counts, seen = [], {"fetched": len(msgs), "ignored": 0, "unverified": 0}, set()
    for msg in msgs:
        row, why = extract(msg, rules)
        if row is None:
            counts[why] += 1
        elif row["gmail_message_id"] not in seen:
            seen.add(row["gmail_message_id"])
            rows.append(row)
    counts["matched"] = len(rows)
    counts["review"] = sum(r["needs_review"] for r in rows)
    counts["bills"] = sum(r["kind"] == "bill" for r in rows)
    counts["payments"] = sum(r["kind"] == "payment" for r in rows)
    if dry_run:
        counts["inserted"] = counts["linked"] = 0
    else:
        counts["inserted"], counts["linked"] = store(rows, runner)
    return rows, counts


def _notify(severity, title, body=""):
    """Best-effort Farmhouse mailbox row (tools/mailbox.py). Never raises and never changes this tool's result."""
    try:
        spec = importlib.util.spec_from_file_location("codyhq_mailbox", os.path.join(HERE, "mailbox.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.notify("bills", severity, title, body, "#ledgerSection")
    except Exception:
        pass


def _money(c):
    return "-" if c is None else f"${c // 100:,}.{c % 100:02d}"


def main(argv=None, notify=None, fetcher=None, runner=None):
    """notify is off unless the caller passes one: only the command line (below) wires in the real mailbox."""
    def note(*args):
        try:
            if notify:
                notify(*args)
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="bills_mail")
    ap.add_argument("--days", type=int, default=3, help=f"how far back to read (1..{MAX_DAYS}); 60 for the backfill")
    ap.add_argument("--dry-run", action="store_true", help="print what would be stored; write nothing")
    ap.add_argument("--auth", action="store_true", help="one-time read-only Gmail consent")
    ap.add_argument("--config", default=DEFAULT_CONFIG)
    ap.add_argument("--secrets", default=GMAIL_ENV)
    a = ap.parse_args(argv)
    try:
        if a.auth:
            auth(a.secrets)
            return 0
        if not 1 <= a.days <= MAX_DAYS:
            raise BillsError(f"--days must be 1..{MAX_DAYS}", 2)
        rows, c = run(a.days, a.dry_run, load_rules(a.config), fetcher, runner, a.secrets)
    except BillsError as e:
        print(("REFUSED: " if e.code == 2 else "FAILED: ") + str(e), file=sys.stderr)
        if not a.dry_run and not a.auth:
            note("warn", "Bills mail import " + ("refused to run" if e.code == 2 else "failed"),
                 "Bills and payments from email may be missing. Run tools/bills_mail.py --dry-run to see why.")
        return e.code
    except Exception:
        if not a.dry_run and not a.auth:
            note("warn", "Bills mail import failed",
                 "Bills and payments from email may be missing. Run tools/bills_mail.py --dry-run to see why.")
        raise
    if a.dry_run:
        for r in rows:
            print(f"{r['event_date']}  {r['biller']:<20} {r['kind']:<8} {_money(r['amount_cents']):>12}"
                  f"  min {_money(r['minimum_cents'])}  due {r['due_date'] or '-'}"
                  + (f"  REVIEW: {r['review_reason']}" if r["needs_review"] else ""))
    print("bills: " + " ".join(f"{k}={c[k]}" for k in ("fetched", "matched", "bills", "payments", "review",
                                                         "unverified", "ignored", "inserted", "linked"))
          + (" (dry run, nothing written)" if a.dry_run else ""))
    if c["unverified"] and not a.dry_run:
        note("warn", "Bills mail: skipped email that failed sender checks",
             "One or more emails looked like they came from a biller but Gmail could not verify the sender. "
             "They were not stored. Treat them as possible phishing.")
    if c["inserted"]:
        body = f"{c['inserted']} new bill or payment emails stored; {c['linked']} bills matched to a payment."
        if c["review"]:
            body += f" {c['review']} need a look on the Finance barn."
        note("info", "New bills and payments from email", body)
    return 0


if __name__ == "__main__":
    sys.exit(main(notify=_notify))
