"""Read-only ledger checks. Never writes: every query runs inside BEGIN READ ONLY as codyhq_app.

  python3 -I -B importer/reconcile.py --statement <statement.pdf>
  python3 -I -B importer/reconcile.py --health
  python3 -I -B importer/reconcile.py --file <csv> --adapter <json> --account "Institution/Name"

Output is counts and ok/MISMATCH flags. On a mismatch the aggregate delta in cents (ledger minus
statement) is printed; never a row, description or date list.
Exit: 0 all ok, 1 a mismatch or a health problem, 2 refused (bad input, gate failure, missing account).
"""
import argparse
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from importer import statement_pdf  # noqa: E402
from importer.core import Adapter, ImporterError, OWNERS, load_owner_map, parse_file  # noqa: E402
from importer.store_psql import PsqlStore, q  # noqa: E402

DEFAULT_OWNERS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config",
                              "owners.local.yaml")


@dataclass(frozen=True)
class Handle:
    name: str       # "Institution/Name"
    key: str        # the dedupe-key account identity: account:<id>
    ref: object     # backend reference (account id)


# ---- backends ---------------------------------------------------------------------------------------
class MemoryLedger:
    """Reads MemoryStore objects (tests). stores: {"Institution/Name": MemoryStore}."""

    def __init__(self, stores):
        self.stores = stores

    def resolve(self, name):
        if name not in self.stores:
            raise ImporterError("account not found in ledger")
        return Handle(name, self.stores[name].account_key(name), name)

    def accounts(self):
        return [self.resolve(n) for n in sorted(self.stores)]

    def _rows(self, h):
        return [r for k, r in self.stores[h.ref].rows.items() if k[0] == h.key]

    def _items(self, h):
        return [(k, r) for k, r in self.stores[h.ref].rows.items() if k[0] == h.key]

    def period_totals(self, h, start, end):
        rows = [r for r in self._rows(h) if not r.needs_review and r.status == "posted"
                and r.posted_date is not None and start <= r.posted_date <= end]
        return (len(rows), sum(r.amount_cents for r in rows if r.amount_cents > 0),
                -sum(r.amount_cents for r in rows if r.amount_cents < 0))

    def health(self, h):
        rows = self._rows(h)
        dates = [r.posted_date for r in rows if r.posted_date is not None]
        per_key = {}
        for (_, dk, idx), _r in self._items(h):
            per_key.setdefault(dk, []).append(idx)
        return {"rows": len(rows), "min": min(dates) if dates else None, "max": max(dates) if dates else None,
                "review": Counter(r.review_reason or "none" for r in rows if r.needs_review),
                "unknown_kind": sum(1 for r in rows if r.kind == "unknown"),
                "null_date": sum(1 for r in rows if r.posted_date is None),
                "gaps": sum(1 for v in per_key.values() if max(v) != len(v))}

    def file_compare(self, h, start, end, pairs):
        have = {(k[1], k[2]) for k, _ in self._items(h)}
        want = set(pairs)
        not_in_ledger = len(want - have)
        extra = sum(1 for k, r in self._items(h) if not r.needs_review and r.posted_date is not None
                    and start <= r.posted_date <= end and (k[1], k[2]) not in want)
        return not_in_ledger, extra


class PsqlLedger:
    def __init__(self, runner=None):
        self._run = runner or PsqlStore._docker_psql

    def _query(self, sql):
        rc, out = self._run("\\set VERBOSITY terse\n\\set ON_ERROR_STOP on\nBEGIN READ ONLY;\n" + sql + "COMMIT;\n")
        if rc != 0:
            raise ImporterError("database unreachable or query failed (details suppressed)")
        return out

    def resolve(self, name):
        inst, _, nm = name.partition("/")
        out = self._query("SELECT id FROM accounts WHERE institution = " + q(inst) + " AND name = " + q(nm) +
                          " AND active;\n")
        m = re.search(r"^(\d+)$", out, re.M)
        if not m:
            raise ImporterError("account not found or inactive")
        return Handle(name, f"account:{m.group(1)}", int(m.group(1)))

    def accounts(self):
        out = self._query("SELECT id, institution, name FROM accounts WHERE active ORDER BY id;\n")
        return [Handle(f"{i}/{n}", f"account:{a}", int(a)) for a, i, n in
                re.findall(r"^(\d+)\|([^|\n]*)\|([^|\n]*)$", out, re.M)]

    def period_totals(self, h, start, end):
        out = self._query(
            "SELECT 'p', count(*), coalesce(sum(amount_cents) FILTER (WHERE amount_cents > 0), 0), "
            "coalesce(-sum(amount_cents) FILTER (WHERE amount_cents < 0), 0) FROM transactions "
            f"WHERE account_id = {int(h.ref)} AND status = 'posted' AND NOT needs_review "
            f"AND posted_date BETWEEN {q(start.isoformat())} AND {q(end.isoformat())};\n")
        m = re.search(r"^p\|(\d+)\|(-?\d+)\|(-?\d+)$", out, re.M)
        if not m:
            raise ImporterError("unexpected query result")
        return tuple(int(g) for g in m.groups())

    def health(self, h):
        a = int(h.ref)
        out = self._query(
            f"SELECT 'rows', count(*), coalesce(min(posted_date)::text, ''), coalesce(max(posted_date)::text, '') "
            f"FROM transactions WHERE account_id = {a};\n"
            f"SELECT 'review', coalesce(review_reason, 'none'), count(*) FROM transactions "
            f"WHERE account_id = {a} AND needs_review GROUP BY 2;\n"
            f"SELECT 'unknown_kind', count(*) FROM transactions WHERE account_id = {a} AND kind = 'unknown';\n"
            f"SELECT 'null_date', count(*) FROM transactions WHERE account_id = {a} AND posted_date IS NULL;\n"
            f"SELECT 'gaps', count(*) FROM (SELECT dedupe_key FROM transactions WHERE account_id = {a} "
            f"GROUP BY dedupe_key HAVING max(occurrence_idx) <> count(*)) g;\n")
        m = re.search(r"^rows\|(\d+)\|([0-9-]*)\|([0-9-]*)$", out, re.M)
        if not m:
            raise ImporterError("unexpected query result")
        one = lambda tag: int(re.search(rf"^{tag}\|(\d+)$", out, re.M).group(1))  # noqa: E731
        return {"rows": int(m.group(1)), "min": m.group(2) or None, "max": m.group(3) or None,
                "review": Counter({k: int(n) for k, n in re.findall(r"^review\|([a-z_]+)\|(\d+)$", out, re.M)}),
                "unknown_kind": one("unknown_kind"), "null_date": one("null_date"), "gaps": one("gaps")}

    def file_compare(self, h, start, end, pairs):
        a = int(h.ref)
        values = ",".join(f"({q(k)},{int(i)})" for k, i in pairs)
        out = self._query(
            f"WITH f(k, i) AS (VALUES {values})\n"
            "SELECT 'f', (SELECT count(*) FROM f WHERE NOT EXISTS (SELECT 1 FROM transactions t "
            f"WHERE t.account_id = {a} AND t.dedupe_key = f.k AND t.occurrence_idx = f.i)),\n"
            f"(SELECT count(*) FROM transactions t WHERE t.account_id = {a} AND NOT t.needs_review "
            f"AND t.posted_date BETWEEN {q(start.isoformat())} AND {q(end.isoformat())} "
            "AND NOT EXISTS (SELECT 1 FROM f WHERE f.k = t.dedupe_key AND f.i = t.occurrence_idx));\n")
        m = re.search(r"^f\|(\d+)\|(\d+)$", out, re.M)
        if not m:
            raise ImporterError("unexpected query result")
        return int(m.group(1)), int(m.group(2))


# ---- checks -----------------------------------------------------------------------------------------
def _flag(ledger_value, statement_value):
    if ledger_value == statement_value:
        return "ok", None
    return "MISMATCH", ledger_value - statement_value


def reconcile_statement(text, title_map, ledger):
    """Returns (lines, exit_code). Refuses (ImporterError) unless the statement's own gate passes."""
    blocks, gates = statement_pdf.parse_and_gate(text, title_map)
    for b in blocks:
        if b.period is None:
            raise ImporterError("statement refused: a block has no statement period")
    handles = [ledger.resolve(b.account) for b in blocks]          # all accounts exist before any report
    out, bad = [f"reconcile statement: account_blocks={len(blocks)}"], False
    for b, h, (_, fees_in) in zip(blocks, handles, gates):
        rows, credits, debits = ledger.period_totals(h, b.period[0], b.period[1])
        s = b.summary
        want_debits = s["debits"] + ((s.get("fees") or 0) if fees_in else 0)
        c_flag, c_delta = _flag(credits, s["credits"])
        d_flag, d_delta = _flag(debits, want_debits)
        bad = bad or c_flag != "ok" or d_flag != "ok"
        out.append(f"[{b.account}] ledger_rows={rows} statement_rows={len(b.rows)} credits={c_flag} debits={d_flag}"
                   f" fees_in_debits: {'yes' if fees_in else 'no'}")
        if c_delta is not None:
            out.append(f"  credits_delta_cents={c_delta:+d}")
        if d_delta is not None:
            out.append(f"  debits_delta_cents={d_delta:+d}")
    return out, 1 if bad else 0


def health_report(ledger):
    out, bad = [], False
    handles = ledger.accounts()
    if not handles:
        raise ImporterError("no accounts in the ledger")
    for h in handles:
        r = ledger.health(h)
        review = ", ".join(f"{k}={v}" for k, v in sorted(r["review"].items())) or "none"
        out.append(f"[{h.name}] rows={r['rows']} min_date={r['min'] or '-'} max_date={r['max'] or '-'}")
        out.append(f"  needs_review: {review}")
        out.append(f"  kind_unknown={r['unknown_kind']} null_posted_date={r['null_date']} "
                   f"occurrence_idx_gaps={r['gaps']}")
        bad = bad or r["gaps"] != 0
    out.append("health: " + ("PROBLEM" if bad else "ok"))
    return out, 1 if bad else 0


def reconcile_file(adapter, data, account, owner_map, ledger):
    h = ledger.resolve(account)
    parsed = parse_file(adapter, data, h.key, "cody", owner_map)
    dated = [r.posted_date for r in parsed.rows if r.posted_date is not None and not r.needs_review]
    if not dated:
        raise ImporterError("file has no importable dated rows")
    pairs = [(r.dedupe_key, r.occurrence_idx) for r in parsed.rows]
    not_in_ledger, extra = ledger.file_compare(h, min(dated), max(dated), pairs)
    ok = not_in_ledger == 0 and extra == 0
    return [f"reconcile file: file_rows={len(pairs)} file_rows_not_in_ledger={not_in_ledger} "
            f"ledger_rows_in_range_not_in_file={extra}", "compare: " + ("ok" if ok else "MISMATCH")], 0 if ok else 1


# ---- CLI --------------------------------------------------------------------------------------------
def main(argv=None, ledger=None):
    ap = argparse.ArgumentParser(prog="reconcile")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--statement", metavar="PDF")
    g.add_argument("--health", action="store_true")
    g.add_argument("--file", metavar="CSV")
    ap.add_argument("--adapter")
    ap.add_argument("--account")
    ap.add_argument("--owners", default=DEFAULT_OWNERS)
    a = ap.parse_args(argv)
    ledger = ledger or PsqlLedger()
    try:
        if a.health:
            lines, rc = health_report(ledger)
        elif a.statement:
            import json
            adapter_path = a.adapter or os.path.join(os.path.dirname(DEFAULT_OWNERS), "adapters",
                                                     "bank_pdf.json")
            try:
                with open(adapter_path, encoding="utf-8") as fh:
                    titles = dict(json.load(fh)["accounts"])
            except (OSError, ValueError, KeyError, TypeError):
                raise ImporterError("statement config invalid")
            lines, rc = reconcile_statement(statement_pdf.extract_text(a.statement), titles, ledger)
        else:
            if not a.adapter or not a.account or "/" not in a.account:
                raise ImporterError('--file needs --adapter and --account "Institution/Name"')
            adapter = Adapter.load(a.adapter)
            owner_map = load_owner_map(a.owners) if adapter.owner_from else None
            try:
                with open(a.file, "rb") as fh:
                    data = fh.read()
            except OSError:
                raise ImporterError("cannot read input file")
            lines, rc = reconcile_file(adapter, data, a.account, owner_map, ledger)
    except ImporterError as e:
        print("REFUSED: " + str(e), file=sys.stderr)
        return 2
    print("\n".join(lines))
    return rc


if __name__ == "__main__":
    sys.exit(main())
