#!/usr/bin/env python3
"""Review model suggestions (M2b), locally.   python3 -I -B tools/review_suggestions.py list | accept | reject

  list                                    pending suggestions grouped by merchant, biggest first (terminal only)
  accept --merchant "NAME" [--category "X"] [--kind K] [--sign positive|negative]
                                          INSERT a merchant_rules row (source='review', match_type='exact' on
                                          merchant_norm) and mark that merchant's suggestions accepted.
                                          amount_sign is set when all of the merchant's pending rows share one
                                          sign; if both signs are present it REFUSES unless --sign is given
                                          (then only that sign's rows are accepted).
  reject --merchant "NAME"                mark that merchant's pending suggestions rejected.

Nothing here touches transactions. After accept, run tools/categorize.py: it applies the rule.
Same database path as categorize.py (docker exec psql as codyhq_app; password read inside the container;
psql stderr never printed). This tool prints merchant names because reviewing them is its job: run it on a
trusted terminal only.
Exit: 0 ok, 1 database failure, 2 refused (nothing changed).
"""
import argparse
import importlib.util
import json
import os
import re
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("categorize", os.path.join(ROOT, "tools", "categorize.py"))
cz = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("categorize", cz)
_spec.loader.exec_module(cz)
q = cz.q
KINDS = cz.KINDS
SIGNS = ("positive", "negative")
# What this tool may write (tests/m2/test_review.py parses the generated SQL against this).
WRITES = {"merchant_rules": ("pattern", "match_type", "category_id", "kind", "source", "amount_sign"),
          "category_suggestions": ("status", "reviewed_at")}

HEADER = "\\set VERBOSITY terse\n\\set ON_ERROR_STOP on\n"

# The best pending suggestion per transaction: the newest one (an escalated model's answer is newer).
_BEST = """SELECT DISTINCT ON (s.transaction_id) s.id AS sid, s.transaction_id, t.merchant_norm, t.amount_cents,
         c.name AS category, s.kind, s.confidence
  FROM category_suggestions s
  JOIN transactions t ON t.id = s.transaction_id AND t.category_id IS NULL
  JOIN categories c ON c.id = s.category_id
  WHERE s.status = 'pending' AND t.merchant_norm IS NOT NULL{extra}
  ORDER BY s.transaction_id, s.created_at DESC, s.id DESC"""

LIST_SQL = (HEADER + "BEGIN READ ONLY;\nSELECT coalesce(jsonb_agg(jsonb_build_object('merchant', merchant_norm, "
            "'category', category, 'kind', kind, 'confidence', conf, 'rows', n, 'credits', cr, 'debits', db)\n"
            "  ORDER BY n DESC, merchant_norm), '[]'::jsonb) FROM (\n"
            "  SELECT merchant_norm, category, kind, round(avg(confidence), 2) AS conf, count(*) AS n,\n"
            "         count(*) FILTER (WHERE amount_cents > 0) AS cr, count(*) FILTER (WHERE amount_cents < 0) AS db\n"
            "  FROM (" + _BEST.format(extra="") + ") b\n"
            "  GROUP BY merchant_norm, category, kind) g;\nCOMMIT;\n")


def pending_sql(merchant):
    return (HEADER + "BEGIN READ ONLY;\nSELECT jsonb_build_object(\n"
            "  'categories', (SELECT coalesce(jsonb_agg(name), '[]'::jsonb) FROM categories),\n"
            "  'rows', (SELECT coalesce(jsonb_agg(jsonb_build_object('sid', sid, 'tx', transaction_id, "
            "'amount_cents', amount_cents, 'category', category, 'kind', kind, 'merchant', merchant_norm)), "
            "'[]'::jsonb)\n  FROM (" + _BEST.format(extra=" AND t.merchant_norm = " + q(merchant)) + ") b)\n"
            ");\nCOMMIT;\n")


def accept_sql(merchant, category, kind, sign, suggestion_ids):
    ids = ",".join(str(int(i)) for i in suggestion_ids)
    return (HEADER + "BEGIN;\n"
            "WITH r AS (INSERT INTO merchant_rules (pattern, match_type, category_id, kind, source, amount_sign)\n"
            "  SELECT " + q(merchant) + ", 'exact', c.id, " + q(kind) + ", 'review', " + q(sign) + "\n"
            "  FROM categories c WHERE c.name = " + q(category) + "\n"
            "  ON CONFLICT (match_type, pattern) DO NOTHING RETURNING id),\n"
            "u AS (UPDATE category_suggestions SET status = 'accepted', reviewed_at = now()\n"
            "  WHERE id IN (" + ids + ") AND status = 'pending' AND EXISTS (SELECT 1 FROM r) RETURNING 1)\n"
            "SELECT 'r', (SELECT count(*) FROM r), (SELECT count(*) FROM u);\nCOMMIT;\n")


def reject_sql(suggestion_ids):
    ids = ",".join(str(int(i)) for i in suggestion_ids)
    return (HEADER + "BEGIN;\n"
            "WITH u AS (UPDATE category_suggestions SET status = 'rejected', reviewed_at = now()\n"
            "  WHERE id IN (" + ids + ") AND status = 'pending' RETURNING 1)\n"
            "SELECT 'x', count(*) FROM u;\nCOMMIT;\n")


class Refused(Exception):
    """Safe to print."""


class Failed(Exception):
    """Safe to print."""


class Reviewer:
    def __init__(self, runner=None):
        self._run = runner or cz.PsqlStore._docker_psql

    def _json(self, sql):
        rc, out = self._run(sql)
        data = cz.parse_json_output(out)
        if rc != 0 or data is None:
            raise Failed("database unreachable or query failed (details suppressed)")
        return data

    def list(self):
        return self._json(LIST_SQL)

    def pending(self, merchant):
        d = self._json(pending_sql(merchant))
        if not isinstance(d, dict) or "rows" not in d:
            raise Failed("unexpected query result")
        return d

    def accept(self, merchant, category, kind, sign, ids):
        rc, out = self._run(accept_sql(merchant, category, kind, sign, ids))
        m = re.search(r"^r\|(\d+)\|(\d+)$", out, re.M)
        if rc != 0 or not m:
            raise Failed("accept failed and was rolled back (details suppressed)")
        return int(m.group(1)), int(m.group(2))

    def reject(self, ids):
        rc, out = self._run(reject_sql(ids))
        m = re.search(r"^x\|(\d+)$", out, re.M)
        if rc != 0 or not m:
            raise Failed("reject failed and was rolled back (details suppressed)")
        return int(m.group(1))


def norm_name(name):
    return " ".join(str(name).split()).upper()


def sign_of(cents):
    return "positive" if int(cents) > 0 else "negative" if int(cents) < 0 else "zero"


def plan_accept(data, merchant, category=None, kind=None, sign=None):
    """Pure decision. Returns (category, kind, amount_sign, suggestion_ids) or raises Refused."""
    rows = data["rows"]
    if not rows:
        raise Refused("no pending suggestions for that merchant (names are matched against merchant_norm)")
    if sign is not None:
        rows = [r for r in rows if sign_of(r["amount_cents"]) == sign]
        if not rows:
            raise Refused(f"no pending {sign} rows for that merchant")
    signs = {sign_of(r["amount_cents"]) for r in rows}
    if {"positive", "negative"} <= signs:
        raise Refused("this merchant has both credit and debit rows: pass --sign positive|negative and accept "
                      "each sign separately")
    amount_sign = sign or (next(iter(signs)) if len(signs) == 1 and "zero" not in signs else None)
    cats = Counter(r["category"] for r in rows)
    if category is None:
        if len(cats) != 1:
            raise Refused("the suggestions disagree on a category: pass --category")
        category = next(iter(cats))
    if category not in set(data.get("categories", [])):
        raise Refused("that category does not exist in the categories table")
    kinds = Counter(r["kind"] for r in rows)
    if kind is None:
        if len(kinds) != 1 or None in kinds:
            raise Refused("the suggestions disagree on a kind: pass --kind")
        kind = next(iter(kinds))
    if kind not in KINDS:
        raise Refused("kind must be one of: " + ", ".join(KINDS))
    return category, kind, amount_sign, [int(r["sid"]) for r in rows]


def format_list(items):
    out = [f"{'rows':>5}  {'+/-':>7}  {'conf':>4}  {'category':<24} {'kind':<20} merchant"]
    for it in items:
        out.append(f"{int(it['rows']):5d}  {('+%d/-%d' % (int(it['credits']), int(it['debits']))):>7}  "
                   f"{float(it['confidence'] or 0):4.2f}  {str(it['category'])[:24]:<24} {str(it['kind'] or ''):<20} "
                   f"{it['merchant']}")
    if not items:
        out.append("(no pending suggestions)")
    return out


def main(argv=None, reviewer=None, emit=print):
    ap = argparse.ArgumentParser(prog="review_suggestions")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    pa = sub.add_parser("accept")
    pa.add_argument("--merchant", required=True)
    pa.add_argument("--category")
    pa.add_argument("--kind", choices=KINDS)
    pa.add_argument("--sign", choices=SIGNS)
    pr = sub.add_parser("reject")
    pr.add_argument("--merchant", required=True)
    a = ap.parse_args(argv)
    rv = reviewer or Reviewer()
    try:
        if a.cmd == "list":
            emit("\n".join(format_list(rv.list())))
            return 0
        merchant = norm_name(a.merchant)
        if not merchant:
            raise Refused("--merchant is empty")
        data = rv.pending(merchant)
        if a.cmd == "reject":
            ids = [int(r["sid"]) for r in data["rows"]]
            if not ids:
                raise Refused("no pending suggestions for that merchant")
            emit(f"rejected={rv.reject(ids)}")
            return 0
        category, kind, sign, ids = plan_accept(data, merchant, a.category, a.kind, a.sign)
        rules, marked = rv.accept(merchant, category, kind, sign, ids)
        if rules == 0:
            raise Refused("a rule for this exact merchant already exists; nothing changed (an existing rule's "
                          "category is an owner edit)")
        emit(f"rule_created=1 category={category} kind={kind} amount_sign={sign or 'any'} suggestions_accepted={marked}")
        emit("next: python3 -I -B tools/categorize.py --dry-run   then without --dry-run")
        return 0
    except Refused as e:
        print("REFUSED: " + str(e), file=sys.stderr)
        return 2
    except Failed as e:
        print("FAILED: " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
