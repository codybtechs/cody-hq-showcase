#!/usr/bin/env python3
"""Static checks on how the API is wired in: compose, nginx, db init, env script, gitignore. No Docker, no database.
This does NOT prove the live grants (tests/api/roles_api.sh does, on the VPS) or that nginx accepts the file (nginx -t does)."""
import os
import re
import shutil
import subprocess
import unittest

from _h import ROOT


def read(*p):
    with open(os.path.join(ROOT, *p), encoding="utf-8") as fh:
        return fh.read()


def live(text):
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))


def block(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i + len(start))]


class Compose(unittest.TestCase):
    def setUp(self):
        self.c = read("docker-compose.yml")
        self.api = live(block(self.c, "  codyhq-api:", "  codyhq-web:"))

    def test_the_api_publishes_no_port_and_joins_only_codyhq_net(self):
        self.assertNotIn("ports:", self.api)
        self.assertIn("networks: [codyhq-net]", self.api)
        self.assertNotIn("biz-net", live(self.c))
        self.assertNotIn("0.0.0.0", live(self.c))
        self.assertEqual(len(re.findall(r'^\s+- "\$\{TAILSCALE_IP', live(self.c), flags=re.M)), 2, "still only n8n and web are published")

    def test_it_is_locked_down(self):
        for needle in ("read_only: true", "cap_drop: [ALL]", 'no-new-privileges:true', "build:\n      context: ./api",
                       "image: codyhq-api:0.1.0", "container_name: codyhq-api", "- ./config:/app/config:ro"):
            self.assertIn(needle, self.api)
        self.assertNotIn("latest", self.api)
        self.assertNotIn("privileged", self.api)
        self.assertEqual([l.strip() for l in self.api.splitlines() if re.match(r"\s*- \./", l)], ["- ./config:/app/config:ro"], "one read-only mount")

    def test_its_only_secret_is_its_own_database_password(self):
        env = re.findall(r"^\s+([A-Z_]+): (.+)$", block(self.api, "environment:", "volumes:"), flags=re.M)
        names = [n for n, _ in env]
        self.assertIn("CODYHQ_API_DB_PASSWORD", names)
        for n in names:
            self.assertNotIn(n, ("POSTGRES_PASSWORD", "CODYHQ_OWNER_PASSWORD", "CODYHQ_APP_PASSWORD", "CODYHQ_RO_PASSWORD", "N8N_ENCRYPTION_KEY",
                                 "ANTHROPIC_API_KEY", "N8N_DB_PASSWORD"))
        self.assertEqual(dict(env)["CODYHQ_API_DB_PASSWORD"], "${CODYHQ_API_DB_PASSWORD:?}")

    def test_the_web_container_does_not_depend_on_the_api(self):
        web = block(self.c, "  codyhq-web:", "networks:\n  codyhq-net:\n    name")
        self.assertNotIn("depends_on", web, "the site must serve the map and the ledger when the API is down")

    def test_postgres_receives_the_password_for_init_and_tests(self):
        pg = block(self.c, "  codyhq-postgres:", "  codyhq-n8n:")
        self.assertIn("CODYHQ_API_DB_PASSWORD: ${CODYHQ_API_DB_PASSWORD:?}", pg)


class Nginx(unittest.TestCase):
    def setUp(self):
        self.n = read("nginx", "nginx.conf")
        self.loc = block(self.n, "location /api/ {", "        }\n")

    def test_the_api_location(self):
        for needle in ("client_max_body_size 32k;", "limit_req zone=hqapi burst=20 nodelay;", "proxy_set_header Host $http_host;",
                       "proxy_set_header X-Real-IP $remote_addr;", 'proxy_set_header Tailscale-User-Login "";',
                       "set $api_upstream http://codyhq-api:8000;", "proxy_pass $api_upstream;", "access_log /dev/stdout api;"):
            self.assertIn(needle, self.loc)
        self.assertIn("limit_req_zone $binary_remote_addr zone=hqapi:", self.n)
        self.assertIn("resolver 127.0.0.11", self.n, "lazy upstream resolution: nginx starts without the API")
        self.assertNotIn("$args", self.n.split("log_format api")[1].split("\n")[0], "the API log never carries the query string")
        self.assertNotIn("$request ", self.n.split("log_format api")[1].split("\n")[0])

    def test_static_stays_read_only_but_api_takes_writes(self):
        n = live(self.n)
        server = n[n.index("server {"):]
        head = server[:server.index("location / {")]
        self.assertNotIn("return 405", head, "no server-level method check: it would block /api/")
        for loc in ("location / {", "location = /data/market_snapshot.json {", "location /fonts/ {"):
            body = block(server, loc, "}\n")
            self.assertIn("if ($request_method !~ ^(GET|HEAD)$) { return 405; }", server[server.index(loc):server.index(loc) + 200], loc)
        self.assertNotIn("return 405", self.loc, "the API location accepts POST, PATCH, DELETE; the service decides")

    def test_the_security_headers_are_not_dropped_for_the_api(self):
        self.assertNotIn("add_header", self.loc, "add_header inside the location would drop the CSP and the other server-level headers")
        # fetches to /api are same-origin, so the existing default-src 'self' covers them: nothing is loosened for the API
        self.assertIn("default-src 'self'", self.n)
        self.assertNotIn("connect-src", self.n)

    def test_nothing_else_is_proxied(self):
        self.assertEqual(re.findall(r"proxy_pass ([^;]+);", self.n), ["$api_upstream"])


class DbInit(unittest.TestCase):
    def test_bootstrap_runs_the_api_role_after_the_databases_exist(self):
        b = read("db", "init", "00-bootstrap.sh")
        self.assertLess(b.index("010_roles_and_dbs.sql"), b.index("040_api_role.sql"))
        self.assertLess(b.index("020_codyhq_schema_grants.sql"), b.index("040_api_role.sql"))

    def test_the_role_file_has_no_password_and_no_table_privileges(self):
        s = "\n".join(l for l in read("db", "init", "040_api_role.sql").splitlines() if not l.lstrip().startswith("--"))
        self.assertIn("\\getenv api_pw CODYHQ_API_DB_PASSWORD", s)
        self.assertEqual(len(re.findall(r"PASSWORD", s.replace("CODYHQ_API_DB_PASSWORD", ""))), 2, "only the two format() statements mention it")
        self.assertNotRegex(s, r"(?i)GRANT\s+(SELECT|INSERT|UPDATE|DELETE|ALL)")
        self.assertIn("NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS", s)
        self.assertIn("length(:'api_pw') >= 24", s)
        self.assertIn("GRANT CONNECT ON DATABASE codyhq TO codyhq_api;", s)
        self.assertNotRegex(s, r"(?i)codyhq_api[^;]*\b(SUPERUSER|CREATEDB|CREATEROLE)\b(?<!NO)(?<!NOSUPERUSER)", "no elevated attribute")
        self.assertIn("statement_timeout", s)

    def test_the_migration_does_not_create_the_role_or_set_a_password(self):
        m = read("db", "migrations", "004_notebook.sql")
        flat = re.sub(r"--[^\n]*", "", m)
        self.assertNotRegex(flat, r"(?i)CREATE\s+ROLE|PASSWORD")
        self.assertIn("TO codyhq_api", flat)

    def test_ensure_script_never_touches_the_password(self):
        s = read("db", "ensure-api-role.sh")
        self.assertNotIn("echo \"$CODYHQ", s)
        self.assertEqual(s.count("$CODYHQ_API_DB_PASSWORD"), 1, "mentioned once, inside the single-quoted command that runs in the container")
        self.assertIn("test -n \"$CODYHQ_API_DB_PASSWORD\"", s)
        self.assertIn("/sql/040_api_role.sql", s)


class EnvAndGit(unittest.TestCase):
    def test_env_script_and_example_know_the_new_variable(self):
        self.assertIn("CODYHQ_API_DB_PASSWORD", read("scripts", "gen-env.sh"))
        self.assertIn("CODYHQ_API_DB_PASSWORD=", read(".env.example"))
        self.assertNotRegex(read(".env.example"), r"CODYHQ_API_DB_PASSWORD=\S")

    def test_homestead_coordinates_are_ignored_and_only_the_placeholder_is_committed(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git not available")
        r = subprocess.run([git, "-C", ROOT, "check-ignore", "-q", "config/homestead.local.json"])
        self.assertEqual(r.returncode, 0, "config/homestead.local.json must be gitignored")
        r = subprocess.run([git, "-C", ROOT, "check-ignore", "-q", "config/homestead.example.json"])
        self.assertNotEqual(r.returncode, 0, "the placeholder example is committed")
        tracked = subprocess.run([git, "-C", ROOT, "ls-files", "config"], capture_output=True, text=True).stdout
        self.assertNotIn("homestead.local", tracked)
        ex = read("config", "homestead.example.json")
        self.assertIn("PLACEHOLDER", ex)


if __name__ == "__main__":
    unittest.main(verbosity=1)
