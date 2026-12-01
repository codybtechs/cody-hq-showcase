#!/usr/bin/env python3
"""The API over an in-memory store: endpoints, validation errors, CSRF guard, soft delete, rate limit, outage handling, and a
static scan proving what the code can touch. No Postgres, no network. Synthetic data only."""
import json
import os
import re
import unittest

from _h import GOOD, HOST, ROOT, call, new_app, sit
from hq_api.app import Config, host_ok, identity, make_app, origin_same_host
from hq_api.ratelimit import RateLimiter
from hq_api.store import MemoryStore

BASE = "/api/notebook/sits"


def w(path, text):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def rd(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def create(app, **over):
    st, body, _ = call(app, "POST", BASE, sit(**over), headers=GOOD)
    assert st == 201, (st, body)
    return body["record"]


class Reads(unittest.TestCase):
    def setUp(self):
        self.app, self.store, self.logs = new_app()

    def test_health_and_collections(self):
        st, b, h = call(self.app, "GET", "/api/health")
        self.assertEqual((st, b), (200, {"status": "ok", "db": "up"}))
        self.assertEqual(h["Cache-Control"], "no-store")
        self.assertEqual(h["X-Content-Type-Options"], "nosniff")
        self.store.fail = True
        st, b, _ = call(self.app, "GET", "/api/health")
        self.assertEqual((st, b), (200, {"status": "degraded", "db": "down"}), "the process is up even when the database is not")
        st, b, _ = call(self.app, "GET", "/api/collections")
        self.assertEqual(st, 200)
        self.assertEqual([c["collection"] for c in b["collections"]], ["sits"])
        self.assertIn("fields", b["collections"][0])

    def test_list_search_paging_and_soft_deleted_are_hidden(self):
        a = create(self.app, date="2030-11-01", sightings=[], notes="frosty morning by the creek")
        b = create(self.app, date="2030-11-03", sightings=[], notes="rain all day")
        c = create(self.app, date="2030-11-02", sightings=[], notes="windy, creek crossing quiet")
        st, body, _ = call(self.app, "GET", BASE)
        self.assertEqual((st, body["total"]), (200, 3))
        self.assertEqual([r["data"]["date"] for r in body["records"]], ["2030-11-03", "2030-11-02", "2030-11-01"], "sorted by the collection's sort field")
        st, body, _ = call(self.app, "GET", BASE, query="q=creek")
        self.assertEqual(sorted(r["id"] for r in body["records"]), sorted([a["id"], c["id"]]))
        st, body, _ = call(self.app, "GET", BASE, query="q=creek+frosty")
        self.assertEqual([r["id"] for r in body["records"]], [a["id"]])
        st, body, _ = call(self.app, "GET", BASE, query="limit=1&offset=1")
        self.assertEqual((body["total"], len(body["records"]), body["records"][0]["data"]["date"]), (3, 1, "2030-11-02"))
        call(self.app, "DELETE", "%s/%s" % (BASE, b["id"]), headers=GOOD)
        st, body, _ = call(self.app, "GET", BASE)
        self.assertEqual(body["total"], 2)
        self.assertNotIn(b["id"], [r["id"] for r in body["records"]])
        st, body, _ = call(self.app, "GET", BASE, query="q=rain")
        self.assertEqual(body["total"], 0, "a soft-deleted record is not searchable either")

    def test_bad_queries(self):
        for q in ("limit=0", "limit=101", "limit=x", "offset=-1", "limit=1&limit=2", "offset=1000000", "q=" + "x" * 201):
            st, b, _ = call(self.app, "GET", BASE, query=q)
            self.assertEqual((st, b["error"]["code"]), (400, "bad_query"), q)

    def test_unknown_things_are_404(self):
        for path in ("/api/notebook/nope", "/api/notebook/nope/x", "/api/nothing", "/api", "/", "/api/notebook/sits/not-a-uuid",
                     "/api/notebook/sits/00000000-0000-4000-8000-000000000000", "/api/notebook/sits/a/b", "/etc/passwd"):
            st, b, _ = call(self.app, "GET", path)
            self.assertEqual(st, 404, path)
            self.assertIn("code", b["error"])

    def test_methods(self):
        st, b, h = call(self.app, "PUT", BASE, {}, headers=GOOD)
        self.assertEqual((st, h.get("Allow")), (405, "GET, POST"))
        st, _, h = call(self.app, "POST", "/api/health", {}, headers=GOOD)
        self.assertEqual((st, h.get("Allow")), (405, "GET"))
        rec = create(self.app)
        st, _, h = call(self.app, "PUT", "%s/%s" % (BASE, rec["id"]), {}, headers=GOOD)
        self.assertEqual((st, h.get("Allow")), (405, "GET, PATCH, DELETE"))

    def test_get_one(self):
        rec = create(self.app)
        st, b, _ = call(self.app, "GET", "%s/%s" % (BASE, rec["id"]))
        self.assertEqual((st, b["record"]["data"]["stand"]), (200, "Ridge stand"))
        self.assertEqual(set(b["record"]), {"id", "collection", "data", "created_at", "updated_at"}, "no search text, no deleted_at on the wire")


class Writes(unittest.TestCase):
    def setUp(self):
        self.app, self.store, self.logs = new_app()

    def test_create_validates_strictly_and_errors_name_fields_only(self):
        st, b, _ = call(self.app, "POST", BASE, {"date": "2030-02-30", "stand": "Moon base", "evil": "TOPSECRET"}, headers=GOOD)
        self.assertEqual((st, b["error"]["code"]), (400, "validation"))
        fields = {(e["field"], e["code"]) for e in b["error"]["fields"]}
        self.assertEqual(fields, {("date", "not_a_date"), ("stand", "not_an_option"), ("evil", "unknown_field")})
        self.assertNotIn("TOPSECRET", json.dumps(b))
        self.assertEqual(self.store.writes, 0, "nothing was written")

    def test_create_get_patch_roundtrip(self):
        rec = create(self.app)
        self.assertEqual(rec["collection"], "sits")
        st, b, _ = call(self.app, "PATCH", "%s/%s" % (BASE, rec["id"]), {"notes": "changed", "wind_mph": 12}, headers=GOOD)
        self.assertEqual(st, 200)
        self.assertEqual((b["record"]["data"]["notes"], b["record"]["data"]["wind_mph"], b["record"]["data"]["stand"]), ("changed", 12, "Ridge stand"))
        st, b, _ = call(self.app, "PATCH", "%s/%s" % (BASE, rec["id"]), {"notes": None, "wind_mph": None}, headers=GOOD)
        self.assertEqual(st, 200)
        self.assertNotIn("notes", b["record"]["data"])
        self.assertNotIn("wind_mph", b["record"]["data"])
        st, b, _ = call(self.app, "PATCH", "%s/%s" % (BASE, rec["id"]), {"stand": None}, headers=GOOD)
        self.assertEqual((st, b["error"]["fields"]), (400, [{"field": "stand", "code": "required"}]), "a patch cannot remove a required field")
        st, b, _ = call(self.app, "PATCH", "%s/%s" % (BASE, rec["id"]), {"bogus": 1}, headers=GOOD)
        self.assertEqual((st, b["error"]["fields"][0]["code"]), (400, "unknown_field"))
        for empty in ({}, [], "x", None):
            st, b, _ = call(self.app, "PATCH", "%s/%s" % (BASE, rec["id"]), empty, headers=GOOD)
            self.assertEqual(st, 400, repr(empty))

    def test_delete_is_soft(self):
        rec = create(self.app)
        st, b, _ = call(self.app, "DELETE", "%s/%s" % (BASE, rec["id"]), headers=GOOD)
        self.assertEqual((st, b), (200, {"deleted": True}))
        self.assertIn(rec["id"], self.store.rows, "the row is still there: deleted_at is set, nothing is removed")
        self.assertIsNotNone(self.store.rows[rec["id"]]["deleted_at"])
        for method, body in (("GET", None), ("PATCH", {"notes": "x"}), ("DELETE", None)):
            st, _, _ = call(self.app, method, "%s/%s" % (BASE, rec["id"]), body, headers=GOOD)
            self.assertEqual(st, 404, method + " after delete")
        self.assertFalse(any(hasattr(self.store, n) for n in ("delete", "remove", "purge", "truncate")), "the store interface has no hard delete")

    def test_audit_records_actions_and_never_content(self):
        rec = create(self.app, notes="TOPSECRETNOTE")
        call(self.app, "PATCH", "%s/%s" % (BASE, rec["id"]), {"notes": "TOPSECRETNOTE2"}, headers=GOOD)
        call(self.app, "DELETE", "%s/%s" % (BASE, rec["id"]), headers=GOOD)
        self.assertEqual([a["action"] for a in self.store.audit], ["create", "update", "delete"])
        for a in self.store.audit:
            self.assertEqual(set(a), {"collection", "record_id", "action"})
            self.assertNotIn("TOPSECRET", json.dumps(a))

    def test_unknown_collection_on_write_is_404(self):
        st, _, _ = call(self.app, "POST", "/api/notebook/nope", {"a": 1}, headers=GOOD)
        self.assertEqual(st, 404)

    def test_body_rules(self):
        def post(**kw):
            return call(self.app, "POST", BASE, headers=GOOD, **kw)
        self.assertEqual(post(raw=b"{not json")[0], 400)
        self.assertEqual(post(raw=b'{"date": NaN}')[0], 400, "NaN is not JSON")
        self.assertEqual(post(raw=b'{"date": Infinity}')[0], 400)
        self.assertEqual(post(raw=b"\xff\xfe")[0], 400)
        self.assertEqual(post(raw=b"[" * 5000)[0], 400, "deep nesting does not crash it")
        self.assertEqual(post(body=sit(), ctype="text/plain")[0], 415)
        self.assertEqual(post(body=sit(), ctype="")[0], 415)
        self.assertEqual(post(body=sit(), ctype="application/json; charset=utf-8")[0], 201)
        self.assertEqual(post(raw=b" " * 40000)[0], 413)
        self.assertEqual(post(raw=b"x")[0], 400)

    def test_missing_content_length(self):
        import io
        env = {"REQUEST_METHOD": "POST", "PATH_INFO": BASE, "QUERY_STRING": "", "REMOTE_ADDR": "100.64.0.20", "wsgi.input": io.BytesIO(b"{}"),
               "CONTENT_TYPE": "application/json", "HTTP_HOST": HOST, "HTTP_ORIGIN": "http://" + HOST, "HTTP_X_HQ_CLIENT": "web"}
        seen = {}
        self.app(env, lambda s, h: seen.setdefault("s", s))
        self.assertTrue(seen["s"].startswith("411"))


class Csrf(unittest.TestCase):
    def setUp(self):
        self.app, self.store, _ = new_app(read_per_min=100000, write_per_min=100000)
        self.rec = create(self.app)

    def attempts(self, headers, expect_code):
        for method, path, body in (("POST", BASE, sit()), ("PATCH", "%s/%s" % (BASE, self.rec["id"]), {"notes": "x"}),
                                   ("DELETE", "%s/%s" % (BASE, self.rec["id"]), None)):
            st, b, _ = call(self.app, method, path, body, headers=headers)
            self.assertEqual((st, b["error"]["code"]), (403, expect_code), "%s %s" % (method, headers))
        self.assertEqual(len(self.store.rows), 1, "no write got through")

    def test_the_client_header_is_required(self):
        self.attempts({"HTTP_HOST": HOST, "HTTP_ORIGIN": "http://" + HOST}, "client_header_required")
        self.attempts({"HTTP_HOST": HOST, "HTTP_ORIGIN": "http://" + HOST, "HTTP_X_HQ_CLIENT": "WEB"}, "client_header_required")
        self.attempts({"HTTP_HOST": HOST, "HTTP_ORIGIN": "http://" + HOST, "HTTP_X_HQ_CLIENT": "mobile"}, "client_header_required")

    def test_the_origin_must_be_this_host(self):
        for origin in (None, "", "null", "http://evil.example", "http://100.64.0.9:9999", "https://100.64.0.9:5680.evil.example",
                       "http://100.64.0.9:5680" + "@" + "evil.example", "ftp://100.64.0.9:5680", "http://100.64.0.9:5680/path"):
            h = {"HTTP_HOST": HOST, "HTTP_X_HQ_CLIENT": "web"}
            if origin is not None:
                h["HTTP_ORIGIN"] = origin
            self.attempts(h, "cross_origin")

    def test_fetch_metadata_cross_site_is_refused(self):
        self.attempts(dict(GOOD, HTTP_SEC_FETCH_SITE="cross-site"), "cross_origin")
        self.attempts(dict(GOOD, HTTP_SEC_FETCH_SITE="same-site"), "cross_origin")
        st, _, _ = call(self.app, "POST", BASE, sit(), headers=dict(GOOD, HTTP_SEC_FETCH_SITE="same-origin"))
        self.assertEqual(st, 201)

    def test_same_origin_writes_pass(self):
        for origin in ("http://" + HOST, "https://" + HOST):
            st, _, _ = call(self.app, "POST", BASE, sit(), headers=dict(GOOD, HTTP_ORIGIN=origin))
            self.assertEqual(st, 201, origin)

    def test_reads_do_not_need_the_guard_but_the_host_check_applies(self):
        st, _, _ = call(self.app, "GET", BASE)
        self.assertEqual(st, 200)

    def test_dns_rebinding_host_is_refused_on_every_route(self):
        for host in ("evil.example", "evil.example:5680", "100.64.0.9.evil.example", "", "a.b.c", "metadata.google.internal"):
            for method, path in (("GET", "/api/health"), ("GET", BASE), ("POST", BASE)):
                h = {"HTTP_HOST": host, "HTTP_ORIGIN": "http://" + host, "HTTP_X_HQ_CLIENT": "web"}
                st, b, _ = call(self.app, method, path, sit() if method == "POST" else None, headers=h, host_headers=False)
                self.assertEqual((st, b["error"]["code"]), (421, "bad_host"), "%s %s" % (method, host))
        self.assertEqual(len(self.store.rows), 1)
        for host in ("100.64.0.9:5680", "100.64.0.9", "localhost:5680", "localhost", "[::1]:5680", "codyhq:5680", "vps.tail1234.ts.net", "vps.tail1234.ts.net:443"):
            self.assertTrue(host_ok(host, None), host)

    def test_explicit_allowed_hosts(self):
        app, _, _ = new_app(allowed_hosts=["hq.example:5680"])
        self.assertEqual(call(app, "GET", "/api/health", headers={"HTTP_HOST": "hq.example:5680"})[0], 200)
        self.assertEqual(call(app, "GET", "/api/health", headers={"HTTP_HOST": "100.64.0.9:5680"})[0], 421)

    def test_origin_helper(self):
        self.assertTrue(origin_same_host("http://a:1", "a:1"))
        self.assertFalse(origin_same_host("http://a:1", "a:2"))
        self.assertFalse(origin_same_host("javascript:alert(1)", "a:1"))


class Mailbox(unittest.TestCase):
    def setUp(self):
        self.app, self.store, _ = new_app()
        self.store.add_mail(1, "old, read", read=True)
        self.store.add_mail(2, "unread one")
        self.store.add_mail(3, "unread two", severity="warn")

    def test_list_and_unread_filter(self):
        st, b, _ = call(self.app, "GET", "/api/mailbox")
        self.assertEqual([m["id"] for m in b["messages"]], [3, 2, 1])
        st, b, _ = call(self.app, "GET", "/api/mailbox", query="unread=1")
        self.assertEqual([m["id"] for m in b["messages"]], [3, 2])
        self.assertEqual(call(self.app, "GET", "/api/mailbox", query="limit=1")[1]["messages"][0]["id"], 3)

    def test_mark_read_only_sets_read_at_and_is_guarded(self):
        st, b, _ = call(self.app, "POST", "/api/mailbox/2/read", headers={"HTTP_HOST": HOST})
        self.assertEqual(st, 403)
        st, b, _ = call(self.app, "POST", "/api/mailbox/2/read", {}, headers=GOOD)
        self.assertEqual(st, 200)
        self.assertIsNotNone(b["message"]["read_at"])
        self.assertEqual(b["message"]["title"], "unread one", "nothing else about the message changed")
        first = b["message"]["read_at"]
        st, b, _ = call(self.app, "POST", "/api/mailbox/2/read", {}, headers=GOOD)
        self.assertEqual((st, b["message"]["read_at"]), (200, first), "idempotent")
        self.assertEqual(call(self.app, "POST", "/api/mailbox/99/read", {}, headers=GOOD)[0], 404)
        self.assertEqual(call(self.app, "POST", "/api/mailbox/x/read", {}, headers=GOOD)[0], 404)
        self.assertEqual(call(self.app, "GET", "/api/mailbox/2/read")[0], 405)
        for m in ("PUT", "PATCH", "DELETE"):
            self.assertEqual(call(self.app, m, "/api/mailbox/2", {}, headers=GOOD)[0], 404, "no route writes a message")
        self.assertEqual(len(self.store.mail), 3)


class Homestead(unittest.TestCase):
    def test_local_file_then_placeholder_then_unconfigured(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            local, example = os.path.join(d, "local.json"), os.path.join(d, "example.json")
            app, _, _ = new_app(homestead_file=local, homestead_example=example)
            self.assertEqual(call(app, "GET", "/api/homestead")[1], {"configured": False, "placeholder": False})
            w(example, json.dumps({"name": "PLACEHOLDER", "lat": 44.0, "lon": -85.0, "timeZone": "America/Detroit"}))
            b = call(app, "GET", "/api/homestead")[1]
            self.assertEqual((b["configured"], b["placeholder"], b["lat"]), (True, True, 44.0))
            w(local, json.dumps({"name": "x", "lat": 43.5, "lon": -84.0, "timeZone": "America/Detroit"}))
            b = call(app, "GET", "/api/homestead")[1]
            self.assertEqual((b["placeholder"], b["lat"], b["lon"]), (False, 43.5, -84.0))
            w(local, json.dumps({"lat": 99, "lon": 0, "timeZone": "UTC"}))
            self.assertTrue(call(app, "GET", "/api/homestead")[1]["placeholder"], "an invalid local file falls back to the placeholder")
            for junk in ("{broken", json.dumps({"lat": "x", "lon": 0, "timeZone": "UTC"}), json.dumps({"lat": 1, "lon": 1, "timeZone": "../etc"})):
                w(local, junk)
                self.assertTrue(call(app, "GET", "/api/homestead")[1]["placeholder"])
            self.assertEqual(sorted(os.listdir(d)), ["example.json", "local.json"], "the API never writes this file")

    def test_the_committed_example_is_valid_and_flagged_as_a_placeholder(self):
        ex = os.path.join(ROOT, "config", "homestead.example.json")
        app, _, _ = new_app(homestead_example=ex)
        b = call(app, "GET", "/api/homestead")[1]
        self.assertEqual((b["configured"], b["placeholder"]), (True, True))
        self.assertIn("PLACEHOLDER", b["name"])


class Limits(unittest.TestCase):
    def test_rate_limit_per_ip_with_retry_after(self):
        app, _, _ = new_app(write_per_min=6)
        codes = [call(app, "POST", BASE, sit(), headers=GOOD)[0] for _ in range(14)]
        self.assertIn(429, codes)
        self.assertEqual(codes[0], 201)
        st, b, h = call(app, "POST", BASE, sit(), headers=GOOD)
        self.assertEqual((st, b["error"]["code"]), (429, "rate_limited"))
        self.assertTrue(int(h["Retry-After"]) >= 1)
        # another address has its own bucket (nginx puts the client address in X-Real-IP)
        st, _, _ = call(app, "POST", BASE, sit(), headers=dict(GOOD, HTTP_X_REAL_IP="100.64.0.77"))
        self.assertEqual(st, 201)
        # reads are limited separately from writes
        self.assertEqual(call(app, "GET", "/api/health")[0], 200)

    def test_bucket_refills_and_memory_is_bounded(self):
        t = [0.0]
        rl = RateLimiter(60, 2, clock=lambda: t[0], max_keys=50)
        self.assertEqual([rl.take("a") for _ in range(3)][:2], [0.0, 0.0])
        self.assertGreater(rl.take("a"), 0)
        t[0] += 5
        self.assertEqual(rl.take("a"), 0.0)
        for i in range(500):
            rl.take("k%d" % i)
        self.assertLessEqual(len(rl.buckets), 51)

    def test_store_outage_is_a_clean_503(self):
        app, store, _ = new_app()
        store.fail = True
        for method, path, body in (("GET", BASE, None), ("POST", BASE, sit()), ("GET", "/api/mailbox", None)):
            st, b, _ = call(app, method, path, body, headers=GOOD)
            self.assertEqual((st, b), (503, {"error": {"code": "unavailable"}}), "%s %s" % (method, path))
        self.assertEqual(call(app, "GET", "/api/collections")[0], 200, "the schemas do not need the database")

    def test_unexpected_errors_leak_nothing(self):
        class Boom(MemoryStore):
            def list(self, *a, **k):
                raise RuntimeError("SELECT * FROM transactions WHERE password='hunter2'")
        logs = []
        from _h import collections
        app = make_app(Boom(), collections(), Config(log=logs.append))
        st, b, _ = call(app, "GET", BASE)
        self.assertEqual((st, b["error"]["code"]), (500, "internal"))
        blob = json.dumps(b) + json.dumps(logs)
        for leak in ("SELECT", "hunter2", "transactions", "RuntimeError: "):
            self.assertNotIn(leak, blob)
        self.assertTrue(any(l.get("type") == "RuntimeError" for l in logs), "the class name is logged, nothing else")


class Logging(unittest.TestCase):
    def test_log_lines_carry_no_query_string_and_no_content(self):
        app, _, logs = new_app()
        create(app, notes="TOPSECRETNOTE")
        call(app, "GET", BASE, query="q=TOPSECRETSEARCH")
        blob = json.dumps(logs)
        self.assertNotIn("TOPSECRET", blob)
        self.assertNotIn("q=", blob)
        self.assertTrue(all(set(l) <= {"t", "id", "m", "p", "s", "ms", "ip", "who", "event", "type"} for l in logs))

    def test_identity_hook_is_off_unless_enabled(self):
        env = {"HTTP_TAILSCALE_USER_LOGIN": "tester.tailnet"}
        self.assertIsNone(identity(env, False))
        self.assertEqual(identity(env, True), "tester.tailnet")
        self.assertIsNone(identity({"HTTP_TAILSCALE_USER_LOGIN": "bad value\n"}, True))
        app, _, logs = new_app()
        call(app, "GET", "/api/health", headers=env)
        self.assertFalse(any("who" in l for l in logs))
        app, _, logs = new_app(trust_tailscale_headers=True)
        call(app, "GET", "/api/health", headers=env)
        self.assertTrue(any(l.get("who") == "tester.tailnet" for l in logs))


class WhatTheCodeCanTouch(unittest.TestCase):
    """The write exception is enforced in code as well as in the database: the service has no network client, no other table
    and no statement that deletes, truncates or changes structure."""

    def py(self, name):
        with open(os.path.join(ROOT, "api", "hq_api", name), encoding="utf-8") as fh:
            return fh.read()

    def test_no_outbound_calls_anywhere(self):
        banned = ("import socket", "import requests", "import httpx", "import urllib.request", "from urllib.request", "import http.client",
                  "import aiohttp", "anthropic", "import smtplib", "import ftplib", "subprocess", "os.system", "eval(", "exec(", "__import__('os')")
        for name in os.listdir(os.path.join(ROOT, "api", "hq_api")):
            if name.endswith(".py"):
                src = re.sub(r'""".*?"""', "", self.py(name), flags=re.S)
                for b in banned:
                    self.assertNotIn(b, src.replace("__import__(\"datetime\")", ""), "%s mentions %s" % (name, b))

    def test_sql_touches_only_the_three_tables_and_never_deletes_or_alters(self):
        src = self.py("pg.py")
        sql = " ".join(re.findall(r'"((?:SELECT|INSERT|UPDATE|DELETE)[^"]*)"', src) + re.findall(r'"( *(?:FROM|WHERE|ORDER|SET)[^"]*)"', src))
        self.assertTrue(sql)
        tables = set(re.findall(r"(?:FROM|INTO|UPDATE)\s+([a-z_]+)", " ".join(re.findall(r'"((?:SELECT|INSERT|UPDATE)[^"]*)"', src))))
        self.assertEqual(tables - {"notebook_records", "notebook_audit", "mailbox"}, set(), tables)
        for bad in ("DELETE", "TRUNCATE", "DROP", "ALTER", "CREATE", "GRANT", "COPY", "transactions", "accounts", "settings", "payload_log", "pg_"):
            self.assertNotIn(bad, src.replace("deleted_at", "").replace("soft_delete", ""), bad)
        # every UPDATE names only the columns the role is granted
        updates = re.findall(r'"(UPDATE notebook_records SET [^"]*)"', src)
        self.assertTrue(updates)
        for u in updates:
            cols = set(re.findall(r"(\w+) = ", u.split("WHERE")[0]))
            self.assertLessEqual(cols, {"data", "search", "updated_at", "deleted_at"}, u)
        self.assertIn("UPDATE mailbox SET read_at = COALESCE(read_at, now())", src)
        self.assertEqual(len(re.findall(r"INSERT INTO notebook_audit \(collection, record_id, action\)", src)), 3)

    def test_the_audit_insert_has_no_content_column(self):
        self.assertNotIn("notebook_audit (collection, record_id, action, ", self.py("pg.py"))

    def test_the_database_password_is_read_in_one_place_and_never_printed(self):
        names = [n for n in os.listdir(os.path.join(ROOT, "api", "hq_api")) if n.endswith(".py")]
        users = [n for n in names if "CODYHQ_API_DB_PASSWORD" in self.py(n)]
        self.assertEqual(users, ["wsgi.py"])
        self.assertEqual(self.py("wsgi.py").count("CODYHQ_API_DB_PASSWORD"), 1)
        for n in names:
            self.assertNotIn("print(", self.py(n), n)
            self.assertNotIn("os.environ", self.py(n) if n != "wsgi.py" else "")


class Dockerfile(unittest.TestCase):
    def test_image_is_pinned_unprivileged_and_hash_locked(self):
        d = rd(os.path.join(ROOT, "api", "Dockerfile"))
        self.assertRegex(d, r"(?m)^FROM python:3\.12\.\d+-slim-bookworm$")
        self.assertNotIn("latest", " ".join(l for l in d.splitlines() if not l.lstrip().startswith("#")))
        self.assertIn("USER 10001:10001", d)
        self.assertIn("pip install --require-hashes --only-binary=:all: -r requirements.txt", d)
        self.assertNotIn("EXPOSE", d, "no port is published")
        req = rd(os.path.join(ROOT, "api", "requirements.txt"))
        lines = [l for l in req.splitlines() if l and not l.startswith("#") and not l.startswith(" ")]
        self.assertTrue(lines)
        for l in lines:
            self.assertRegex(l, r"^[a-z0-9_.-]+==\d+(\.\d+)+ \\$", "exact pin: " + l)
        self.assertEqual(len(re.findall(r"--hash=sha256:[0-9a-f]{64}", req)), len(lines))


if __name__ == "__main__":
    unittest.main(verbosity=1)
