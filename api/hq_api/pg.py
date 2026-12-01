"""The real Store, over Postgres as the codyhq_api role. Every statement here is something that role is granted
(db/migrations/004_notebook.sql, proven by tests/api/roles_api.sh); anything else would fail in the database even if this
file were wrong. psycopg is imported lazily so the unit tests (which use MemoryStore) do not need it installed.

Errors are mapped to NotFound or StoreError. Driver messages can contain SQL or parameter values, so they are never kept,
logged or returned: only the class of failure leaves this module.
"""
from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional, Tuple

from .store import NotFound, Store, StoreError, valid_uuid

REC_COLS = "id, collection, data, created_at, updated_at"


def _iso(ts: Any) -> Optional[str]:
    return ts.astimezone(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if ts else None


def _rec(row: Tuple[Any, ...]) -> Dict[str, Any]:
    return {"id": str(row[0]), "collection": row[1], "data": row[2], "created_at": _iso(row[3]), "updated_at": _iso(row[4])}


class PgStore(Store):
    def __init__(self, host: str, port: int, dbname: str, user: str, password: str) -> None:
        self._conninfo_args = dict(host=host, port=port, dbname=dbname, user=user, password=password, connect_timeout=3,
                                   application_name="codyhq-api")

    def _connect(self):
        try:
            import psycopg
            from psycopg.conninfo import make_conninfo
            return psycopg.connect(make_conninfo(**self._conninfo_args))
        except Exception:                         # driver text may hold the DSN: drop it
            raise StoreError("unavailable") from None

    def _run(self, fn):
        conn = self._connect()
        try:
            with conn:                           # one transaction: commit on success, rollback on any error
                with conn.cursor() as cur:
                    return fn(cur)
        except (NotFound, StoreError):
            raise
        except Exception:
            raise StoreError("failed") from None
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def ping(self) -> bool:
        try:
            self._run(lambda cur: cur.execute("SELECT 1"))
            return True
        except StoreError:
            return False

    def list(self, collection, q, limit, offset, sort):
        def go(cur):
            where = "collection = %s AND deleted_at IS NULL"
            args: List[Any] = [collection]
            order = "created_at DESC"
            if q:
                where += " AND search @@ websearch_to_tsquery('english', %s)"
                args.append(q)
                order = "ts_rank(search, websearch_to_tsquery('english', %s)) DESC, created_at DESC"
                rank_args = [q]
            elif sort:
                order = "data ->> (%s::text) DESC NULLS LAST, created_at DESC"
                rank_args = [sort]
            else:
                rank_args = []
            cur.execute("SELECT count(*) FROM notebook_records WHERE " + where, args)
            total = cur.fetchone()[0]
            cur.execute("SELECT " + REC_COLS + " FROM notebook_records WHERE " + where + " ORDER BY " + order + " LIMIT %s OFFSET %s",
                        args + rank_args + [limit, offset])
            return [_rec(r) for r in cur.fetchall()], total
        return self._run(go)

    def get(self, collection, rid):
        if not valid_uuid(rid):
            raise NotFound()

        def go(cur):
            cur.execute("SELECT " + REC_COLS + " FROM notebook_records WHERE id = %s AND collection = %s AND deleted_at IS NULL", (rid, collection))
            r = cur.fetchone()
            if not r:
                raise NotFound()
            return _rec(r)
        return self._run(go)

    def create(self, collection, data, search_text):
        from psycopg.types.json import Jsonb

        def go(cur):
            cur.execute("INSERT INTO notebook_records (collection, data, search) VALUES (%s, %s, to_tsvector('english', %s)) RETURNING " + REC_COLS,
                        (collection, Jsonb(data), search_text))
            rec = _rec(cur.fetchone())
            cur.execute("INSERT INTO notebook_audit (collection, record_id, action) VALUES (%s, %s, 'create')", (collection, rec["id"]))
            return rec
        return self._run(go)

    def update(self, collection, rid, data, search_text):
        if not valid_uuid(rid):
            raise NotFound()
        from psycopg.types.json import Jsonb

        def go(cur):
            cur.execute("UPDATE notebook_records SET data = %s, search = to_tsvector('english', %s), updated_at = now() "
                        "WHERE id = %s AND collection = %s AND deleted_at IS NULL RETURNING " + REC_COLS,
                        (Jsonb(data), search_text, rid, collection))
            r = cur.fetchone()
            if not r:
                raise NotFound()
            cur.execute("INSERT INTO notebook_audit (collection, record_id, action) VALUES (%s, %s, 'update')", (collection, rid))
            return _rec(r)
        return self._run(go)

    def soft_delete(self, collection, rid):
        if not valid_uuid(rid):
            raise NotFound()

        def go(cur):
            cur.execute("UPDATE notebook_records SET deleted_at = now(), updated_at = now() "
                        "WHERE id = %s AND collection = %s AND deleted_at IS NULL RETURNING id", (rid, collection))
            if not cur.fetchone():
                raise NotFound()
            cur.execute("INSERT INTO notebook_audit (collection, record_id, action) VALUES (%s, %s, 'delete')", (collection, rid))
        self._run(go)

    def mailbox(self, limit, unread_only):
        def go(cur):
            cur.execute("SELECT id, ts, source, severity, title, body_scrubbed, read_at, link FROM mailbox "
                        + ("WHERE read_at IS NULL " if unread_only else "") + "ORDER BY ts DESC LIMIT %s", (limit,))
            return [_mail(r) for r in cur.fetchall()]
        return self._run(go)

    def mailbox_mark_read(self, mid):
        def go(cur):
            cur.execute("UPDATE mailbox SET read_at = COALESCE(read_at, now()) WHERE id = %s "
                        "RETURNING id, ts, source, severity, title, body_scrubbed, read_at, link", (mid,))
            r = cur.fetchone()
            if not r:
                raise NotFound()
            return _mail(r)
        return self._run(go)


def _mail(r: Tuple[Any, ...]) -> Dict[str, Any]:
    return {"id": r[0], "ts": _iso(r[1]), "source": r[2], "severity": r[3], "title": r[4], "body_scrubbed": r[5], "read_at": _iso(r[6]), "link": r[7]}
