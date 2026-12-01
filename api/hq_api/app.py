"""The Cody HQ API: a small WSGI app. Browser -> nginx -> here; the browser never talks to Postgres or n8n.

Trust boundary: there is NO authentication token. The tailnet is the boundary (the site is published on the Tailscale address
only). So the service defends against the things a tailnet does not stop: a malicious web page in the user's own browser
(cross-site requests, DNS rebinding) and plain mistakes. Reads are open on the tailnet; every write needs
`X-HQ-Client: web` and an Origin that is the same host as the request, and the Host header must look like an address or
tailnet name, not an arbitrary domain. A hook (`identity`) can read Tailscale identity headers later.

The write exception: this service writes ONLY notebook records (insert, update, soft delete) and the mailbox read mark. It calls
no external service. See docs/API.md.
"""
from __future__ import annotations

import ipaddress
import json
import re
import sys
import time
import uuid
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import parse_qs, urlsplit

from .ratelimit import RateLimiter
from .schema import Collection, ValidationError
from .store import NotFound, Store, StoreError, valid_uuid

MAX_BODY = 32768
JSON_CT = re.compile(r"^application/json(\s*;\s*charset=utf-8)?$", re.I)
STATUS = {200: "OK", 201: "Created", 400: "Bad Request", 403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
          411: "Length Required", 413: "Payload Too Large", 415: "Unsupported Media Type", 421: "Misdirected Request",
          429: "Too Many Requests", 500: "Internal Server Error", 503: "Service Unavailable"}


class Config:
    def __init__(self, homestead_file: str = "", homestead_example: str = "", read_per_min: int = 240, write_per_min: int = 60,
                 trust_proxy: bool = True, trust_tailscale_headers: bool = False, allowed_hosts: Optional[List[str]] = None,
                 log: Optional[Callable[[Dict[str, Any]], None]] = None) -> None:
        self.homestead_file = homestead_file
        self.homestead_example = homestead_example
        self.read_per_min = read_per_min
        self.write_per_min = write_per_min
        self.trust_proxy = trust_proxy
        self.trust_tailscale_headers = trust_tailscale_headers
        self.allowed_hosts = allowed_hosts            # None: the default policy (addresses, localhost, tailnet names)
        self.log = log or _stderr_log


def _stderr_log(entry: Dict[str, Any]) -> None:
    sys.stderr.write(json.dumps(entry, separators=(",", ":")) + "\n")
    sys.stderr.flush()


class HttpError(Exception):
    def __init__(self, status: int, code: str, fields: Optional[List[Dict[str, str]]] = None, headers: Optional[List[Tuple[str, str]]] = None):
        super().__init__(code)
        self.status, self.code, self.fields, self.headers = status, code, fields, headers or []


# ---- request guards ---------------------------------------------------------------------------------------------------
def host_ok(host: str, allowed: Optional[List[str]]) -> bool:
    """Reject a Host header that is not ours. Blocks DNS rebinding: a page on evil.example whose name resolves to the tailnet
    address would arrive with Host: evil.example. Default: an IP literal, localhost, a single-label tailnet short name, or *.ts.net."""
    if not host or len(host) > 255:
        return False
    if allowed is not None:
        return host.lower() in [a.lower() for a in allowed]
    h = host.lower()
    if h.startswith("["):
        name = h[1:h.find("]")] if "]" in h else ""
    else:
        name = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name == "localhost" or name.endswith(".ts.net") or ("." not in name and re.fullmatch(r"[a-z0-9-]{1,63}", name) is not None)


def origin_same_host(origin: str, host: str) -> bool:
    try:
        p = urlsplit(origin)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc) and p.netloc.lower() == host.lower() and not p.path.strip("/") and not p.query


def identity(environ: Dict[str, Any], enabled: bool) -> Optional[str]:
    """Hook for later: who is calling. With `tailscale serve` in front, Tailscale sets Tailscale-User-Login; behind plain nginx
    the header is only trustworthy if nginx sets it from a source it trusts. Off by default and used only for the log line."""
    if not enabled:
        return None
    v = environ.get("HTTP_TAILSCALE_USER_LOGIN", "")
    return v[:80] if re.fullmatch(r"[A-Za-z0-9@._+-]{1,80}", v or "") else None


def _int(q: Dict[str, List[str]], name: str, default: int, lo: int, hi: int) -> int:
    v = q.get(name)
    if not v:
        return default
    if len(v) != 1 or not re.fullmatch(r"\d{1,9}", v[0]):
        raise HttpError(400, "bad_query", [{"field": name, "code": "not_an_integer"}])
    n = int(v[0])
    if not lo <= n <= hi:
        raise HttpError(400, "bad_query", [{"field": name, "code": "out_of_range"}])
    return n


# ---- the app ----------------------------------------------------------------------------------------------------------
def make_app(store: Store, collections: Dict[str, Collection], config: Optional[Config] = None):
    cfg = config or Config()
    reads = RateLimiter(cfg.read_per_min, max(20, cfg.read_per_min // 4))
    writes = RateLimiter(cfg.write_per_min, max(10, cfg.write_per_min // 4))

    def respond(start_response, status: int, body: Any, extra: Optional[List[Tuple[str, str]]] = None) -> List[bytes]:
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"),
                   ("X-Content-Type-Options", "nosniff")] + (extra or [])
        start_response("%d %s" % (status, STATUS.get(status, "Status")), headers)
        return [raw]

    def read_body(environ) -> Any:
        ct = environ.get("CONTENT_TYPE", "")
        if not JSON_CT.match(ct.strip()):
            raise HttpError(415, "json_required")
        cl = environ.get("CONTENT_LENGTH", "")
        if not cl:
            raise HttpError(411, "length_required")
        if not re.fullmatch(r"\d{1,9}", cl):
            raise HttpError(400, "bad_length")
        n = int(cl)
        if n > MAX_BODY:
            raise HttpError(413, "too_large")
        raw = environ["wsgi.input"].read(n)
        if len(raw) != n:
            raise HttpError(400, "bad_body")

        def no_constants(_: str) -> Any:
            raise ValueError("constant")
        try:
            return json.loads(raw.decode("utf-8"), parse_constant=no_constants)
        except (ValueError, UnicodeDecodeError, RecursionError):
            raise HttpError(400, "bad_json")

    def csrf_guard(environ) -> None:
        if environ.get("HTTP_X_HQ_CLIENT") != "web":
            raise HttpError(403, "client_header_required")
        host = environ.get("HTTP_HOST", "")
        origin = environ.get("HTTP_ORIGIN", "")
        if not origin or not origin_same_host(origin, host):
            raise HttpError(403, "cross_origin")
        sfs = environ.get("HTTP_SEC_FETCH_SITE")
        if sfs and sfs not in ("same-origin", "none"):
            raise HttpError(403, "cross_origin")

    def collection_or_404(name: str) -> Collection:
        c = collections.get(name)
        if c is None:
            raise HttpError(404, "unknown_collection")
        return c

    def homestead() -> Dict[str, Any]:
        """Coordinates for the local sun and moon calculation. From the gitignored config/homestead.local.json, else the
        committed placeholder (flagged), else not configured. Read from disk, validated, never written."""
        for path, placeholder in ((cfg.homestead_file, False), (cfg.homestead_example, True)):
            if not path:
                continue
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    raw = json.load(fh)
                lat, lon, tz = raw["lat"], raw["lon"], raw["timeZone"]
                if (isinstance(lat, bool) or isinstance(lon, bool) or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float))
                        or not -90 <= lat <= 90 or not -180 <= lon <= 180 or not isinstance(tz, str)
                        or not re.fullmatch(r"[A-Za-z0-9_+\-/]{1,64}", tz)):
                    continue
                return {"configured": True, "placeholder": placeholder, "name": str(raw.get("name", ""))[:60], "lat": lat, "lon": lon, "timeZone": tz}
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return {"configured": False, "placeholder": False}

    def route(environ, method: str, path: str) -> Tuple[int, Any]:
        q = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True, max_num_fields=10)
        parts = [p for p in path.split("/") if p]            # ['api', ...]
        if not parts or parts[0] != "api":
            raise HttpError(404, "not_found")
        parts = parts[1:]
        if parts == ["health"]:
            allow(method, "GET")
            up = store.ping()
            return 200, {"status": "ok" if up else "degraded", "db": "up" if up else "down"}
        if parts == ["collections"]:
            allow(method, "GET")
            return 200, {"collections": [c.public() for c in collections.values()]}
        if parts == ["homestead"]:
            allow(method, "GET")
            return 200, homestead()
        if parts == ["mailbox"]:
            allow(method, "GET")
            limit = _int(q, "limit", 50, 1, 200)
            unread = q.get("unread", ["0"])[0] in ("1", "true")
            return 200, {"messages": store.mailbox(limit, unread)}
        if len(parts) == 3 and parts[0] == "mailbox" and parts[2] == "read":
            allow(method, "POST")
            if not re.fullmatch(r"\d{1,12}", parts[1]):
                raise HttpError(404, "not_found")
            csrf_guard(environ)
            return 200, {"message": store.mailbox_mark_read(int(parts[1]))}
        if len(parts) >= 2 and parts[0] == "notebook" and len(parts) <= 3:
            col = collection_or_404(parts[1])
            if len(parts) == 2:
                if method == "GET":
                    term = (q.get("q", [""])[0]).strip()
                    if len(term) > 200:
                        raise HttpError(400, "bad_query", [{"field": "q", "code": "too_long"}])
                    limit, offset = _int(q, "limit", 25, 1, 100), _int(q, "offset", 0, 0, 100000)
                    rows, total = store.list(col.name, term, limit, offset, col.sort)
                    return 200, {"collection": col.name, "total": total, "limit": limit, "offset": offset, "records": rows}
                allow(method, "GET, POST")
                csrf_guard(environ)
                data = col.validate(read_body(environ))
                rec = store.create(col.name, data, col.search_text(data))
                return 201, {"record": rec}
            rid = parts[2]
            if not valid_uuid(rid):
                raise HttpError(404, "not_found")
            if method == "GET":
                return 200, {"record": store.get(col.name, rid)}
            allow(method, "GET, PATCH, DELETE")
            csrf_guard(environ)
            if method == "DELETE":
                store.soft_delete(col.name, rid)
                return 200, {"deleted": True}
            patch = read_body(environ)
            if not isinstance(patch, dict) or not patch:
                raise HttpError(400, "validation", [{"field": "_", "code": "empty_or_not_an_object"}])
            current = store.get(col.name, rid)
            merged = dict(current["data"])
            for k, v in patch.items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            data = col.validate(merged)
            return 200, {"record": store.update(col.name, rid, data, col.search_text(data))}
        raise HttpError(404, "not_found")

    def allow(method: str, allowed: str) -> None:
        if method not in [a.strip() for a in allowed.split(",")]:
            raise HttpError(405, "method_not_allowed", headers=[("Allow", allowed)])

    def app(environ, start_response):
        t0 = time.monotonic()
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "/")
        rid = uuid.uuid4().hex[:12]
        ip = (environ.get("HTTP_X_REAL_IP") if cfg.trust_proxy and environ.get("HTTP_X_REAL_IP") else environ.get("REMOTE_ADDR", "?")) or "?"
        status = 500
        try:
            try:
                if not host_ok(environ.get("HTTP_HOST", ""), cfg.allowed_hosts):
                    raise HttpError(421, "bad_host")
                wait = (reads if method in ("GET", "HEAD") else writes).take(ip[:64])
                if wait > 0:
                    raise HttpError(429, "rate_limited", headers=[("Retry-After", str(max(1, int(wait + 0.999))))])
                status, body = route(environ, method, path)
                return respond(start_response, status, body)
            except HttpError as e:
                status = e.status
                err: Dict[str, Any] = {"code": e.code}
                if e.fields:
                    err["fields"] = e.fields
                return respond(start_response, e.status, {"error": err}, e.headers)
            except ValidationError as e:
                status = 400
                return respond(start_response, 400, {"error": {"code": "validation", "fields": e.errors}})
            except NotFound:
                status = 404
                return respond(start_response, 404, {"error": {"code": "not_found"}})
            except StoreError:
                status = 503
                return respond(start_response, 503, {"error": {"code": "unavailable"}})
            except Exception:
                # Never echo or log the exception text: it can hold SQL, parameters or paths. The class name is enough.
                status = 500
                cfg.log({"event": "unhandled", "id": rid, "type": sys.exc_info()[0].__name__ if sys.exc_info()[0] else "?"})
                return respond(start_response, 500, {"error": {"code": "internal", "id": rid}})
        finally:
            entry = {"t": int(time.time()), "id": rid, "m": method, "p": path[:120], "s": status, "ms": int((time.monotonic() - t0) * 1000), "ip": ip[:45]}
            who = identity(environ, cfg.trust_tailscale_headers)
            if who:
                entry["who"] = who
            cfg.log(entry)

    return app
