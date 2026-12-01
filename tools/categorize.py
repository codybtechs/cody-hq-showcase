#!/usr/bin/env python3
"""Deterministic categorizer (M2a). No model, no API call, no key:  python3 -I -B tools/categorize.py [--dry-run]

For every transaction with category_id IS NULL (so a manual or earlier result is never overwritten and a
re-run is idempotent):
  (a) merchant_norm: uppercase, leading transaction-type tokens stripped (PURCHASE, DEBIT CARD PURCHASE, POS,
      ACH DEBIT, CHECKCARD), digit runs and '#' removed, whitespace collapsed, trimmed to 80 characters;
  (b) merchant_rules: exact, then contains, then regex (longest pattern first, then id); hit_count is bumped.
      A rule with amount_sign (migration 003) only matches rows of that sign;
  (c) fallback: config/category_map.json by the bank's source_category label;
  (d) kind from the rule or the map, otherwise left as it was ('unknown').
Rows nothing resolves keep category_id NULL (only merchant_norm is filled in) and are counted by reason.

Safety:
- the app role (codyhq_app) is only ever asked to UPDATE merchant_norm, category_id, kind, owner and tags on
  transactions, and hit_count on merchant_rules. Those are columns it is granted; nothing else is touched.
- one transaction for the writes; --dry-run runs the same statements and ROLLBACKs.
- the password is read inside the container from its own env; it never reaches this process or argv.
- psql stderr is captured and NEVER printed (constraint errors can echo row values).
- output is counts, category names and (scrubbed) merchant_norm values of the unresolved top 15: no amount,
  date, account or raw description is ever printed.
Exit: 0 ok, 1 database failure, 2 refused (bad config, empty categories table).
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
from collections import Counter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MAP = os.path.join(ROOT, "config", "category_map.json")
CONTAINER = "codyhq-postgres"
KINDS = ("spend", "income", "transfer", "debt_payment", "investment_transfer", "refund", "fee", "interest", "unknown")
MATCH_RANK = {"exact": 0, "contains": 1, "regex": 2}
MAX_NORM = 80
TOP_UNRESOLVED = 15
BATCH = 400
# What this tool may ask the database to change. test_categorize.py checks the generated SQL against these.
TRANSACTION_COLUMNS = ("merchant_norm", "category_id", "kind", "owner", "tags")
RULE_COLUMNS = ("hit_count",)


class CategorizeError(Exception):
    """Safe to print: never contains row content."""


# ---- (a) merchant_norm --------------------------------------------------------------------------------
_TYPE_TOKENS = re.compile(r"^(?:DEBIT CARD PURCHASE|ACH DEBIT|CHECKCARD|PURCHASE|POS)(?![A-Z0-9])[\s:*\-]*")


def merchant_norm(raw):
    """Deterministic merchant key. Returns None when nothing but digits/punctuation is left."""
    s = " ".join(str(raw if raw is not None else "").split()).upper()
    prev = None
    while prev != s:                      # "POS PURCHASE X" strips both tokens
        prev = s
        s = _TYPE_TOKENS.sub("", s, count=1)
    s = re.sub(r"\d+", " ", s.replace("#", " "))
    s = " ".join(s.split()).strip(" -*/:.,")
    return s[:MAX_NORM].strip() or None


# ---- config -------------------------------------------------------------------------------------------
class LabelMap:
    def __init__(self, labels, unresolved):
        self.labels = labels              # casefolded label -> (category, kind, amount_sign|None)
        self.unresolved = {x.casefold() for x in unresolved}

    def names(self):
        return {c for c, _, _ in self.labels.values()}


def load_map(path=DEFAULT_MAP):
    try:
        with open(path, encoding="utf-8") as fh:
            cfg = json.load(fh)
        labels, unresolved = {}, [str(x) for x in cfg.get("unresolved", [])]
        for label, v in cfg["labels"].items():
            cat, kind, sign = str(v["category"]), str(v["kind"]), v.get("amount_sign")
            if kind not in KINDS or sign not in (None, "positive", "negative") or not cat or not label.strip():
                raise ValueError
            labels[label.strip().casefold()] = (cat, kind, sign)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise CategorizeError("category map unreadable or invalid")
    if not labels:
        raise CategorizeError("category map has no labels")
    return LabelMap(labels, unresolved)


# ---- planning (pure) ----------------------------------------------------------------------------------
def _compile_rules(rules):
    """Usable rules in match order. Rules without a category are ignored: they could never resolve a row,
    and re-matching them every run would inflate hit_count."""
    out, bad = [], 0
    for r in rules:
        try:
            mt, cat = r["match_type"], r["category_id"]
            if mt not in MATCH_RANK or cat is None or not str(r["pattern"]).strip():
                continue
            pat = " ".join(str(r["pattern"]).split()).upper()
            rx = re.compile(str(r["pattern"]), re.I) if mt == "regex" else None
            if r.get("kind") not in (None, *KINDS):
                continue
            sign = r.get("amount_sign")
            if sign not in (None, "positive", "negative"):
                continue
        except (re.error, KeyError, TypeError):
            bad += 1
            continue
        out.append((MATCH_RANK[mt], -len(pat), int(r["id"]), mt, pat, rx, int(cat), r.get("kind"),
                    r.get("owner_override"), list(r.get("tags") or []), sign))
    out.sort(key=lambda x: x[:3])
    return out, bad


def _rule_for(compiled, norm, amount=0):
    """First matching rule. A rule with amount_sign only matches rows of that sign (zero matches neither)."""
    if not norm:
        return None
    for rank, _, rid, mt, pat, rx, cat, kind, owner, tags, sign in compiled:
        if (sign == "positive" and amount <= 0) or (sign == "negative" and amount >= 0):
            continue
        if mt == "exact":
            hit = norm == pat
        elif mt == "contains":
            hit = pat in norm
        else:
            hit = bool(rx.search(norm))
        if hit:
            return rid, cat, kind, owner, tags
    return None


class Plan:
    def __init__(self):
        self.updates = []                 # dicts: id, merchant_norm, category_id|None, kind|None, owner|None, tags
        self.hits = Counter()             # rule id -> rows
        self.seen = 0
        self.outcome = Counter()          # rule | bank_label | unresolved
        self.by_category = Counter()      # category name -> rows resolved this run
        self.reasons = Counter()          # why a row stayed unresolved
        self.unknown_labels = Counter()   # source labels the map has never heard of
        self.top_unresolved = Counter()   # merchant_norm -> rows (unresolved only)
        self.bad_rules = 0
        self.missing_categories = set()   # map/rule names with no row in the categories table


def build_plan(data, cmap):
    cats = {str(c["name"]).casefold(): int(c["id"]) for c in data["categories"]}
    names = {int(c["id"]): str(c["name"]) for c in data["categories"]}
    compiled, bad = _compile_rules(data.get("rules", []))
    plan = Plan()
    plan.bad_rules = bad
    for row in data["rows"]:
        plan.seen += 1
        norm = merchant_norm(row.get("raw"))
        label = str(row.get("source_category") or "").strip()
        cat_id = kind = owner = None
        tags = []
        rule = _rule_for(compiled, norm, int(row.get("amount_cents") or 0))
        if rule:
            rid, cat_id, kind, owner, tags = rule
            plan.hits[rid] += 1
            plan.outcome["rule"] += 1
        else:
            key = label.casefold()
            ent = cmap.labels.get(key)
            if not label or key == "(none)":
                plan.reasons["no_label"] += 1
            elif ent is None and key in cmap.unresolved:
                plan.reasons["generic_label"] += 1
            elif ent is None:
                plan.reasons["unknown_label"] += 1
                plan.unknown_labels[" ".join(label.split())[:40]] += 1
            else:
                cat, k, sign = ent
                amount = int(row.get("amount_cents") or 0)
                if (sign == "positive" and amount <= 0) or (sign == "negative" and amount >= 0):
                    plan.reasons["sign_mismatch"] += 1
                elif cat.casefold() not in cats:
                    plan.reasons["category_missing"] += 1
                    plan.missing_categories.add(cat)
                else:
                    cat_id, kind = cats[cat.casefold()], k
                    plan.outcome["bank_label"] += 1
        if cat_id is None:
            plan.outcome["unresolved"] += 1
            plan.top_unresolved[norm or "(blank)"] += 1
            if norm != row.get("merchant_norm"):
                plan.updates.append({"id": int(row["id"]), "merchant_norm": norm, "category_id": None,
                                     "kind": None, "owner": None, "tags": []})
            continue
        plan.by_category[names.get(cat_id, "?")] += 1
        existing = row.get("kind") or "unknown"
        plan.updates.append({"id": int(row["id"]), "merchant_norm": norm, "category_id": cat_id,
                             "kind": kind or (existing if existing != "unknown" else None), "owner": owner,
                             "tags": [t for t in tags if t not in set(row.get("tags") or [])]})
    return plan


def report_lines(plan, rows_updated, dry_run):
    o = plan.outcome
    out = [f"categorize: mode={'dry-run (rolled back)' if dry_run else 'applied'} rows_seen={plan.seen} "
           f"rows_changed={rows_updated} rows_planned={len(plan.updates)}",
           f"outcome: rule={o['rule']} bank_label={o['bank_label']} unresolved={o['unresolved']}"]
    if plan.reasons:
        out.append("unresolved_reasons: " + " ".join(f"{k}={v}" for k, v in sorted(plan.reasons.items())))
    if plan.unknown_labels:
        out.append("unknown_labels: " + " ".join(f"{re.sub(r'[^A-Za-z &()/-]', '#', k)}={v}"
                                                  for k, v in sorted(plan.unknown_labels.items())))
    if plan.missing_categories:
        out.append("category_missing_in_db: " + ", ".join(sorted(plan.missing_categories)) +
                   " (apply db/seed/003_categories.sql)")
    if plan.bad_rules:
        out.append(f"rules_skipped_invalid_regex={plan.bad_rules}")
    out.append("by_category:")
    for name, n in sorted(plan.by_category.items(), key=lambda kv: (-kv[1], kv[0])):
        out.append(f"  {name}={n}")
    if not plan.by_category:
        out.append("  (none)")
    out.append(f"top_unresolved_merchants (up to {TOP_UNRESOLVED}):")
    for name, n in sorted(plan.top_unresolved.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_UNRESOLVED]:
        out.append(f"  {n:5d}  {name}")
    if not plan.top_unresolved:
        out.append("  (none)")
    return out


# ---- stores -------------------------------------------------------------------------------------------
def q(value):
    if value is None:
        return "NULL"
    return "'" + str(value).replace("\x00", "").replace("'", "''") + "'"


def tags_sql(tags):
    return "ARRAY[" + ",".join(q(t) for t in tags) + "]::text[]" if tags else "'{}'::text[]"


LOAD_SQL = """\\set VERBOSITY terse
\\set ON_ERROR_STOP on
BEGIN READ ONLY;
SELECT jsonb_build_object(
  'categories', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'name', name)), '[]'::jsonb) FROM categories),
  'rules', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'pattern', pattern, 'match_type', match_type,
      'category_id', category_id, 'kind', kind, 'owner_override', owner_override, 'tags', tags,
      'amount_sign', amount_sign)), '[]'::jsonb)
      FROM merchant_rules),
  'rows', (SELECT coalesce(jsonb_agg(jsonb_build_object('id', id, 'raw', raw_description,
      'source_category', source_category, 'amount_cents', amount_cents, 'merchant_norm', merchant_norm,
      'kind', kind, 'tags', tags)), '[]'::jsonb) FROM transactions WHERE category_id IS NULL)
);
COMMIT;
"""


def parse_json_output(out):
    """The one JSON document psql printed (-tA). Tolerates the document spanning lines; returns None if absent."""
    text = str(out).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    lines = text.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i][:1] in "{[":
            try:
                return json.loads(chr(10).join(lines[i:]))
            except ValueError:
                continue
    return None


def build_apply_sql(updates, hits, dry_run):
    out = ["\\set VERBOSITY terse", "\\set ON_ERROR_STOP on", "BEGIN;"]
    for i in range(0, len(updates), BATCH):
        vals = ",\n".join(
            "({id}::bigint, {mn}::text, {cat}::bigint, {kind}::text, {own}::text, {tags})".format(
                id=int(u["id"]), mn=q(u["merchant_norm"]),
                cat="NULL" if u["category_id"] is None else int(u["category_id"]),
                kind=q(u["kind"]), own=q(u["owner"]), tags=tags_sql(u["tags"]))
            for u in updates[i:i + BATCH])
        out.append(
            "WITH v(id, mn, cat, kind, own, tags) AS (VALUES\n" + vals + "\n),\n"
            "u AS (UPDATE transactions t SET merchant_norm = v.mn, category_id = COALESCE(v.cat, t.category_id),\n"
            "  kind = COALESCE(v.kind, t.kind), owner = COALESCE(v.own, t.owner),\n"
            "  tags = CASE WHEN cardinality(v.tags) = 0 THEN t.tags ELSE\n"
            "    (SELECT coalesce(array_agg(DISTINCT x ORDER BY x), '{}') FROM unnest(t.tags || v.tags) AS x) END\n"
            "FROM v WHERE t.id = v.id AND t.category_id IS NULL RETURNING 1)\n"
            "SELECT 'u', count(*) FROM u;")
    if hits:
        hv = ",".join(f"({int(r)}::bigint, {int(n)}::integer)" for r, n in sorted(hits.items()))
        out.append("UPDATE merchant_rules m SET hit_count = m.hit_count + h.n FROM (VALUES " + hv +
                   ") AS h(id, n) WHERE m.id = h.id;")
    out.append("ROLLBACK;" if dry_run else "COMMIT;")
    return "\n".join(out) + "\n"


class PsqlStore:
    def __init__(self, runner=None):
        self._run = runner or self._docker_psql

    @staticmethod
    def _docker_psql(sql):
        try:
            p = subprocess.run(
                ["docker", "exec", "-i", "-e", "PW_VAR=CODYHQ_APP_PASSWORD", CONTAINER, "sh", "-c",
                 'PGPASSWORD="$(printenv "$PW_VAR")" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 '
                 '-h codyhq-postgres -U codyhq_app -d codyhq -f -'],
                input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:                       # docker not installed here: a clean failure, not a traceback
            return 127, ""
        return p.returncode, p.stdout.decode("utf-8", "replace")

    def load(self):
        rc, out = self._run(LOAD_SQL)
        data = parse_json_output(out)
        if rc != 0 or not isinstance(data, dict):
            raise DatabaseError("database unreachable or query failed (details suppressed)")
        try:
            data["categories"], data["rules"], data["rows"]
        except (KeyError, TypeError):
            raise DatabaseError("unexpected query result")
        return data

    def apply(self, updates, hits, dry_run):
        if not updates and not hits:
            return 0
        rc, out = self._run(build_apply_sql(updates, hits, dry_run))
        if rc != 0:
            raise DatabaseError("categorize failed and was rolled back (details suppressed)")
        return sum(int(n) for n in re.findall(r"^u\|(\d+)$", out, re.M))


class DatabaseError(Exception):
    """Safe to print."""


class MemoryStore:
    """In-memory stand-in with the same contract (and the same only-if-uncategorized guard) as PsqlStore.
    rows: list of dicts id, raw, source_category, amount_cents, merchant_norm, kind, owner, tags, category_id."""

    def __init__(self, categories=(), rules=(), rows=()):
        self.categories = [dict(c) for c in categories]
        self.rules = [dict(r, hit_count=r.get("hit_count", 0)) for r in rules]
        self.rows = [dict(r, tags=list(r.get("tags") or []), category_id=r.get("category_id"),
                          kind=r.get("kind", "unknown"), owner=r.get("owner", "cody")) for r in rows]

    def load(self):
        keep = ("id", "raw", "source_category", "amount_cents", "merchant_norm", "kind", "tags")
        return {"categories": [dict(c) for c in self.categories],
                "rules": [dict(r) for r in self.rules],
                "rows": [{k: r.get(k) for k in keep} for r in self.rows if r["category_id"] is None]}

    def apply(self, updates, hits, dry_run):
        by_id = {r["id"]: r for r in self.rows}
        rules = {r["id"]: r for r in self.rules}
        # work on copies so a dry run leaves the store untouched
        staged, changed = {}, 0
        for u in updates:
            r = by_id.get(u["id"])
            if r is None or r["category_id"] is not None:
                continue
            c = dict(r, tags=list(r["tags"]))
            c["merchant_norm"] = u["merchant_norm"]
            if u["category_id"] is not None:
                c["category_id"] = u["category_id"]
            if u["kind"] is not None:
                c["kind"] = u["kind"]
            if u["owner"] is not None:
                c["owner"] = u["owner"]
            if u["tags"]:
                c["tags"] = sorted(set(c["tags"]) | set(u["tags"]))
            staged[u["id"]] = c
            changed += 1
        if not dry_run:
            for i, c in staged.items():
                by_id[i].update(c)
            for rid, n in hits.items():
                if rid in rules:
                    rules[rid]["hit_count"] += n
        return changed


# ---- driver -------------------------------------------------------------------------------------------
def run(store, cmap, dry_run):
    data = store.load()
    if not data["categories"]:
        raise CategorizeError("categories table is empty: apply db/seed/003_categories.sql first (owner action)")
    plan = build_plan(data, cmap)
    changed = store.apply(plan.updates, plan.hits, dry_run)
    return plan, changed


def _notify(severity, title, body=""):
    """Best-effort Farmhouse mailbox row (tools/mailbox.py). Never raises and never changes this tool's result."""
    try:
        spec = importlib.util.spec_from_file_location(
            "codyhq_mailbox", os.path.join(os.path.dirname(os.path.abspath(__file__)), "mailbox.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.notify("categorizer", severity, title, body)
    except Exception:
        pass


def main(argv=None, store=None, notify=None):
    ap = argparse.ArgumentParser(prog="categorize")
    ap.add_argument("--dry-run", action="store_true", help="run every statement, then ROLLBACK; print counts")
    ap.add_argument("--map", default=DEFAULT_MAP, help="bank label map (committed, non-secret)")
    a = ap.parse_args(argv)
    if notify is None and store is None and not a.dry_run:
        notify = _notify                  # real runs only: a test or a dry run never writes a mailbox row

    def note(*args):
        try:
            if notify:
                notify(*args)
        except Exception:                 # a mailbox problem must never change this tool's result
            pass
    try:
        cmap = load_map(a.map)
        plan, changed = run(store or PsqlStore(), cmap, a.dry_run)
    except CategorizeError as e:
        print("REFUSED: " + str(e), file=sys.stderr)
        note("warn", "Categorizer refused to run", "Check the category map and the categories table.")
        return 2
    except DatabaseError as e:
        print("FAILED: " + str(e), file=sys.stderr)
        note("warn", "Categorizer failed", "The database was unreachable or the update was rolled back.")
        return 1
    print("\n".join(report_lines(plan, changed, a.dry_run)))
    if plan.seen and not a.dry_run:        # nothing uncategorized means nothing to say
        note("info", "%d transactions categorized, %d need review" % (plan.outcome["rule"] + plan.outcome["bank_label"],
                                                                      plan.outcome["unresolved"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
