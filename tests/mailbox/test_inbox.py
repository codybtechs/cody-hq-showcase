"""The Farmhouse inbox (web/inbox.js and its wiring in web/index.html). Source scans always run; the node helper test and the
real-browser test run when node (and for the browser, playwright-core plus Chrome) exist, else they skip with the reason.
    python3 -I -B tests/mailbox/test_inbox.py"""
import os
import re
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
NODE = shutil.which("node")


def read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def code(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"(?m)^\s*//.*$", "", src)


BAD = ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "XMLHttpRequest", "WebSocket",
       "sendBeacon", "localStorage", "sessionStorage", "indexedDB", "createElement('script')", "createElement('iframe')",
       "createElement('img')", "createElement('object')")


class InboxSource(unittest.TestCase):
    def setUp(self):
        self.js = code(read("web", "inbox.js"))

    def test_no_markup_from_data_no_storage_no_other_transport(self):
        for bad in BAD:
            self.assertNotIn(bad, self.js)
        self.assertNotRegex(self.js, r"\.(innerText|outerText)\s*=")
        self.assertIn("e.textContent = String(text)", self.js)

    def test_one_door_to_the_network_and_only_the_mailbox_paths(self):
        self.assertEqual(len(re.findall(r"rawFetch\(", self.js)), 1, "one call site")
        self.assertIn("rawFetch(api + path, init)", self.js)
        self.assertNotRegex(self.js, r"https?://", "no absolute URL anywhere")
        calls = set(re.findall(r"request\('([A-Z]+)', ('[^']*')", self.js))
        self.assertEqual(calls, {("GET", "'/mailbox?limit='"), ("POST", "'/mailbox/'")})
        self.assertIn("if (method !== 'GET') init.headers['X-HQ-Client'] = 'web';", self.js)
        self.assertIn("credentials: 'same-origin'", self.js)

    def test_hrefs_are_only_set_from_the_checked_link(self):
        sets = re.findall(r"setAttribute\('href', (\w+)\)", self.js)
        self.assertEqual(sets, ["href"])
        self.assertIn("var href = safeLink(m.link);", self.js)

    def test_polls_every_minute_and_only_while_visible(self):
        self.assertIn("POLL_MS = 60000", self.js)
        self.assertIn("if (!doc.hidden) refresh();", self.js)
        self.assertIn("limit=' + LIMIT", self.js)
        self.assertIn("LIMIT = 50", self.js)


class IndexWiring(unittest.TestCase):
    def setUp(self):
        self.html = read("web", "index.html")

    def test_sample_mail_is_gone(self):
        self.assertNotRegex(self.html, r"var\s+mail\s*=")
        for sample in ("Import finished", "Nightly backup verified", "Handyman: batch retry", "4 transactions need a category"):
            self.assertNotIn(sample, self.html)
        self.assertIn('id="mCnt" data-n="0">0<', self.html)

    def test_script_is_loaded_before_it_is_used_and_the_inbox_is_mounted_once(self):
        self.assertLess(self.html.index('<script src="inbox.js">'), self.html.index("CodyInbox.mount("))
        self.assertEqual(self.html.count("CodyInbox.mount("), 1)
        self.assertIn("inbox.refresh()", self.html)
        self.assertNotIn("$('mCnt').dataset.n='0'", self.html)         # opening the inbox no longer zeroes the count

    def test_the_empty_text_is_in_the_script(self):
        self.assertIn("Nothing here. The farm is quiet.", read("web", "inbox.js"))


@unittest.skipUnless(NODE, "node not installed")
class NodeAndBrowser(unittest.TestCase):
    def run_node(self, name, timeout):
        p = subprocess.run([NODE, os.path.join(HERE, name)], capture_output=True, text=True, timeout=timeout)
        out = p.stdout + p.stderr
        if "SKIP:" in out:
            self.skipTest(out.strip().splitlines()[0])
        self.assertEqual(p.returncode, 0, out[-3000:])
        return out

    def test_helpers(self):
        self.assertIn("0 fail", self.run_node("inbox_test.js", 60))

    def test_real_browser(self):
        self.assertIn(" 0 fail", self.run_node("browser_mailbox.js", 300))


if __name__ == "__main__":
    unittest.main()
