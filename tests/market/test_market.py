#!/usr/bin/env python3
"""Market Stall tests: renderer (node, synthetic data), page wiring, compose/nginx exposure, repo hygiene, docs.

Run:  python3 -I -B tests/market/test_market.py
Synthetic data only. Nothing here reads /opt/codyhq/data or talks to the trading bot.
"""
import os
import re
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def live_all(text):
    """Config text without comment lines (a comment may say 'never join biz-net')."""
    return "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))


def code_only(js):
    """JS without comments, so a word in a comment cannot fail (or hide) a scan."""
    return re.sub(r"/\*.*?\*/", "", js, flags=re.S)


@unittest.skipUnless(shutil.which("node"), "node not installed")
class Renderer(unittest.TestCase):
    def test_render_suite(self):
        p = subprocess.run(["node", os.path.join(HERE, "market_render_test.js")], capture_output=True, text=True,
                           encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-500:])
        self.assertRegex(p.stdout, r"\d+ pass 0 fail")


@unittest.skipUnless(shutil.which("node"), "node not installed")
class StallRoom(unittest.TestCase):
    def test_stall_suite(self):
        p = subprocess.run(["node", os.path.join(HERE, "stall_render_test.js")], capture_output=True, text=True,
                           encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stdout[-1500:] + p.stderr[-500:])
        self.assertRegex(p.stdout, r"\d+ pass 0 fail")


@unittest.skipUnless(shutil.which("node"), "node not installed")
class RealBrowser(unittest.TestCase):
    """Playwright against real Chromium. Skipped (with the reason) unless playwright-core and a browser exist:
    set PLAYWRIGHT_CORE and, if needed, CHROME_PATH. See tests/market/browser_market.js."""

    def test_stall_in_a_real_browser(self):
        p = subprocess.run(["node", os.path.join(HERE, "browser_market.js")], capture_output=True, text=True,
                           encoding="utf-8", timeout=300)
        if p.stdout.startswith("SKIP:"):
            self.skipTest(p.stdout.strip())
        self.assertEqual(p.returncode, 0, p.stdout[-2000:] + p.stderr[-300:])
        self.assertIn(" 0 fail", p.stdout)


class ReadOnlyByConstruction(unittest.TestCase):
    def test_renderer_has_no_html_injection_network_or_storage(self):
        for name in ("market.js", "stall.js"):
            self.check_no_injection(code_only(read("web", name)))

    def check_no_injection(self, js):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                    "fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "localStorage", "sessionStorage",
                    "indexedDB", "createElement('form')", "createElement('input')", "createElement('a')",
                    "createElement('script')", "createElement('iframe')", "createElement('img')"):
            self.assertNotIn(bad, js)

    def test_no_id_or_account_field_is_ever_read(self):
        js = code_only(read("web", "market.js"))
        quoted = set(re.findall(r"'([^']*)'", js))
        for bad in ("account", "account_id", "account_number", "accountNumber", "accountId", "signal_id"):
            self.assertNotIn(bad, quoted, "%s is looked up in market.js" % bad)
        # strategy_id is the one id-like field read: a small whole number only, as a key into strategy_today or the N of "strategy N"
        self.assertEqual(js.count("'strategy_id'"), 1)
        self.assertIn("/^\d{1,4}$/", js)
        self.assertIn("v <= 9999", js)
        self.assertEqual(len(re.findall(r"'id'", js)), 1, "'id' is read in exactly one place: the job name list")
        self.assertIn("pick(j, ['id', 'name', 'job', 'task', '_key'])", js)
        self.assertIn(".replace(/\d{8,}/g, '#')", js, "str() masks long digit runs")

    def test_stall_reads_no_id_or_account_field(self):
        js = code_only(read("web", "stall.js"))
        quoted = set(re.findall(r"'([^']*)'", js))
        for bad in ("account", "account_id", "account_number", "signal_id", "strategy_id"):
            self.assertNotIn(bad, quoted, "%s is looked up in stall.js" % bad)
        self.assertNotIn("fetch(", js)

    def test_page_only_reads_one_file_with_a_plain_get(self):
        page = read("web", "index.html")
        start = page.index("/* ---------- market stall snapshot and panels")
        block = page[start:page.index("$('inClose').onclick=closeInbox;")]
        self.assertEqual(re.findall(r"fetch\(([^)]*)\)", block), ["'data/market_snapshot.json',{cache:'no-store'}"])
        for bad in ("innerHTML", "method", "POST", "PUT", "DELETE", "PATCH", "body:", "FormData", "localStorage"):
            self.assertNotIn(bad, block)
        self.assertIn("CodyMarket.build", block)
        # no fetch of anything else was added to the page
        self.assertEqual(sorted(re.findall(r"fetch\('([^']*)'", page)), ["data/ledger.json", "data/market_snapshot.json"])

    def test_nothing_points_at_the_trading_bot(self):
        files = [("docker-compose.yml",), ("nginx", "nginx.conf"), ("web", "index.html"), ("web", "market.js"),
                 ("web", "stall.js"), ("web", "ledger.js")]
        for f in files:
            text = read(*f).lower()
            for bad in ("/opt/kalshi", "127.0.0.1:5000", "localhost:5000", "host.docker.internal", "network_mode"):
                self.assertNotIn(bad, text, "%s mentions %s" % ("/".join(f), bad))


class Exposure(unittest.TestCase):
    def test_compose_mounts_the_market_dir_read_only_and_keeps_the_binding(self):
        c = read("docker-compose.yml")
        web = c[c.index("codyhq-web:"):c.index("networks:\n  codyhq-net:\n    name")]
        mounts = [ln.strip() for ln in web.splitlines() if re.match(r"\s*- \./", ln)]
        self.assertIn("- ./data/market:/srv/market:ro", mounts)
        self.assertTrue(all(m.endswith(":ro") for m in mounts), "every bind mount on the web container is read-only: %s" % mounts)
        self.assertIn('"${TAILSCALE_IP:?}:5680:8080"', web)
        live = "\n".join(ln for ln in web.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("0.0.0.0", live)
        self.assertEqual(len(re.findall(r"^\s+- \"\$\{TAILSCALE_IP", live, flags=re.M)), 1, "still exactly one published port")
        self.assertIn("read_only: true", live)
        self.assertNotIn("biz-net", live_all(c))

    def test_nginx_serves_exactly_one_file_from_it(self):
        n = read("nginx", "nginx.conf")
        m = re.search(r"location = /data/market_snapshot\.json \{(.*?)\n        \}", n, flags=re.S)
        self.assertIsNotNone(m, "exact-match location missing")
        body = m.group(1)
        self.assertEqual(re.findall(r"^\s*(\w+)", body, flags=re.M), ["if", "alias"])
        self.assertIn("alias /srv/market/market_snapshot.json;", body)
        for bad in ("autoindex", "fastcgi_pass", "uwsgi_pass"):
            self.assertNotIn(bad, n)
        # the only proxy is /api/ to the API container (docs/API.md); nothing proxies to the trading bot or anywhere else
        self.assertEqual(re.findall(r"proxy_pass ([^;]+);", n), ["$api_upstream"])
        self.assertEqual(re.findall(r"set \$api_upstream ([^;]+);", n), ["http://codyhq-api:8000"])
        self.assertIn("if ($request_method !~ ^(GET|HEAD)$) { return 405; }", n, "still read-only")

    def test_the_data_dir_is_ignored_and_untracked(self):
        git = shutil.which("git")
        if not git:
            self.skipTest("git not available")
        tracked = subprocess.run([git, "-C", ROOT, "ls-files", "data"], capture_output=True, text=True)
        self.assertEqual(tracked.stdout.strip(), "")
        for f in ("data/market/market_snapshot.json", "data/market/anything.json", "data/market/tmp.partial"):
            r = subprocess.run([git, "-C", ROOT, "check-ignore", "-q", f])
            self.assertEqual(r.returncode, 0, f + " must be gitignored")
        self.assertRegex(read(".gitignore"), r"(?m)^data/$")


class Page(unittest.TestCase):
    def test_stall_is_a_building_not_an_overlay(self):
        page = read("web", "index.html")
        ids = re.findall(r'id="([^"]+)"', page)
        self.assertEqual([i for i in set(ids) if ids.count(i) > 1], [], "duplicate element ids")
        for gone in ('id="marketOverlay"', 'id="tgK"', 'id="mktBody"', 'id="mktHide"', 'id="mktNight"', 'id="mktClose"',
                     "openMarket", "closeMarket"):
            self.assertNotIn(gone, page, gone + " is the old modal")
        for needle in ('<script src="market.js"></script>', '<script src="stall.js"></script>', 'id="stallRoom"', 'id="sBase"',
                       'id="sHit"', 'id="stallHead"', 'id="crewPanel"', 'id="statusPanel"', 'id="stallDetailWrap"', 'id="stallDetail"',
                       'id="stallRefresh"', 'id="sdBack"', "hitRect('hitMarket'", "function stall(x,y)", "'Market stall'",
                       "enter('stall')", "enter('barn')"):
            self.assertIn(needle, page)
        self.assertLess(page.index('<script src="ledger.js">'), page.index('<script src="market.js">'))
        self.assertLess(page.index('<script src="market.js">'), page.index('<script src="stall.js">'))
        # inside #app so the existing Hide $ toggle (.blur .amt) reaches the panels and the room
        for el in ("stallRoom", "crewPanel", "statusPanel", "stallDetailWrap"):
            self.assertLess(page.index('id="app"'), page.index('id="%s"' % el))

    def test_one_scene_system_drives_both_buildings(self):
        page = read("web", "index.html").replace("\n", "")
        self.assertIn("var BLD={", page)
        for needle in ("barn:{door:'hitBarn'", "stall:{door:'hitMarket'", "async function enter(id)", "async function leave()",
                       "crumb:'homestead / finance barn / ledger'", "crumb:'homestead / market stall'", "before:loadMarket",
                       "stallRoom.classList.toggle('night',on);blindRoom.classList.toggle('night',on)", "[world,room,stallRoom,blindRoom].forEach"):
            self.assertIn(needle, page)
        # the barn keeps its own exit behaviour
        self.assertIn("if(scene==='room'&&!busy){leave();return}", page)
        self.assertIn("b.after();dims()", page)
        self.assertIn("after:function(){closeLedger()}", page)

    def test_escape_night_and_blur_cover_the_stall(self):
        page = read("web", "index.html")
        self.assertIn("e.key==='Escape'&&(cur==='stall'||cur==='blind')&&!busy&&!e.defaultPrevented&&!stage.contains(e.target)", page)
        self.assertIn("document.querySelectorAll('.mkp')", page)
        self.assertIn("n.classList.toggle('led-night',on)", page)
        self.assertIn("$('app').classList.toggle('blur',on)", page)
        self.assertIn("$('ledgerOverlay').addEventListener('keydown',trapTab)", page)

    def test_css_fills_the_screen_scales_type_and_lays_out_the_stall(self):
        page = read("web", "index.html")
        css = page[page.index("/* market stall (data/market_snapshot.json"):page.index("/* inbox */")]
        for bad in ("1500px", "#marketOverlay", ".mk-open4", ".mk-layout"):
            self.assertNotIn(bad, css)
        self.assertIn("html:has(#app.stall){font-size:clamp(14px,0.85vw + 6px,18px)}", css)
        self.assertIn(".wrap.stall{max-width:none}", css)
        self.assertIn("body:has(#app.stall){padding-inline:24px}", css)
        self.assertIn("@media (min-width:1100px)", css)
        self.assertIn("grid-template-areas:\"crew stage status\" \"crew detail status\"", css)
        self.assertIn("clamp(260px,22vw,340px) minmax(0,1fr) clamp(260px,22vw,340px)", css)
        self.assertIn(".mkp .mk-pnl-svg{height:8.5rem}", css)
        self.assertIn(".scene .swing", page)
        self.assertIn(".scene .puff,.scene .blink,.scene .ping,.scene .bob,.scene .swing{animation:none}", page, "reduced motion stops the swing")

    def test_css_uses_theme_tokens_only(self):
        page = read("web", "index.html")
        css = page[page.index("/* market stall (data/market_snapshot.json"):page.index("/* inbox */")]
        self.assertFalse(re.findall(r"#[0-9a-fA-F]{3,8}\b", css), "market CSS uses var(--token) colours only")
        self.assertIn("var(--warn)", css)
        self.assertIn("var(--ok)", css)


class Docs(unittest.TestCase):
    def test_market_doc_states_the_contract(self):
        d = read("docs", "MARKET.md")
        for needle in ("/opt/codyhq/data/market/market_snapshot.json", '"schema": 1', "_error", "atomic", "rename",
                       "0644", "no key", "read-only", "15 minutes", "Do not commit"):
            self.assertIn(needle.lower(), d.lower())
        stale = int(re.search(r"var STALE_MIN = (\d+);", read("web", "market.js")).group(1))
        self.assertIn("%d minutes" % stale, d, "doc and renderer agree on the stale threshold")

    def test_buildings_row_is_updated_honestly(self):
        b = read("docs", "BUILDINGS.md")
        row = [ln for ln in b.splitlines() if ln.startswith("| **Market stall")]
        self.assertEqual(len(row), 1)
        self.assertNotIn("not started", row[0])
        self.assertIn("MARKET.md", row[0])
        self.assertIn("host cron", row[0])


if __name__ == "__main__":
    unittest.main(verbosity=1)
