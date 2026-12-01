#!/usr/bin/env python3
"""Export a read-only ledger snapshot for the site:  python3 -I -B tools/export_snapshot.py [--out PATH]

- Runs read-only SELECTs as codyhq_ro inside the codyhq-postgres container (docker exec psql). The password
  is read inside the container from its own env; it never reaches this process, argv or a file.
- Writes web/data/ledger.json atomically (temp file in the same directory, then rename). A failure leaves the
  previous snapshot untouched. The web container only ever reads it (./web is mounted :ro).
- Category grouping comes from config/ledger_view.json and is applied here in Python; SQL only aggregates by
  (account, owner, month, category, kind). The category is categories.name via category_id (M2a categorizer),
  falling back to the bank's source_category. A row is "not spending" when its kind is transfer,
  investment_transfer or debt_payment, or when its kind is still 'unknown' and its bank label is listed in
  exclude_from_spend (so rows nobody has categorized yet behave exactly as before).
- No account numbers exist in the ledger; descriptions additionally have 4+ digit runs replaced by '#'.
  Person names inside free-text descriptions cannot be detected here: that is a known limit.
- Prints counts only. psql stderr is never printed.

Schema 2 (additive over schema 1): months, last_full_month, groups, monthly_all, spend_by_group,
uncategorized_share, owners, top_merchants_90d. Per-account `monthly` keeps its field names; in/out now
exclude the configured transfer-like categories, which are exposed as transfers_cents (absolute volume).

Schema 3 (additive over schema 2): debt_monthly, one entry per month in `months`:
  debt_payment_cents  outflows (negative amounts) of rows whose kind is debt_payment, e.g. card payments,
                      excluding the Loan Payment category;
  loan_payment_cents  outflows of the Loan Payment category, whatever its kind;
  total_cents         their sum.
Also additive, no schema bump: recent[].category (categories.name via category_id, else the bank label;
source_category is kept) and top_merchants_90d names merged through config merchant_aliases.
Nothing else changes: no new SELECT, the totals come from the same (account, owner, month, category, kind)
aggregate. The inflow side of a card payment is never counted, so a payment is counted once.
"""
import argparse
import datetime
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(ROOT, "web", "data", "ledger.json")
DEFAULT_VIEW = os.path.join(ROOT, "config", "ledger_view.json")
CONTAINER = "codyhq-postgres"
SCHEMA = 3
BILL_DAYS = 90         # bills and payments read from email (docs/BILLS.md): this far back, plus any still-open bill
BILL_LIMIT = 60
RECENT_LIMIT = 50
MONTHS = 12
TOP_MERCHANTS = 10
MERCHANT_DAYS = 90
MAX_DESCRIPTION = 120
UNCATEGORIZED = "Uncategorized"
LOAN_CATEGORY = "Loan Payment"
EXCLUDED_KINDS = ("transfer", "investment_transfer", "debt_payment")
OWNERS = ("cody", "partner", "joint")

SQL = """\\set VERBOSITY terse
\\set ON_ERROR_STOP on
BEGIN READ ONLY;
SELECT json_build_object(
  'today', current_date,
  'needs_review', (SELECT count(*) FROM transactions WHERE needs_review),
  'accounts', (SELECT coalesce(json_agg(row_to_json(a) ORDER BY a.id), '[]'::json) FROM (
      SELECT ac.id, ac.institution, ac.name, ac.owner,
        (SELECT count(*) FROM transactions t WHERE t.account_id = ac.id AND NOT t.needs_review) AS rows,
        (SELECT min(t.posted_date) FROM transactions t WHERE t.account_id = ac.id AND NOT t.needs_review) AS min_date,
        (SELECT max(t.posted_date) FROM transactions t WHERE t.account_id = ac.id AND NOT t.needs_review) AS max_date,
        (SELECT max(i.imported_at) FROM imports i WHERE i.account_id = ac.id AND i.status = 'complete') AS last_import
      FROM accounts ac WHERE ac.active) a),
  'cat_monthly', (SELECT coalesce(json_agg(row_to_json(m)), '[]'::json) FROM (
      SELECT t.account_id, t.owner, to_char(date_trunc('month', t.posted_date), 'YYYY-MM') AS month,
        coalesce(c.name, nullif(t.source_category, ''), '(none)') AS category,
        coalesce(nullif(t.source_category, ''), '(none)') AS source_category,
        t.kind AS kind,
        coalesce(sum(t.amount_cents) FILTER (WHERE t.amount_cents > 0), 0) AS pos_cents,
        coalesce(-sum(t.amount_cents) FILTER (WHERE t.amount_cents < 0), 0) AS neg_cents
      FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
      WHERE NOT t.needs_review AND t.status = 'posted'
        AND t.posted_date >= (date_trunc('month', current_date) - interval '11 months')::date
      GROUP BY 1, 2, 3, 4, 5, 6) m),
  'merchants', (SELECT coalesce(json_agg(row_to_json(g)), '[]'::json) FROM (
      SELECT coalesce(nullif(t.merchant_norm, ''), t.raw_description) AS description,
        coalesce(c.name, nullif(t.source_category, ''), '(none)') AS category,
        coalesce(nullif(t.source_category, ''), '(none)') AS source_category,
        t.kind AS kind,
        count(*) AS n, -sum(t.amount_cents) AS total_cents
      FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
      WHERE NOT t.needs_review AND t.status = 'posted' AND t.amount_cents < 0
        AND t.posted_date >= current_date - %d
      GROUP BY 1, 2, 3, 4 ORDER BY total_cents DESC LIMIT 2000) g),
  'recent', (SELECT coalesce(json_agg(row_to_json(r)), '[]'::json) FROM (
      SELECT t.posted_date AS date, t.account_id,
        coalesce(nullif(t.merchant_norm, ''), t.raw_description) AS description,
        t.amount_cents, t.owner, t.source_category, c.name AS category
      FROM transactions t LEFT JOIN categories c ON c.id = t.category_id
      WHERE NOT t.needs_review AND t.posted_date IS NOT NULL
      ORDER BY t.posted_date DESC, t.id DESC LIMIT %d) r),
  'bills', (SELECT coalesce(json_agg(row_to_json(b)), '[]'::json) FROM (
      SELECT b.biller, b.kind, b.amount_cents, b.minimum_cents, b.due_date, b.event_date, b.needs_review,
        p.amount_cents AS paid_cents, p.event_date AS paid_date
      FROM bills b LEFT JOIN bills p ON p.id = b.paid_by
      WHERE b.event_date >= current_date - %d OR (b.kind = 'bill' AND b.paid_by IS NULL AND b.due_date >= current_date - 30)
      ORDER BY coalesce(b.due_date, b.event_date) DESC, b.id DESC LIMIT %d) b)
);
COMMIT;
""" % (MERCHANT_DAYS, RECENT_LIMIT, BILL_DAYS, BILL_LIMIT)


class ExportError(Exception):
    """Safe to print: never contains row content."""


# ---- view config --------------------------------------------------------------------------------------
class View:
    def __init__(self, exclude, groups, aliases=None):
        self._aliases = {str(k).casefold(): str(v) for k, v in (aliases or {}).items()}
        self.exclude = {x.casefold() for x in exclude}
        self.group_order = list(groups)
        if UNCATEGORIZED not in groups:
            self.group_order.append(UNCATEGORIZED)
        self._label_to_group = {}
        for g, labels in groups.items():
            for label in labels:
                self._label_to_group.setdefault(str(label).casefold(), g)

    def excluded(self, category):
        return str(category).casefold() in self.exclude

    def not_spending(self, row):
        """row: a cat_monthly or merchants record. Kind decides once a row is categorized; an 'unknown' kind
        falls back to the bank label list. Older payloads without kind/source_category behave as before."""
        kind = row.get("kind") or "unknown"
        if kind in EXCLUDED_KINDS:
            return True
        return kind == "unknown" and self.excluded(row.get("source_category", row.get("category")))

    def merchant(self, name):
        """Config-driven alias map (applied after scrubbing, case-insensitive): near-duplicate names merge."""
        return self._aliases.get(name.casefold(), name)

    def group(self, category):
        return self._label_to_group.get(str(category).casefold(), UNCATEGORIZED)


def load_view(path=DEFAULT_VIEW):
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        exclude = [str(x) for x in cfg["exclude_from_spend"]]
        groups = {str(k): [str(x) for x in v] for k, v in cfg["groups"].items()}
        aliases = cfg.get("merchant_aliases", {})
        if not isinstance(aliases, dict):
            raise TypeError("merchant_aliases")
        aliases = {scrub(k): scrub(v) for k, v in aliases.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ExportError("ledger view config unreadable or invalid")
    if not groups:
        raise ExportError("ledger view config has no groups")
    return View(exclude, groups, aliases)


# ---- helpers ------------------------------------------------------------------------------------------
def docker_psql(sql):
    p = subprocess.run(
        ["docker", "exec", "-i", "-e", "PW_VAR=CODYHQ_RO_PASSWORD", CONTAINER, "sh", "-c",
         'PGPASSWORD="$(printenv "$PW_VAR")" exec psql -X -q -tA -v ON_ERROR_STOP=1 '
         '-h codyhq-postgres -U codyhq_ro -d codyhq -f -'],
        input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    return p.returncode, p.stdout.decode("utf-8", "replace")


def scrub(text):
    return re.sub(r"\d{4,}", "#", " ".join(str(text or "").split()))[:MAX_DESCRIPTION]


def month_list(today, n=MONTHS):
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def _blank():
    return {"income_cents": 0, "spend_cents": 0, "transfers_cents": 0}


# ---- snapshot -----------------------------------------------------------------------------------------
def bill_rows(rows, today):
    """Email-sourced bills and payments (table bills, docs/BILLS.md). Additive to schema 3: older pages ignore the key.
    status: paid, minimum_paid, nothing_due ($0 statement), overdue, due, check (needs review) or payment."""
    out = []
    for b in rows:
        due = datetime.date.fromisoformat(b["due_date"]) if b.get("due_date") else None
        amt, paid = b.get("amount_cents"), b.get("paid_cents")
        if b["kind"] == "payment":
            status = "payment"
        elif b.get("needs_review") or amt is None:
            status = "check"
        elif int(amt) == 0:
            status = "nothing_due"
        elif paid is not None:
            status = "paid" if int(paid) >= int(amt) else "minimum_paid"
        elif due is not None and due < today:
            status = "overdue"
        else:
            status = "due"
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", str(b["biller"])) or b["kind"] not in ("bill", "payment"):
            raise ValueError("bad bill row")
        out.append({"biller": str(b["biller"]).replace("_", " ").title(), "kind": b["kind"], "status": status,
                    "amount_cents": None if amt is None else int(amt),
                    "minimum_cents": None if b.get("minimum_cents") is None else int(b["minimum_cents"]),
                    "due_date": b.get("due_date"), "date": b["event_date"],
                    "paid_cents": None if paid is None else int(paid), "paid_date": b.get("paid_date")})
    return out


def build_snapshot(raw, view=None, now=None):
    """raw: the dict the SELECT returned. Returns the document written to ledger.json."""
    view = view or load_view()
    try:
        today = datetime.date.fromisoformat(raw["today"])
        accounts, cat_monthly, merchants, recent = raw["accounts"], raw["cat_monthly"], raw["merchants"], raw["recent"]
        needs_review = int(raw["needs_review"])
        out_bills = bill_rows(raw.get("bills") or [], today)
    except (KeyError, TypeError, ValueError):
        raise ExportError("unexpected query result")
    months = month_list(today)
    in_window = set(months)

    per_acct = {}                       # account_id -> month -> totals
    per_owner = {o: {} for o in OWNERS}  # owner -> month -> totals
    overall = {}                        # month -> totals
    by_group = {mo: {g: 0 for g in view.group_order} for mo in months}
    debt = {mo: {"debt_payment_cents": 0, "loan_payment_cents": 0} for mo in months}
    try:
        for row in cat_monthly:
            mo = row["month"]
            if mo not in in_window:
                continue
            pos, neg = int(row["pos_cents"]), int(row["neg_cents"])
            if row.get("category") == LOAN_CATEGORY:
                debt[mo]["loan_payment_cents"] += neg
            elif row.get("kind") == "debt_payment":
                debt[mo]["debt_payment_cents"] += neg
            if view.not_spending(row):
                moves = {"transfers_cents": pos + neg}
            else:
                moves = {"income_cents": pos, "spend_cents": neg}
                by_group[mo][view.group(row["category"])] += neg
            targets = [per_acct.setdefault(row["account_id"], {}).setdefault(mo, _blank()),
                       overall.setdefault(mo, _blank())]
            if row["owner"] in per_owner:
                targets.append(per_owner[row["owner"]].setdefault(mo, _blank()))
            for t in targets:
                for k, v in moves.items():
                    t[k] += v
    except (KeyError, TypeError, ValueError):
        raise ExportError("unexpected query result")

    def series(by_month):
        out = []
        for mo in months:
            t = by_month.get(mo, _blank())
            out.append({"month": mo, "income_cents": t["income_cents"], "spend_cents": t["spend_cents"],
                        "net_cents": t["income_cents"] - t["spend_cents"], "transfers_cents": t["transfers_cents"]})
        return out

    names, out_accounts = {}, []
    try:
        for a in accounts:
            name = f"{a['institution']}/{a['name']}"
            names[a["id"]] = name
            out_accounts.append({"name": name, "owner": a["owner"], "rows": int(a["rows"]),
                                 "min_date": a["min_date"], "max_date": a["max_date"],
                                 "last_import": a["last_import"], "monthly": series(per_acct.get(a["id"], {}))})
        out_recent = [{"date": r["date"], "account": names.get(r["account_id"], "unknown"),
                       "description": scrub(r["description"]), "amount_cents": int(r["amount_cents"]),
                       "owner": r["owner"], "source_category": scrub(r["source_category"]) or None,
                       "category": scrub(r.get("category") or r["source_category"]) or None} for r in recent]
        merged = {}
        for g in merchants:
            if view.not_spending(g):
                continue
            key = scrub(g["description"]) or "(no description)"
            key = view.merchant(key)
            cur = merged.setdefault(key, {"description": key, "count": 0, "total_cents": 0})
            cur["count"] += int(g["n"])
            cur["total_cents"] += int(g["total_cents"])
    except (KeyError, TypeError, ValueError):
        raise ExportError("unexpected query result")
    top = sorted(merged.values(), key=lambda m: (-m["total_cents"], m["description"]))[:TOP_MERCHANTS]

    share = {}
    for mo in months:
        spend = sum(by_group[mo].values())
        share[mo] = round(by_group[mo][UNCATEGORIZED] / spend, 4) if spend else 0.0

    stamp = (now or datetime.datetime.now(datetime.timezone.utc)).replace(microsecond=0).isoformat()
    return {"schema": SCHEMA, "generated_at": stamp, "needs_review": needs_review,
            "months": months, "last_full_month": months[-2], "groups": view.group_order,
            "accounts": out_accounts, "monthly_all": series(overall), "spend_by_group": by_group,
            "uncategorized_share": share, "owners": {o: series(per_owner[o]) for o in OWNERS},
            "top_merchants_90d": top, "recent": out_recent, "bills": out_bills,
            "debt_monthly": [{"month": mo, "debt_payment_cents": debt[mo]["debt_payment_cents"],
                              "loan_payment_cents": debt[mo]["loan_payment_cents"],
                              "total_cents": debt[mo]["debt_payment_cents"] + debt[mo]["loan_payment_cents"]}
                             for mo in months]}


def write_atomic(path, doc):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".ledger-", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, separators=(",", ":"), sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)           # the web container's nginx user must be able to read it
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def export(out_path=DEFAULT_OUT, runner=None, now=None, view=None):
    view = view or load_view()
    rc, out = (runner or docker_psql)(SQL)
    if rc != 0:
        raise ExportError("database unreachable or query failed (details suppressed)")
    line = next((ln for ln in reversed(out.splitlines()) if ln.startswith("{")), None)
    if line is None:
        raise ExportError("unexpected query result")
    try:
        raw = json.loads(line)
    except ValueError:
        raise ExportError("unexpected query result")
    doc = build_snapshot(raw, view, now)
    write_atomic(out_path, doc)
    return doc


def _notify(severity, title, body=""):
    """Best-effort Farmhouse mailbox row (tools/mailbox.py). Never raises and never changes this tool's result."""
    try:
        spec = importlib.util.spec_from_file_location(
            "codyhq_mailbox", os.path.join(os.path.dirname(os.path.abspath(__file__)), "mailbox.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.notify("export", severity, title, body)
    except Exception:
        pass


def main(argv=None, notify=None):
    """notify is off unless the caller passes one: only the command line (below) wires in the real mailbox."""
    def note(*args):
        try:
            if notify:
                notify(*args)
        except Exception:                 # a mailbox problem must never change this tool's result
            pass
    ap = argparse.ArgumentParser(prog="export_snapshot")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--view", default=DEFAULT_VIEW, help="category grouping config (committed, non-secret)")
    a = ap.parse_args(argv)
    try:
        doc = export(a.out, view=load_view(a.view))
    except ExportError as e:
        print("REFUSED: " + str(e), file=sys.stderr)
        note("warn", "Ledger snapshot export failed", "The ledger on the Finance barn may be out of date. Re-run tools/export_snapshot.py.")
        return 2
    except Exception:
        note("warn", "Ledger snapshot export failed", "The ledger on the Finance barn may be out of date. Re-run tools/export_snapshot.py.")
        raise
    print(f"snapshot written: schema={doc['schema']} accounts={len(doc['accounts'])} recent={len(doc['recent'])} "
          f"merchants={len(doc['top_merchants_90d'])} needs_review={doc['needs_review']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(notify=_notify))
