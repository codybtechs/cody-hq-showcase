"""Example Bank statement importer: text from `pdftotext -layout` -> ledger rows, behind a hard gate.

The text lives in memory only (subprocess stdout); nothing here writes it anywhere. Output is counts and
reason codes only: no description, amount, date, account title or account number is ever printed.

The whole file is refused (no database writes) unless every line is accounted for and, per account
block, the parsed rows reproduce the statement's own summary:
  sum(credit rows) == Credits (+)
  sum(debit rows)  == Debits (-)   or   Debits (-) + Total Fees (-)     (fees listed among the debits)
  Beginning + Credits - Debits - Fees == Ending
Statements are posted-only by nature. Rows go through the same dedupe/occurrence_idx/ON CONFLICT store
as the CSV importer.
"""
import datetime
import hashlib
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field

from importer.core import (ImporterError, ImportReport, MemoryStore, ParsedFile, Row, clean_text, collapse_ws,
                           commit_parsed, dedupe_key, mask_long_digits, merchant_norm, parse_amount_cents)

ACCOUNT_RE = re.compile(r"^\s*(?P<title>\S.*?)\s{2,}Account:\s*(?P<token>\S+)\s*$")
PERIOD_RE = re.compile(r"^\s*(\d{2}/\d{2}/\d{2})\s+to\s+(\d{2}/\d{2}/\d{2})\b")
DATE_LEAD = re.compile(r"^\s*\d{2}/\d{2}\b")
ROW_RE = re.compile(r"^\s*(\d{2})/(\d{2})\s+(\S.*)$")
AMOUNT = r"\(?-?\$?[\d,]+\.\d{2}\)?"
AMT_TAIL = re.compile(r"^(?:(?P<desc>.*?)\s+)?(?P<amt>" + AMOUNT + r")$")
CARD_TAIL = re.compile(r"\bX{4,}\d{2,6}\b")
SUMMARY = (("beginning", r"Beginning Balance"), ("credits", r"Credits \(\+\)"), ("debits", r"Debits \(-\)"),
           ("fees", r"Total Fees \(-\)"), ("ending", r"Ending Balance"))
SUMMARY_RE = [(k, re.compile(lbl + r"\s+(" + AMOUNT + r")")) for k, lbl in SUMMARY]


@dataclass
class Block:
    title: str
    token: str                    # account-number text: in-memory grouping key only, never stored/printed
    account: object = None        # "Institution/Name" from config, or None when the title is unmapped
    summary: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)    # (date, description, signed cents)
    masked: int = 0
    period: object = None         # (start, end) dates of the statement period for this block


def extract_text(path):
    """pdftotext -layout <pdf> -  : stdout only, never a temp file."""
    try:
        p = subprocess.run(["pdftotext", "-layout", path, "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError:
        raise ImporterError("pdftotext is not available")
    if p.returncode != 0:
        raise ImporterError("pdftotext could not read the file")
    return p.stdout.decode("utf-8", "replace")


def collapse_duplicate_phrase(tokens):
    """Remove the second copy of an exactly repeated run of 2+ tokens (longest first)."""
    tokens = list(tokens)
    changed = True
    while changed:
        changed = False
        n = len(tokens)
        for k in range(n // 2, 1, -1):
            for i in range(0, n - 2 * k + 1):
                if tokens[i:i + k] == tokens[i + k:i + 2 * k]:
                    del tokens[i + k:i + 2 * k]
                    changed = True
                    break
            if changed:
                break
    return tokens


def normalize_description(raw):
    s = CARD_TAIL.sub(" ", raw)
    s = " ".join(collapse_duplicate_phrase(collapse_ws(s).split()))
    return mask_long_digits(clean_text(s))


def _date(s):
    try:
        return datetime.datetime.strptime(s, "%m/%d/%y").date()
    except ValueError:
        return None


def _resolve(month, day, period):
    start, end = period
    for year in sorted({start.year, end.year}):
        try:
            d = datetime.date(year, month, day)
        except ValueError:
            continue
        if start <= d <= end:
            return d
    return None


def parse_statement(text, title_map):
    """Returns (blocks, unparsed Counter, unmapped_titles int). Pure; no I/O."""
    titles = {collapse_ws(k): v for k, v in title_map.items()}
    blocks, unparsed = {}, Counter()
    unmapped = 0
    cur, sign, in_balance, period, pending = None, None, False, None, None

    def finish(month, day, text_):
        m = AMT_TAIL.match(text_.strip())
        if not m:
            return False
        d = _resolve(month, day, period) if period else None
        cents = parse_amount_cents(m.group("amt"))
        desc, masked = normalize_description(m.group("desc") or "")
        if cur is None or sign is None or d is None or cents is None or not desc:
            unparsed["unparseable_row"] += 1
            return True
        cur.masked += 1 if masked else 0
        cur.rows.append((d, desc, sign * cents))
        return True

    for line in text.splitlines():
        if not line.strip():
            continue
        kind = ("balance" if "Balance Activity" in line else "credit" if "Activity (+)" in line
                else "debit" if "Activity (-)" in line else None)
        m = ACCOUNT_RE.match(line)
        if kind or m:
            if pending:
                unparsed["unparseable_row"] += 1
                pending = None
            token = m.group("token") if m else None
            if kind:
                if token is not None:
                    cur = blocks.get(token)
                    if cur is None:
                        unparsed["section_without_account_block"] += 1
                sign = {"credit": 1, "debit": -1, "balance": None}[kind]
                in_balance = kind == "balance"
            else:
                title = collapse_ws(m.group("title"))
                if token not in blocks:
                    account = titles.get(title)
                    unmapped += 1 if account is None else 0
                    blocks[token] = Block(title, token, account, period=period)
                cur, sign, in_balance = blocks[token], None, False
            continue

        if cur is not None and sign is None and not in_balance:
            for key, rx in SUMMARY_RE:
                sm = rx.search(line)
                if sm and key not in cur.summary:
                    cur.summary[key] = parse_amount_cents(sm.group(1))
        pm = PERIOD_RE.match(line)
        if pm:
            a, b = _date(pm.group(1)), _date(pm.group(2))
            if a is None or b is None or b < a:
                unparsed["bad_period"] += 1
            else:
                period = (a, b)
                if cur is not None:
                    cur.period = period
            continue

        if DATE_LEAD.match(line):
            if pending:
                unparsed["unparseable_row"] += 1
                pending = None
            if in_balance:
                continue
            rm = ROW_RE.match(line)
            if cur is None or sign is None or not rm:
                unparsed["date_line_outside_section" if (cur is None or sign is None) else "unparseable_row"] += 1
                continue
            month, day, rest = int(rm.group(1)), int(rm.group(2)), rm.group(3)
            if not finish(month, day, rest):
                pending = (month, day, rest)
        elif pending:
            month, day, rest = pending
            joined = rest + " " + line.strip()
            if finish(month, day, joined):
                pending = None
            else:
                pending = (month, day, joined)
    if pending:
        unparsed["unparseable_row"] += 1
    return list(blocks.values()), unparsed, unmapped


def gate(block):
    """Returns (failures list of reason codes, fees_in_debits True|False|None). Counts-only reasons."""
    s = block.summary
    if any(s.get(k) is None for k in ("beginning", "credits", "debits", "ending")):
        return ["summary_missing"], None
    fees = s.get("fees") or 0
    credit_sum = sum(c for _, _, c in block.rows if c > 0)
    debit_sum = -sum(c for _, _, c in block.rows if c < 0)
    fails, fees_in = [], None
    if credit_sum != s["credits"]:
        fails.append("credits_sum")
    if debit_sum == s["debits"]:
        fees_in = False
    elif debit_sum == s["debits"] + fees:
        fees_in = True
    else:
        fails.append("debits_sum")
    if s["beginning"] + s["credits"] - s["debits"] - fees != s["ending"]:
        fails.append("balance_equation")
    return fails, fees_in


def parse_and_gate(text, title_map):
    """Parse and reconcile the statement against itself. Returns (blocks, gates) or raises ImporterError
    (counts and reason codes only). No store is involved."""
    blocks, unparsed, unmapped = parse_statement(text, title_map)
    problems = []
    if not blocks:
        problems.append("no_account_blocks=1")
    if unparsed:
        problems.append("unparsed_lines=%d (%s)" % (sum(unparsed.values()),
                                                   ", ".join(f"{k}={v}" for k, v in sorted(unparsed.items()))))
    if unmapped:
        problems.append(f"unmapped_account_titles={unmapped}")
    names = [b.account for b in blocks if b.account]
    if len(names) != len(set(names)):
        problems.append("two_blocks_map_to_one_account=1")
    gates = []
    for i, b in enumerate(blocks, 1):
        fails, fees_in = gate(b)
        gates.append((fails, fees_in))
        if fails:
            problems.append(f"block{i}_gate_failed=" + "+".join(fails))
    if problems:
        raise ImporterError("statement refused, nothing written: " + "; ".join(problems))
    return blocks, gates


def import_statement(text, title_map, store_for, filename="statement.pdf", dry_run=False, default_owner="cody",
                     only=None):
    """store_for(account_name) -> store. Everything is parsed and gated before any store is touched.
    only: "Institution/Name": every block must still pass the gate, but only that block is written; the
    others are reported as skipped_by_filter (counts only)."""
    blocks, gates = parse_and_gate(text, title_map)
    if only is not None and only not in [b.account for b in blocks]:
        raise ImporterError("--only matches no account block in the statement; nothing written")

    chosen = [(b, g) for b, g in zip(blocks, gates) if only is None or b.account == only]
    ctx = {}
    for b, _ in chosen:
        st = store_for(b.account)
        ctx[id(b)] = (st, st.account_key(b.account))      # also resolves the account row before any write
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    out = [f"statement: account_blocks={len(blocks)}"]
    ok = True
    for b, g in zip(blocks, gates):
        if only is not None and b.account != only:
            out.append(f"[{b.account}]")
            out.append(f"  skipped_by_filter: rows={len(b.rows)} (gate ok, nothing written)")
            continue
        st, key = ctx[id(b)]
        fees_in = g[1]
        owner = getattr(st, "owner", None) or default_owner
        seen, rows = Counter(), []
        for d, desc, cents in b.rows:
            k = dedupe_key(key, d.isoformat(), desc, cents)
            seen[k] += 1
            rows.append(Row(d, "posted", cents, desc, merchant_norm(desc), "unknown", owner, None, [], False, None,
                            k, seen[k]))
        parsed = ParsedFile(rows, Counter(), Counter(), len(rows), 0, b.masked, sha, None)
        rep = commit_parsed(parsed, "bank_pdf", key, st, filename, dry_run)
        ok = ok and rep.invariant_ok()
        out.append(f"[{b.account}]")
        out += rep.lines()
        out.append("  gate: credits=ok debits=ok balance=ok fees_in_debits: " + ("yes" if fees_in else "no"))
    return out, ok
