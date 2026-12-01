"""Importer core: parse a bank CSV through a config-driven adapter into normalized rows.

Pure functions plus a small Store interface. No network, no logging of row content.
Everything the CLI prints comes from ImportReport, which holds counts and reason codes only.

Rules enforced here (see docs/PLAN.md section 5 and CLAUDE.md):
- idempotent: dedupe_key = sha256(account | date | normalized description | amount_cents); identical rows
  inside one file get occurrence_idx 1..n; the database unique constraint decides what is new.
- POSTED rows only: pending and declined rows are skipped (counted by reason), never stored.
- unexpected values are quarantined (stored, needs_review = true, reason code), never guessed.
- no account/card numbers stored: columns that look like one are dropped, long digit runs are masked.
"""
import csv
import datetime
import hashlib
import io
import json
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

OWNERS = ("cody", "partner", "joint")
LONG_DIGITS = re.compile(r"\d{12,}")
ACCOUNT_LIKE_VALUE = re.compile(r"^\d{8,}$")
AMOUNT_RE = re.compile(r"^[+-]?(\d{1,3}(,\d{3})+|\d+)(\.\d{1,2})?$")
MAX_DESCRIPTION = 500


class ImporterError(Exception):
    """A refusal. The message is safe to print: it names columns/config, never row content."""


# ---- adapter config ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class Adapter:
    name: str
    columns: dict            # logical name -> header name in the file
    required: tuple          # logical names that must be present in the header
    date_formats: tuple
    amount_sign: int = 1     # 1 = file already uses net-worth sign; -1 = flip (e.g. card charges positive)
    status_column: str = ""  # header name, or "" when the source has no status column
    status_map: dict = field(default_factory=dict)  # lower-cased file value -> posted|pending|declined
    owner_from: str = ""     # logical column whose value maps to the row owner via the local owner map
    ignore_rules: tuple = () # status values outside status_map that are skipped (not quarantined) when matched

    @staticmethod
    def from_config(cfg):
        try:
            a = Adapter(
                name=str(cfg["name"]),
                columns=dict(cfg["columns"]),
                required=tuple(cfg.get("required", ("date", "description", "amount"))),
                date_formats=tuple(cfg["date_formats"]),
                amount_sign=int(cfg.get("amount_sign", 1)),
                status_column=str(cfg.get("status_column", "")),
                status_map={str(k).lower(): str(v) for k, v in dict(cfg.get("status_map", {})).items()},
                owner_from=str(cfg.get("owner_from", "")),
                ignore_rules=tuple(dict(x) for x in cfg.get("ignore_rules", ())),
            )
        except (KeyError, TypeError, ValueError) as e:
            raise ImporterError(f"adapter config invalid: {type(e).__name__}")
        if a.amount_sign not in (1, -1):
            raise ImporterError("adapter config invalid: amount_sign must be 1 or -1")
        for logical in a.required:
            if logical not in a.columns:
                raise ImporterError(f"adapter config invalid: required column {logical!r} not mapped")
        if a.status_column and not a.status_map:
            raise ImporterError("adapter config invalid: status_column set without status_map")
        bad = set(a.status_map.values()) - {"posted", "pending", "declined"}
        if bad:
            raise ImporterError("adapter config invalid: status_map values must be posted|pending|declined")
        if a.owner_from and (a.owner_from not in a.columns or a.owner_from not in a.required):
            raise ImporterError("adapter config invalid: owner_from must be a mapped, required column")
        for rule in a.ignore_rules:
            if (not a.status_column or set(rule) - {"status", "amount_zero", "description_empty", "reason"}
                    or str(rule.get("status", "")) != str(rule.get("status", "")).lower() or not rule.get("status")
                    or not re.match(r"^[a-z_]+$", str(rule.get("reason", "")))):
                raise ImporterError("adapter config invalid: ignore_rules entry")
        return a

    @staticmethod
    def load(path):
        try:
            with open(path, encoding="utf-8") as fh:
                return Adapter.from_config(json.load(fh))
        except (OSError, json.JSONDecodeError):
            raise ImporterError("adapter config unreadable")


# ---- normalization ----------------------------------------------------------------------------------
def collapse_ws(s):
    return " ".join(s.split())


def mask_long_digits(s):
    """Replace 12+ digit runs (card/account/routing-like) with [num]. Returns (text, count)."""
    return LONG_DIGITS.subn("[num]", s)


def clean_text(s):
    """Drop control (Cc) and format (Cf: bidi overrides, zero-width, BOM) characters; tab becomes a space."""
    kept = []
    for ch in s:
        if ch == "\t":
            kept.append(" ")
        elif unicodedata.category(ch) not in ("Cc", "Cf"):
            kept.append(ch)
    return collapse_ws("".join(kept))[:MAX_DESCRIPTION]


def safe_text(s):
    """clean_text plus long digit runs masked: for every free-text value that gets stored."""
    return mask_long_digits(clean_text(s))[0]


def dedupe_description(s):
    return collapse_ws(s).lower()


def merchant_norm(s):
    up = collapse_ws(s).upper()
    up = re.sub(r"[#*]", " ", up)
    up = re.sub(r"\d{4,}", " ", up)
    return collapse_ws(up)


def parse_date(s, formats):
    s = s.strip()
    for fmt in formats:
        try:
            return datetime.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def parse_amount_cents(s):
    """'-12.34', '$1,234.50', '(12.34)' -> integer cents. None if not exactly representable."""
    s = s.strip()
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    s = s.replace("$", "").replace(" ", "")
    if not AMOUNT_RE.match(s):
        return None          # includes malformed thousands groups like "1,2,3" or "12,34": never guess
    try:
        cents = int((Decimal(s.replace(",", "")) * 100).to_integral_exact())
    except InvalidOperation:
        return None
    return -cents if neg else cents


def dedupe_key(account_key, iso_date, description, amount_cents, owner=""):
    """owner is part of the key only for adapters that assign owners per row, so two cardholders'
    identical same-day charges are counted separately (occurrence_idx runs per owner)."""
    raw = f"{account_key}|{iso_date}|{dedupe_description(description)}|{amount_cents}"
    if owner:
        raw += f"|{owner}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def owner_key(s):
    return collapse_ws(clean_text(s)).casefold()


def load_owner_map(path):
    """Flat 'cardholder string: cody|partner|joint' lines (gitignored local file). Errors name line numbers
    only, never the names."""
    try:
        with open(path, encoding="utf-8-sig") as fh:
            lines = fh.read().splitlines()
    except OSError:
        raise ImporterError("owner map file not found or unreadable "
                            "(copy config/owners.example.yaml to config/owners.local.yaml)")
    out = {}
    for n, line in enumerate(lines, 1):
        s = re.sub(r"\s+#.*$", "", line.strip())
        if not s or s.startswith("#"):
            continue
        name, sep, val = s.rpartition(":")
        name, val = name.strip(), val.strip().strip("'\"").lower()
        if len(name) >= 2 and name[0] == name[-1] and name[0] in "'\"":
            name = name[1:-1].strip()
        if not sep or not name or val not in OWNERS:
            raise ImporterError(f"owner map line {n}: expected 'name: cody|partner|joint'")
        k = owner_key(name)
        if k in out:
            raise ImporterError(f"owner map line {n}: duplicate name")
        out[k] = val
    if not out:
        raise ImporterError("owner map is empty")
    return out


def count_balance_breaks(seq):
    """seq: [(amount_cents|None, balance_cents|None)] for posted rows in file order, which must be
    newest-first. Pinned to the one convention verified on the real export: Balance is the balance AFTER
    the row, in the file's own sign (a purchase, positive in the file, raises it). So for each adjacent
    pair, newer balance - older balance == newer amount. Anything else, including an oldest-first file or
    another sign convention, is reported as breaks. A missing or unparseable figure is a break. Returns
    the number of adjacent pairs that do not chain."""
    breaks = 0
    for (a_new, b_new), (_, b_old) in zip(seq, seq[1:]):
        if a_new is None or b_new is None or b_old is None or b_new - b_old != a_new:
            breaks += 1
    return breaks


def quarantine_key(account_key, fields):
    raw = "q|" + account_key + "|" + "\x1f".join(fields)
    return "q-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


# ---- rows and report --------------------------------------------------------------------------------
@dataclass
class Row:
    posted_date: object          # datetime.date or None (quarantine only)
    status: str                  # always 'posted' for stored rows
    amount_cents: int
    raw_description: str
    merchant_norm: str
    kind: str
    owner: str
    source_category: object
    tags: list
    needs_review: bool
    review_reason: object
    dedupe_key: str
    occurrence_idx: int = 0


@dataclass
class ImportReport:
    rows_read: int = 0
    rows_inserted: int = 0
    rows_skipped: int = 0
    rows_quarantined: int = 0
    skipped_reasons: Counter = field(default_factory=Counter)
    quarantine_reasons: Counter = field(default_factory=Counter)
    dropped_columns: int = 0     # columns discarded because they looked like account/card numbers
    masked_values: int = 0       # descriptions that had a 12+ digit run masked
    dry_run: bool = False
    balance_breaks: object = None    # None = adapter has no balance column; else count of unchained pairs

    def invariant_ok(self):
        return (self.rows_read == self.rows_inserted + self.rows_skipped + self.rows_quarantined
                and sum(self.quarantine_reasons.values()) == self.rows_quarantined)

    def lines(self):
        out = [f"rows_read={self.rows_read} inserted={self.rows_inserted} skipped={self.rows_skipped} "
               f"quarantined={self.rows_quarantined}" + ("  (dry run: nothing committed)" if self.dry_run else "")]
        for k, v in sorted(self.skipped_reasons.items()):
            out.append(f"  skipped:{k}={v}")
        for k, v in sorted(self.quarantine_reasons.items()):
            out.append(f"  quarantined:{k}={v}")
        if self.dropped_columns:
            out.append(f"  dropped_columns_looking_like_account_numbers={self.dropped_columns}")
        if self.masked_values:
            out.append(f"  descriptions_with_long_digit_runs_masked={self.masked_values}")
        if self.balance_breaks is not None:
            out.append("  balance_chain: " + ("ok" if self.balance_breaks == 0 else f"{self.balance_breaks} breaks"))
        out.append("  invariant read==inserted+skipped+quarantined: " + ("ok" if self.invariant_ok() else "BROKEN"))
        return out


@dataclass
class ParsedFile:
    rows: list                   # list[Row], occurrence_idx assigned
    skipped: Counter             # reason -> count, from the file itself (pending, declined)
    quarantine_reasons: Counter
    rows_read: int
    dropped_columns: int
    masked_values: int
    file_sha256: str
    balance_breaks: object = None


# ---- parsing ----------------------------------------------------------------------------------------
def parse_file(adapter, data, account_key, owner, owner_map=None):
    if owner not in OWNERS:
        raise ImporterError("owner must be cody|partner|joint")
    if adapter.owner_from and not owner_map:
        raise ImporterError("this adapter assigns owners per row and needs an owner map")
    file_sha = hashlib.sha256(data).hexdigest()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ImporterError("file is not valid UTF-8")
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = [h.strip() for h in next(reader)]
    except StopIteration:
        raise ImporterError("file is empty")
    except csv.Error:
        raise ImporterError("header row is not valid CSV")

    index = {}
    missing = []
    for logical, hdr in adapter.columns.items():
        if hdr in header:
            index[logical] = header.index(hdr)
        elif logical in adapter.required:
            missing.append(logical)
    if missing:
        raise ImporterError("header does not match adapter; missing columns: " + ", ".join(sorted(missing)))
    if len(set(header)) != len(header):
        raise ImporterError("header has duplicate column names")
    status_idx = None
    if adapter.status_column:
        if adapter.status_column not in header:
            raise ImporterError("header does not match adapter; missing status column")
        status_idx = header.index(adapter.status_column)

    try:
        body = list(reader)
    except csv.Error:
        raise ImporterError("file is not valid CSV")
    body = [r for r in body if any(c.strip() for c in r)]

    # Columns we do not use whose every non-empty value is a long digit string: treat as account/card
    # identifiers and drop them. They are never read below; we only record that it happened.
    mapped = set(index.values()) | ({status_idx} if status_idx is not None else set())
    dropped = 0
    for i in range(len(header)):
        if i in mapped:
            continue
        vals = [r[i].strip() for r in body if i < len(r) and r[i].strip()]
        if vals and all(ACCOUNT_LIKE_VALUE.match(v) for v in vals):
            dropped += 1

    skipped, qreasons, masked = Counter(), Counter(), 0
    rows, seen = [], Counter()
    has_balance = "balance" in index
    chain = []                   # (amount, balance) per posted row, in memory only; the balance is never stored

    def col(r, logical):
        i = index.get(logical)
        return r[i] if i is not None and i < len(r) else ""

    for r in body:
        raw_desc_src = col(r, "description")
        raw_desc, n_masked = mask_long_digits(clean_text(raw_desc_src))
        masked += 1 if n_masked else 0
        src_cat = safe_text(col(r, "source_category")) or None
        tags = [t for t in (safe_text(t) for t in re.split(r"[;,]", col(r, "tags"))) if t]
        split = safe_text(col(r, "split"))
        if split:
            tags.append("split:" + split)

        def quarantine(reason, date=None, cents=0):
            qreasons[reason] += 1
            rows.append(Row(date, "posted", cents, raw_desc or "[empty]", merchant_norm(raw_desc), "unknown", owner,
                            src_cat, tags, True, reason, quarantine_key(account_key, [c.strip() for c in r]), 0))

        if len(r) != len(header):
            # Cannot trust column alignment: store only a masked description if we can find one.
            qreasons["ragged_row"] += 1
            rows.append(Row(None, "posted", 0, "[ragged row]", "", "unknown", owner, None, [], True, "ragged_row",
                            quarantine_key(account_key, [c.strip() for c in r]), 0))
            continue

        status = "posted"
        if status_idx is not None:
            status_value = clean_text(r[status_idx]).lower()
            mapped_status = adapter.status_map.get(status_value)
            if mapped_status is None:
                ignored = next((x["reason"] for x in adapter.ignore_rules if x["status"] == status_value
                                and (not x.get("amount_zero") or parse_amount_cents(col(r, "amount")) == 0)
                                and (not x.get("description_empty") or not raw_desc)), None)
                if ignored:
                    skipped[ignored] += 1
                else:
                    quarantine("unknown_status")
                continue
            status = mapped_status
        if status in ("pending", "declined"):
            skipped[status] += 1
            continue
        if has_balance:
            chain.append((parse_amount_cents(col(r, "amount")), parse_amount_cents(col(r, "balance"))))

        d = parse_date(col(r, "date"), adapter.date_formats)
        cents = parse_amount_cents(col(r, "amount"))
        if d is None:
            quarantine("unparseable_date", None, cents * adapter.amount_sign if cents is not None else 0)
            continue
        if cents is None:
            quarantine("unparseable_amount", d, 0)
            continue
        if not raw_desc:
            quarantine("empty_description", d, cents * adapter.amount_sign)
            continue
        cents *= adapter.amount_sign
        row_owner = owner
        if adapter.owner_from:
            row_owner = owner_map.get(owner_key(col(r, adapter.owner_from)))
            if row_owner is None:                      # never stored or printed: only the reason code
                quarantine("unmapped_cardholder", d, cents)
                continue
        key = dedupe_key(account_key, d.isoformat(), raw_desc, cents, row_owner if adapter.owner_from else "")
        seen[key] += 1
        rows.append(Row(d, "posted", cents, raw_desc, merchant_norm(raw_desc), "unknown", row_owner, src_cat, tags,
                        False, None, key, seen[key]))

    # Quarantine keys can repeat too (identical bad rows): number them like any other key.
    qseen = Counter()
    for row in rows:
        if row.needs_review and row.occurrence_idx == 0:
            qseen[row.dedupe_key] += 1
            row.occurrence_idx = qseen[row.dedupe_key]

    return ParsedFile(rows, skipped, qreasons, len(body), dropped, masked, file_sha,
                      count_balance_breaks(chain) if has_balance else None)


# ---- store interface --------------------------------------------------------------------------------
class MemoryStore:
    """In-memory stand-in with the same unique constraint as the database. Used by offline tests and
    by `--db none` dry parses."""

    def __init__(self):
        self.rows = {}   # (account_key, dedupe_key, occurrence_idx) -> Row
        self.imports = []

    def account_key(self, fallback):
        return fallback

    def commit(self, account_key, parsed, filename, adapter_name, dry_run):
        """Returns (inserted, quarantined, conflicts, new_quarantine_reasons): only rows that were
        actually new are counted; a row already stored is a conflict whatever its kind."""
        new = []
        seen = set()
        for row in parsed.rows:
            k = (account_key, row.dedupe_key, row.occurrence_idx)
            if k not in self.rows and k not in seen:
                seen.add(k)
                new.append((k, row))
        inserted = sum(1 for _, r in new if not r.needs_review)
        qreasons = Counter(r.review_reason for _, r in new if r.needs_review)
        conflicts = len(parsed.rows) - len(new)
        if not dry_run:
            for k, r in new:
                self.rows[k] = r
            self.imports.append((account_key, parsed.file_sha256, adapter_name))
        return inserted, sum(qreasons.values()), conflicts, qreasons


def run_import(adapter, data, account_key, owner, store, filename="import.csv", dry_run=False, owner_map=None):
    # Keys are built from the stable accounts.id when the store has one, never from the display name,
    # so renaming an account cannot change dedupe keys and duplicate rows on re-import.
    account_key = store.account_key(account_key)
    parsed = parse_file(adapter, data, account_key, owner, owner_map)
    return commit_parsed(parsed, adapter.name, account_key, store, filename, dry_run)


def commit_parsed(parsed, adapter_name, account_key, store, filename, dry_run):
    """Store a ParsedFile and build the counts-only report. Shared by the CSV and statement importers."""
    inserted, quarantined, conflicts, new_q = store.commit(account_key, parsed, filename, adapter_name, dry_run)
    rep = ImportReport(dry_run=dry_run)
    rep.rows_read = parsed.rows_read
    rep.rows_inserted = inserted
    rep.rows_quarantined = quarantined
    rep.skipped_reasons = Counter(parsed.skipped)
    if conflicts:
        rep.skipped_reasons["already_imported"] += conflicts
    rep.rows_skipped = sum(rep.skipped_reasons.values())
    rep.quarantine_reasons = Counter(new_q)      # newly quarantined rows only, not re-seen ones
    rep.dropped_columns = parsed.dropped_columns
    rep.masked_values = parsed.masked_values
    rep.balance_breaks = parsed.balance_breaks
    return rep
