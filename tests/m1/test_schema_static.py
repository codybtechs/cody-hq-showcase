#!/usr/bin/env python3
"""Static checks over db/migrations/*.sql. No database needed; runs anywhere.

This proves the *files* follow the schema rules. It does NOT prove the SQL is valid Postgres or that
the live grants match: that is tests/m1/roles_schema.sh on the VPS.

Run:  python3 -I -B tests/m1/test_schema_static.py
"""
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIG = Path(os.environ.get("MIGRATIONS_DIR") or REPO / "db" / "migrations")

# Columns the app role must never be able to UPDATE (evidence, identity, budget ceilings).
IMMUTABLE = {
    "transactions": {"id", "account_id", "raw_description", "source_category", "dedupe_key",
                     "occurrence_idx", "created_at",
                     # inputs to dedupe_key: updating them would freeze the key and allow duplicates
                     "import_id", "posted_date", "status", "amount_cents"},
    "payload_log": {"id", "ts", "purpose", "payload", "bytes", "model"},
    "agents": {"id", "slug", "name", "budget_cents_month", "model_tier", "department_id"},
    "settings": {"key"},
    # suggestion content is evidence; only the review status moves
    "category_suggestions": {"id", "transaction_id", "category_id", "kind", "confidence", "rationale", "model",
                             "payload_log_id", "created_at"},
    # a record never changes identity, collection or birth time; the API may only change its content and soft-delete it
    "notebook_records": {"id", "collection", "created_at"},
    # what a biller said in an email is evidence; only the payment link and the review flag move (docs/BILLS.md)
    "bills": {"id", "gmail_message_id", "biller", "kind", "amount_cents", "minimum_cents", "due_date", "event_date",
              "created_at"},
}
# The HQ API's own role and the ONLY things it may touch (the deliberate write exception, docs/API.md).
API_GRANTS = {
    ("SELECT", None, "notebook_records"), ("INSERT", None, "notebook_records"),
    ("UPDATE", ("data", "deleted_at", "search", "updated_at"), "notebook_records"),
    ("INSERT", None, "notebook_audit"),
    ("SELECT", None, "mailbox"), ("UPDATE", ("read_at",), "mailbox"),
}
# 0..1 model scores are not money. Everything else float-like is still rejected.
NUMERIC_OK = {"category_suggestions.confidence"}
BANNED_COLUMN = re.compile(r"(account_?n(um|o|umber)|acct_?n|card_?n(um|o|umber)|routing|\bssn\b|\bpan\b|iban)", re.I)
MONEY_COL = re.compile(r"(_cents|_micro)$")
FAILS = 0


def ok(label):
    print(f"PASS  {label}")


def bad(label):
    global FAILS
    FAILS += 1
    print(f"FAIL  {label}")


def check(label, cond):
    ok(label) if cond else bad(label)


def split_statements(sql):
    sql = re.sub(r"--[^\n]*", "", sql)
    return [s.strip() for s in sql.split(";") if s.strip()]


def split_top(s):
    """Split on commas that are not inside parentheses."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        out.append("".join(cur).strip())
    return out


files = sorted(MIG.glob("*.sql"))
check("at least one migration present", len(files) > 0)

tables = {}      # name -> {col: type}
pk = {}          # name -> bool
grants = []      # (priv, cols|None, table, role)
revokes = []     # (priv, table, role)
other_dml = []

for f in files:
    for st in split_statements(f.read_text(encoding="utf-8")):
        u = re.sub(r"\s+", " ", st)
        m = re.match(r"CREATE TABLE (\w+) \((.*)\)$", u, re.I | re.S)
        if m:
            name, body = m.group(1), m.group(2)
            cols, has_pk = {}, False
            for item in split_top(st[st.index("(") + 1: st.rindex(")")]):
                item = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", item)).strip()
                if re.match(r"(PRIMARY KEY|UNIQUE|CHECK|FOREIGN KEY|CONSTRAINT)\b", item, re.I):
                    if re.match(r"PRIMARY KEY", item, re.I):
                        has_pk = True
                    continue
                cm = re.match(r"(\w+) ([a-z_]+(?:\[\])?)", item, re.I)
                if cm:
                    cols[cm.group(1)] = cm.group(2).lower()
                    if re.search(r"PRIMARY KEY", item, re.I):
                        has_pk = True
            tables[name] = cols
            pk[name] = has_pk
            continue
        m = re.match(r"GRANT (.+?) ON (.+?) TO (.+)$", u, re.I)
        if m:
            privs, tbls, roles = m.groups()
            for role in [r.strip() for r in roles.split(",")]:
                for t in [t.strip() for t in tbls.split(",")]:
                    for p in split_top(privs):
                        pm = re.match(r"(SELECT|INSERT|UPDATE|DELETE|TRUNCATE|REFERENCES|TRIGGER|ALL)(?: \((.*)\))?$", p.strip(), re.I)
                        if not pm:
                            bad(f"unparseable grant privilege: {p!r}")
                            continue
                        cols = [c.strip() for c in pm.group(2).split(",")] if pm.group(2) else None
                        grants.append((pm.group(1).upper(), cols, t, role))
            continue
        m = re.match(r"REVOKE (\w+) ON (\w+) FROM (\w+)$", u, re.I)
        if m:
            revokes.append((m.group(1).upper(), m.group(2), m.group(3)))
            continue
        if re.match(r"(CREATE (UNIQUE )?INDEX|ALTER TABLE|COMMENT ON)\b", u, re.I):
            continue
        other_dml.append(u.split(" ")[0].upper())

check(f"{len(tables)} table(s) parsed", len(tables) > 0)
check("migrations contain only DDL and grants (no INSERT/UPDATE/DELETE/COPY: no data in migrations)",
      not other_dml)
check("every table has a primary key", all(pk.values()))

banned = [f"{t}.{c}" for t, cols in tables.items() for c in cols if BANNED_COLUMN.search(c)]
check("no column named like an account/card number" + (f" (found: {', '.join(banned)})" if banned else ""), not banned)

FLOATY = ("numeric", "decimal", "real", "double", "money", "float")
bad_money = [f"{t}.{c}" for t, cols in tables.items() for c, ty in cols.items()
             if f"{t}.{c}" not in NUMERIC_OK
             and ((MONEY_COL.search(c) and ty not in ("integer", "bigint")) or ty in FLOATY)]
check("money columns are integer/bigint cents; no float/numeric/money types"
      + (f" (found: {', '.join(bad_money)})" if bad_money else ""), not bad_money)

# ---- grants ---------------------------------------------------------------------------------------
check("grants only to codyhq_app, codyhq_ro or codyhq_api", all(r in ("codyhq_app", "codyhq_ro", "codyhq_api") for _, _, _, r in grants))
api_got = {(p, tuple(sorted(cols)) if cols else None, t) for p, cols, t, r in grants if r == "codyhq_api"}
if any(r == "codyhq_api" for _, _, _, r in grants):
    check("codyhq_api is granted exactly the notebook write exception and nothing else", api_got == API_GRANTS)
    check("codyhq_api has no SELECT on notebook_audit and no INSERT on mailbox (audit is write-only, mailbox is read + mark-read)",
          ("SELECT", None, "notebook_audit") not in api_got and ("INSERT", None, "mailbox") not in api_got)
    check("codyhq_api never touches money or account tables",
          not (api_got and {t for _, _, t in api_got} & {"transactions", "accounts", "categories", "merchant_rules", "imports",
                                                          "payload_log", "settings", "statement_balances", "category_suggestions"}))
    check("notebook tables are not granted to codyhq_app (the notebook is written only through the API role)",
          not any(r == "codyhq_app" and t in ("notebook_records", "notebook_audit") for _, _, t, r in grants))
check("no DELETE / TRUNCATE / ALL / TRIGGER / REFERENCES grant anywhere",
      not any(p in ("DELETE", "TRUNCATE", "ALL", "TRIGGER", "REFERENCES") for p, _, _, _ in grants))
check("codyhq_ro is never granted anything but SELECT",
      all(p == "SELECT" for p, _, _, r in grants if r == "codyhq_ro"))
check("every granted table exists in these migrations", all(t in tables for _, _, t, _ in grants))

granted_tables = {t for _, _, t, r in grants if r in ("codyhq_app", "codyhq_api")}
missing = sorted(set(tables) - granted_tables)
check("every table has an explicit grant decision (codyhq_app, or codyhq_api for the notebook)"
      + (f" (undecided: {', '.join(missing)})" if missing else ""), not missing)

for p, cols, t, r in grants:
    if p == "UPDATE":
        check(f"{t}: app UPDATE is column-level (not table-wide)", cols is not None)
        if cols is not None:
            check(f"{t}: UPDATE columns all exist", all(c in tables.get(t, {}) for c in cols))
            frozen = IMMUTABLE.get(t, set())
            check(f"{t}: UPDATE excludes immutable columns", not (set(cols) & frozen))

TX_UPDATE_EXPECTED = {"merchant_norm", "category_id", "kind", "owner", "transfer_pair_id", "tags",
                      "needs_review", "review_reason"}
if "transactions" in tables:
    got = {c for p, cs, t, r in grants if p == "UPDATE" and t == "transactions" and r == "codyhq_app" for c in (cs or [])}
    check("transactions: app UPDATE set is exactly the 8 classification columns", got == TX_UPDATE_EXPECTED)

if "bills" in tables:
    got = {c for p, cs, t, r in grants if p == "UPDATE" and t == "bills" and r == "codyhq_app" for c in (cs or [])}
    check("bills: app UPDATE set is exactly paid_by, needs_review, review_reason",
          got == {"paid_by", "needs_review", "review_reason"})
    check("bills: one row per Gmail message is enforced by the database",
          re.search(r"gmail_message_id text NOT NULL UNIQUE", " ".join(f.read_text(encoding="utf-8") for f in files)) is not None)

if "payload_log" in tables:
    check("payload_log: SELECT revoked from codyhq_ro", ("SELECT", "payload_log", "codyhq_ro") in revokes)
    check("payload_log: ro is not granted anything",
          not any(t == "payload_log" and r == "codyhq_ro" for _, _, t, r in grants))
    check("payload_log: app has INSERT",
          any(p == "INSERT" and t == "payload_log" and r == "codyhq_app" for p, _, t, r in grants))
    pl_upd = [c for p, cs, t, r in grants if p == "UPDATE" and t == "payload_log" for c in (cs or [])]
    check("payload_log: payload text is append-only (never updatable)", "payload" not in pl_upd)

if "transactions" in tables:
    check("transactions: dedupe uniqueness is enforced by the database",
          "UNIQUE (account_id, dedupe_key, occurrence_idx)" in re.sub(r"\s+", " ", " ".join(f.read_text(encoding="utf-8") for f in files)))

if "category_suggestions" in tables:
    def app_cols(priv):
        return sorted(c for pp, cs_, t, r in grants if pp == priv and t == "category_suggestions"
                      and r == "codyhq_app" for c in (cs_ or ["*"]))
    check("category_suggestions: app UPDATE set is exactly status and reviewed_at",
          app_cols("UPDATE") == ["reviewed_at", "status"])
    check("category_suggestions: app has SELECT and INSERT, ro has SELECT",
          app_cols("SELECT") == ["*"] and app_cols("INSERT") == ["*"] and
          any(p == "SELECT" and t == "category_suggestions" and r == "codyhq_ro" for p, _, t, r in grants))
    flat = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", " ".join(f.read_text(encoding="utf-8") for f in files)))
    check("category_suggestions: kind, confidence 0..1, rationale <= 120, status and (transaction, model) are DB rules",
          "confidence >= 0 AND confidence <= 1" in flat and "length(rationale) <= 120" in flat and
          "status IN ('pending','accepted','rejected')" in flat and "UNIQUE (transaction_id, model)" in flat and
          "REFERENCES payload_log(id)" in flat)
    check("merchant_rules.amount_sign is a nullable positive/negative CHECK column",
          "ALTER TABLE merchant_rules ADD COLUMN amount_sign text CHECK (amount_sign IN ('positive','negative'))" in flat)
    rule_upd = {c for p, cs_, t, r in grants if p == "UPDATE" and t == "merchant_rules" for c in (cs_ or [])}
    check("merchant_rules: app UPDATE is still only hit_count (sign and pattern are write-once)",
          rule_upd == {"hit_count"})

if "notebook_records" in tables:
    flat_all = re.sub(r"\s+", " ", re.sub(r"--[^\n]*", "", " ".join(f.read_text(encoding="utf-8") for f in files)))
    check("notebook_records: collection name, object-only data and a 16 KB cap are database rules",
          "collection ~ '^[a-z][a-z0-9_]{0,31}$'" in flat_all and "jsonb_typeof(data) = 'object'" in flat_all
          and "octet_length(data::text) <= 16384" in flat_all)
    check("notebook_records: soft delete column, GIN search index, live index",
          "deleted_at timestamptz" in flat_all and "USING gin (search)" in flat_all and "WHERE deleted_at IS NULL" in flat_all)
    check("notebook_audit holds no record content (only collection, record id, action, time)",
          tables.get("notebook_audit", {}).keys() == {"id", "at", "collection", "record_id", "action"})
    check("notebook_audit: action is create, update or delete", "action IN ('create','update','delete')" in flat_all)

print("----")
if FAILS == 0:
    print("ALL PASSED")
else:
    print(f"{FAILS} FAILED")
    sys.exit(1)
