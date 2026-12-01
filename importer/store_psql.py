"""Postgres store: one psql session as codyhq_app inside the codyhq-postgres container.

The whole import (imports row, transactions, final counts) is ONE transaction: it commits or rolls
back together. --dry-run runs the same statements and ROLLBACKs.

Safety:
- the password is read inside the container from its own env; it never reaches this process.
- psql stderr is captured and NEVER printed (constraint errors can echo row values to the client).
  A failure prints a fixed message only.
- server-side logging is already terse (M1 commit 1); the client verbosity is forced terse as well.
- rows travel on stdin to docker exec: never argv, never a file.
"""
import json
import re
import subprocess
from collections import Counter

from importer.core import ImporterError

CONTAINER = "codyhq-postgres"
INSERT_COLS = ("account_id, import_id, posted_date, status, amount_cents, raw_description, merchant_norm, "
               "kind, owner, source_category, tags, needs_review, review_reason, dedupe_key, occurrence_idx")


def q(value):
    """SQL string literal. standard_conforming_strings is on, so only the quote needs doubling."""
    if value is None:
        return "NULL"
    s = str(value).replace("\x00", "")
    return "'" + s.replace("'", "''") + "'"


def tags_sql(tags):
    if not tags:
        return "'{}'::text[]"
    return "ARRAY[" + ",".join(q(t) for t in tags) + "]::text[]"


def build_script(account_id, adapter_name, file_sha256, filename, rows_read, file_skipped, rows, dry_run):
    """Returns the full psql script. file_skipped: dict reason->count for rows skipped from the file itself."""
    skipped_pre = sum(file_skipped.values())
    notes = json.dumps({"skipped": file_skipped, "mode": "dry-run" if dry_run else "import"}, sort_keys=True)
    out = [
        "\\set VERBOSITY terse",
        "\\set ON_ERROR_STOP on",
        "BEGIN;",
        "INSERT INTO imports (account_id, adapter, file_sha256, filename, rows_read) VALUES "
        f"({int(account_id)}, {q(adapter_name)}, {q(file_sha256)}, {q(filename)}, {int(rows_read)}) "
        "RETURNING id AS imp_id \\gset",
    ]
    if rows:
        values = []
        for r in rows:
            values.append("({acct}, :imp_id, {d}, {st}, {amt}, {desc}, {mn}, {kind}, {own}, {sc}, {tags}, "
                          "{nr}, {rr}, {dk}, {oi})".format(
                              acct=int(account_id), d=q(r.posted_date.isoformat()) if r.posted_date else "NULL",
                              st=q(r.status), amt=int(r.amount_cents), desc=q(r.raw_description),
                              mn=q(r.merchant_norm), kind=q(r.kind), own=q(r.owner), sc=q(r.source_category),
                              tags=tags_sql(r.tags), nr="true" if r.needs_review else "false",
                              rr=q(r.review_reason), dk=q(r.dedupe_key), oi=int(r.occurrence_idx)))
        # Output lines: "c|inserted|skipped|quarantined" and one "q|reason|n|0" per reason among rows
        # that were actually new (a conflicting row is never reported as quarantined).
        out.append(
            "WITH ins AS (INSERT INTO transactions (" + INSERT_COLS + ") VALUES\n" + ",\n".join(values) +
            "\nON CONFLICT (account_id, dedupe_key, occurrence_idx) DO NOTHING RETURNING needs_review, review_reason),\n"
            "upd AS (UPDATE imports SET rows_inserted = (SELECT count(*) FROM ins WHERE NOT needs_review),\n"
            "  rows_quarantined = (SELECT count(*) FROM ins WHERE needs_review),\n"
            f"  rows_skipped = {skipped_pre} + ({len(rows)} - (SELECT count(*) FROM ins)),\n"
            f"  status = 'complete', notes = {q(notes)}\n"
            "WHERE id = :imp_id RETURNING rows_inserted, rows_skipped, rows_quarantined)\n"
            "SELECT 'c', rows_inserted::text, rows_skipped::text, rows_quarantined::text FROM upd\n"
            "UNION ALL\n"
            "SELECT 'q', coalesce(review_reason, 'unknown'), count(*)::text, '0' FROM ins WHERE needs_review "
            "GROUP BY review_reason;")
    else:
        out.append(f"WITH upd AS (UPDATE imports SET rows_skipped = {skipped_pre}, status = 'complete', "
                   f"notes = {q(notes)} WHERE id = :imp_id "
                   "RETURNING rows_inserted, rows_skipped, rows_quarantined)\n"
                   "SELECT 'c', rows_inserted::text, rows_skipped::text, rows_quarantined::text FROM upd;")
    out.append("ROLLBACK;" if dry_run else "COMMIT;")
    return "\n".join(out) + "\n"


class PsqlStore:
    def __init__(self, institution, account_name, runner=None):
        self.institution, self.account_name = institution, account_name
        self._run = runner or self._docker_psql
        self.account_id = None
        self.owner = None

    @staticmethod
    def _docker_psql(sql):
        p = subprocess.run(
            ["docker", "exec", "-i", "-e", "PW_VAR=CODYHQ_APP_PASSWORD", CONTAINER, "sh", "-c",
             'PGPASSWORD="$(printenv "$PW_VAR")" exec psql -X -q -tA -F"|" -v ON_ERROR_STOP=1 '
             '-h codyhq-postgres -U codyhq_app -d codyhq -f -'],
            input=sql.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return p.returncode, p.stdout.decode("utf-8", "replace")

    def account_key(self, fallback):
        """Stable identity for dedupe keys: the accounts.id, not the "Institution/Name" string."""
        if self.account_id is None:
            self.lookup_account()
        return f"account:{self.account_id}"

    def lookup_account(self):
        rc, out = self._run(
            "SELECT id, owner FROM accounts WHERE institution = " + q(self.institution) +
            " AND name = " + q(self.account_name) + " AND active;\n")
        if rc != 0:
            raise ImporterError("database unreachable or access denied (details suppressed)")
        m = re.search(r"^(\d+)\|(cody|partner|joint)$", out, re.M)
        if not m:
            raise ImporterError("account not found or inactive: create it first (owner action)")
        self.account_id, self.owner = int(m.group(1)), m.group(2)
        return self.account_id, self.owner

    def commit(self, account_key, parsed, filename, adapter_name, dry_run):
        if self.account_id is None:
            self.lookup_account()
        safe_name = re.sub(r"\d{4,}", "#", filename)[:200]
        sql = build_script(self.account_id, adapter_name, parsed.file_sha256, safe_name, parsed.rows_read,
                           dict(parsed.skipped), parsed.rows, dry_run)
        rc, out = self._run(sql)
        m = re.search(r"^c\|(\d+)\|(\d+)\|(\d+)$", out, re.M)
        if rc != 0 or not m:
            raise ImporterError("import failed and was rolled back (details suppressed)")
        inserted, skipped_total, quarantined = (int(g) for g in m.groups())
        conflicts = skipped_total - sum(parsed.skipped.values())
        new_q = Counter({k: int(n) for k, n in re.findall(r"^q\|([a-z_]+)\|(\d+)\|0$", out, re.M)})
        return inserted, quarantined, conflicts, new_q
