"""Data access behind a small interface. The service talks only to a Store; PgStore (pg.py) is the real one and MemoryStore
below is the in-memory fake the unit tests use, so nothing here needs Postgres to be tested.

Everything the API may write is in this interface and nowhere else: records (create, update, soft delete), the audit trail of
those three actions (no content) and the mailbox read mark. There is deliberately no delete and no other table.
"""
from __future__ import annotations

import datetime
import threading
import uuid
from typing import Any, Dict, List, Optional, Tuple


class NotFound(Exception):
    pass


class StoreError(Exception):
    """The store is unavailable or failed. Never carries SQL, parameters or credentials."""


class Store:
    def ping(self) -> bool:
        raise NotImplementedError

    def list(self, collection: str, q: str, limit: int, offset: int, sort: Optional[str]) -> Tuple[List[Dict[str, Any]], int]:
        raise NotImplementedError

    def get(self, collection: str, rid: str) -> Dict[str, Any]:
        raise NotImplementedError

    def create(self, collection: str, data: Dict[str, Any], search_text: str) -> Dict[str, Any]:
        raise NotImplementedError

    def update(self, collection: str, rid: str, data: Dict[str, Any], search_text: str) -> Dict[str, Any]:
        raise NotImplementedError

    def soft_delete(self, collection: str, rid: str) -> None:
        raise NotImplementedError

    def mailbox(self, limit: int, unread_only: bool) -> List[Dict[str, Any]]:
        raise NotImplementedError

    def mailbox_mark_read(self, mid: int) -> Dict[str, Any]:
        raise NotImplementedError


def valid_uuid(s: str) -> bool:
    try:
        return str(uuid.UUID(s)) == s.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class MemoryStore(Store):
    """Behaves like PgStore for the cases the tests care about: soft delete, search over the search text, audit without
    content, mark-read. `fail` makes every call raise StoreError (an outage)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rows: Dict[str, Dict[str, Any]] = {}
        self.audit: List[Dict[str, str]] = []
        self.mail: List[Dict[str, Any]] = []
        self.fail = False
        self.writes = 0

    def _check(self) -> None:
        if self.fail:
            raise StoreError("unavailable")

    def ping(self) -> bool:
        return not self.fail

    def add_mail(self, mid: int, title: str = "synthetic", severity: str = "info", read: bool = False) -> None:
        self.mail.append({"id": mid, "ts": _now(), "source": "synthetic", "severity": severity, "title": title,
                          "body_scrubbed": "", "read_at": _now() if read else None, "link": None})

    @staticmethod
    def _pub(r: Dict[str, Any]) -> Dict[str, Any]:
        return {"id": r["id"], "collection": r["collection"], "data": dict(r["data"]), "created_at": r["created_at"], "updated_at": r["updated_at"]}

    def list(self, collection, q, limit, offset, sort):
        self._check()
        with self.lock:
            rows = [r for r in self.rows.values() if r["collection"] == collection and r["deleted_at"] is None]
            if q:
                words = [w for w in q.lower().split() if w]
                rows = [r for r in rows if all(w in r["search"].lower() for w in words)]
            rows.sort(key=lambda r: (r["created_at"], r["id"]), reverse=True)
            if sort:
                rows.sort(key=lambda r: str(r["data"].get(sort, "")), reverse=True)
            total = len(rows)
            return [self._pub(r) for r in rows[offset:offset + limit]], total

    def get(self, collection, rid):
        self._check()
        with self.lock:
            r = self.rows.get(rid)
            if not r or r["collection"] != collection or r["deleted_at"] is not None:
                raise NotFound()
            return self._pub(r)

    def create(self, collection, data, search_text):
        self._check()
        with self.lock:
            rid = str(uuid.uuid4())
            now = _now()
            self.rows[rid] = {"id": rid, "collection": collection, "data": dict(data), "search": search_text, "created_at": now,
                              "updated_at": now, "deleted_at": None}
            self.audit.append({"collection": collection, "record_id": rid, "action": "create"})
            self.writes += 1
            return self._pub(self.rows[rid])

    def update(self, collection, rid, data, search_text):
        self._check()
        with self.lock:
            r = self.rows.get(rid)
            if not r or r["collection"] != collection or r["deleted_at"] is not None:
                raise NotFound()
            r["data"], r["search"], r["updated_at"] = dict(data), search_text, _now()
            self.audit.append({"collection": collection, "record_id": rid, "action": "update"})
            self.writes += 1
            return self._pub(r)

    def soft_delete(self, collection, rid):
        self._check()
        with self.lock:
            r = self.rows.get(rid)
            if not r or r["collection"] != collection or r["deleted_at"] is not None:
                raise NotFound()
            r["deleted_at"] = r["updated_at"] = _now()
            self.audit.append({"collection": collection, "record_id": rid, "action": "delete"})
            self.writes += 1

    def mailbox(self, limit, unread_only):
        self._check()
        with self.lock:
            rows = [m for m in self.mail if not unread_only or m["read_at"] is None]
            return [dict(m) for m in sorted(rows, key=lambda m: m["id"], reverse=True)[:limit]]

    def mailbox_mark_read(self, mid):
        self._check()
        with self.lock:
            for m in self.mail:
                if m["id"] == mid:
                    if m["read_at"] is None:
                        m["read_at"] = _now()
                        self.writes += 1
                    return dict(m)
            raise NotFound()
