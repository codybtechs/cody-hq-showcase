"""Self-test for scripts/secret-scan.py. Plants synthetic secrets in a temp git repo.
Secret-looking strings are assembled at runtime so this file itself stays clean.
To run the same tests against another version, put that scanner's path in the SECRET_SCAN
environment variable."""
import os
import subprocess
import sys
import tempfile
import unittest

SCAN = os.environ.get("SECRET_SCAN") or os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "secret-scan.py"))
ENV = dict(os.environ, PYTHONIOENCODING="utf-8")


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.quotepath=on", *args],
                   cwd=cwd, check=True, capture_output=True)


def scan(cwd, *args):
    r = subprocess.run([sys.executable, SCAN, *args], cwd=cwd, capture_output=True, env=ENV)
    return r.returncode, r.stdout.decode("utf-8", errors="replace")


def rev(cwd, ref="HEAD"):
    r = subprocess.run(["git", "rev-parse", ref], cwd=cwd, check=True, capture_output=True)
    return r.stdout.decode().strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        git(self.d, "init", "-q", "-b", "main")

    def stage(self, name, content):
        """Write (str or bytes) and force-add, like `git add -f`."""
        full = os.path.join(self.d, name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        data = content if isinstance(content, bytes) else content.encode("utf-8")
        with open(full, "wb") as fh:
            fh.write(data)
        git(self.d, "add", "-f", "--", name)

    def commit(self, msg="c"):
        git(self.d, "commit", "-q", "-m", msg)


class ContentRules(Base):
    def test_detects_each_rule_and_never_prints_the_secret(self):
        planted = {
            "private-key-block": "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
            "age-secret-key": "AGE-SECRET-" + "KEY-1" + "Q" * 30,
            "anthropic-api-key": "sk-" + "ant-" + "a1B2c3D4e5F6g7H8i9J0k1",
            "tailscale-auth-key": "ts" + "key-" + "auth-abcdef1234567890",
            "github-token": "gh" + "p_" + "A" * 36,
            "aws-access-key": "AK" + "IA" + "ABCDEFGHIJKLMNOP",
            "secret-assignment": "db_pass" + "word = " + "Zq8vN2mK5xR7tY4wP9sL",
            "possible-account-or-card-number": "acct " + "4" * 4 + "1" * 4 + "2" * 4 + "3" * 4,
            "email-address": "contact: someone" + "@" + "realdomain.net",
        }
        for rule, text in planted.items():
            self.stage("f_%s.txt" % rule, text + "\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        for rule, text in planted.items():
            self.assertIn(rule, out, "rule not detected: " + rule)
            self.assertNotIn(text, out, "scanner leaked matched text for " + rule)

    def test_clean_and_placeholders_pass(self):
        self.stage("ok.sh", 'POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?}\nMAIL_PASSWORD=CHANGE_ME\nprint("hello")\n')
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 0, out)

    def test_history_mode_finds_secret_removed_later(self):
        self.stage("a.txt", "token = " + "Zq8vN2mK5xR7tY4wP9sLq1\n")
        self.commit("add")
        self.stage("a.txt", "clean\n")
        self.commit("remove")
        code, out = scan(self.d, "--history")
        self.assertEqual(code, 1)
        self.assertIn("secret-assignment", out)

    def test_added_line_that_looks_like_a_diff_header_is_still_scanned(self):
        # An added line "++ ..." renders as "+++ ..." in the diff; it must not be eaten as a header.
        self.stage("tricky.txt", "++ token = " + "Zq8vN2mK5xR7tY4wP9sLq1\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1, out)
        self.assertIn("tricky.txt:1: secret-assignment", out)

    def test_line_numbers_are_correct(self):
        self.stage("n.txt", "one\ntwo\n" + "token = " + "Zq8vN2mK5xR7tY4wP9sLq1\n")
        code, out = scan(self.d, "--staged")
        self.assertIn("n.txt:3: secret-assignment", out)


class ForbiddenFiles(Base):
    def test_force_added_binary_files_are_caught_by_name(self):
        # Binary content produces no '+' lines in the diff, so only a name check can catch these.
        blobs = {
            "report.xlsx": b"PK\x03\x04\x00\x00\x08\x00" + bytes(range(256)),
            "statement.pdf": b"%PDF-1.7\n\x00\x01\x02\xff\xfe binary",
            "bundle.zip": b"PK\x03\x04" + b"\x00" * 64,
            "dump.dump": b"PGDMP\x00\x01\x02",
        }
        for name, data in blobs.items():
            self.stage(name, data)
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1, out)
        for name in blobs:
            self.assertIn("%s:0: forbidden-file-type" % name, out)

    def test_csv_and_other_data_extensions(self):
        for name in ("data/export.csv", "x.OFX", "keys/id.pem", "k.key", "b.gpg", "enc.age"):
            self.stage(name, "a,b\n1,2\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("forbidden-file-type"), 6, out)

    def test_env_files_forbidden_except_env_example(self):
        for name in (".env", ".env.local", ".env.production", "config/.env", "svc/.env.staging", "prod.env"):
            self.stage(name, "A=1\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("forbidden-file-type"), 6, out)

    def test_envrc_files_are_forbidden(self):
        names = (".envrc", "svc/.envrc", ".envrc.local", "a/b/.envrc.private")
        for name in names:
            self.stage(name, "export A=1\n")
        self.stage("docs/envrc.md", "about direnv\n")   # similar name, must not be flagged
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        for name in names:
            self.assertIn("%s:0: forbidden-file-type" % name, out)
        self.assertEqual(out.count("forbidden-file-type"), 4, out)
        self.assertNotIn("envrc.md", out)

    def test_envrc_is_forbidden_in_history_mode(self):
        self.stage("app/.envrc", "export A=1\n")
        self.commit("oops")
        code, out = scan(self.d, "--history")
        self.assertEqual(code, 1)
        self.assertIn("app/.envrc:0: forbidden-file-type", out)

    def test_forbidden_name_function_directly(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("secret_scan", SCAN)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        if not hasattr(mod, "forbidden_name"):
            self.skipTest("this scanner version has no forbidden_name()")
        for bad in (".ENV", ".Env.Local", "a/b/.env", "x.ENV", "R.XLSX", "dir\\.env", ".envrc", ".ENVRC", "x/.envrc.local"):
            self.assertTrue(mod.forbidden_name(bad), bad)
        for good in (".env.example", "a/.env.example", ".ENV.EXAMPLE", "environment.md", "env.sh", "backup/age.pub", "README.md",
                     "envrc.md", "my.envrcfile.txt", ".envrcs"):
            self.assertFalse(mod.forbidden_name(good), good)

    def test_env_example_is_allowed_anywhere_but_its_content_is_still_scanned(self):
        self.stage(".env.example", "POSTGRES_PASSWORD=\nMAIL_PASSWORD=CHANGE_ME\n")
        self.stage("svc/.env.example", "TOKEN=\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 0, out)
        self.stage("bad/.env.example", "api_key = " + "Zq8vN2mK5xR7tY4wP9sLq1\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        self.assertIn("bad/.env.example:1: secret-assignment", out)

    def test_age_public_key_file_is_not_forbidden(self):
        self.stage("backup/age.pub", "age1" + "q" * 58 + "\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 0, out)

    def test_deleted_forbidden_file_is_not_flagged_in_staged_mode(self):
        self.stage("old.csv", "a\n")
        self.commit("add csv")
        git(self.d, "rm", "-q", "--", "old.csv")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 0, out)

    def test_history_flags_force_added_binary_even_if_removed_later(self):
        self.stage("secret.xlsx", b"PK\x03\x04\x00\x01\x02")
        self.commit("add")
        git(self.d, "rm", "-q", "--", "secret.xlsx")
        self.commit("remove")
        code, out = scan(self.d, "--history")
        self.assertEqual(code, 1)
        self.assertIn("secret.xlsx:0: forbidden-file-type", out)

    def test_history_flags_env_file(self):
        self.stage("deploy/.env", "A=1\n")
        self.commit("oops")
        code, out = scan(self.d, "--history")
        self.assertIn("deploy/.env:0: forbidden-file-type", out)


class UnusualFilenames(Base):
    def test_spaces_and_unicode_names_are_reported_verbatim(self):
        names = ["weird name.xlsx", "résumé.pdf", "日本語.zip", "-dash.csv"]
        for n in names:
            self.stage(n, b"PK\x03\x04\x00\x01")
        self.stage("sp ace/téxt.txt", "token = " + "Zq8vN2mK5xR7tY4wP9sLq1\n")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        for n in names:
            self.assertIn("%s:0: forbidden-file-type" % n, out)
        self.assertIn("sp ace/téxt.txt:1: secret-assignment", out)
        self.assertNotIn('"', out)          # no git-style quoting leaked into the report
        self.assertNotIn("\\303", out)      # no octal-escaped UTF-8

    def test_history_mode_reports_unusual_names_for_content_findings(self):
        self.stage("sp ace/téxt.txt", "token = " + "Zq8vN2mK5xR7tY4wP9sLq1\n")
        self.commit("x")
        code, out = scan(self.d, "--history")
        self.assertIn("sp ace/téxt.txt:1: secret-assignment", out)

    @unittest.skipIf(os.name == "nt", "quote, tab and newline are not valid in Windows file names")
    def test_quotes_tabs_and_newlines_in_names(self):
        names = ['quo"te.csv', "tab\tname.xlsx", "new\nline.pdf", "back\\slash.zip"]
        for n in names:
            self.stage(n, b"PK\x03\x04\x00\x01")
        code, out = scan(self.d, "--staged")
        self.assertEqual(code, 1)
        self.assertEqual(out.count("forbidden-file-type"), 4, out)
        self.assertEqual(len([l for l in out.splitlines() if "forbidden-file-type" in l]), 4)  # newline name stays on one line
        code, out = scan(self.d, "--staged")
        self.assertNotIn("new\nline", out)  # control characters are escaped in the report


class RangeMode(Base):
    """--range A..B is what codyhq-apply runs on incoming commits."""
    SECRET = "token = " + "Zq8vN2mK5xR7tY4wP9sLq1\n"

    def test_only_commits_in_the_range_are_scanned(self):
        self.stage("old.txt", self.SECRET); self.commit("old secret")
        base = rev(self.d)
        self.stage("new.txt", "clean\n"); self.commit("clean")
        tip = rev(self.d)
        code, out = scan(self.d, "--range", "%s..%s" % (base, tip))
        self.assertEqual(code, 0, out)                      # the old secret is outside the range
        code, out = scan(self.d, "--history")
        self.assertEqual(code, 1)                           # but the full history still has it

    def test_secret_inside_the_range_is_found(self):
        self.stage("a.txt", "clean\n"); self.commit("base")
        base = rev(self.d)
        self.stage("b.txt", self.SECRET); self.commit("bad")
        code, out = scan(self.d, "--range", "%s..%s" % (base, rev(self.d)))
        self.assertEqual(code, 1)
        self.assertIn("b.txt:1: secret-assignment", out)

    def test_force_added_binary_inside_the_range_is_found(self):
        self.stage("a.txt", "clean\n"); self.commit("base")
        base = rev(self.d)
        self.stage("statement.pdf", b"%PDF-1.7\x00\x01\xff"); self.commit("pdf")
        code, out = scan(self.d, "--range", "%s..%s" % (base, rev(self.d)))
        self.assertEqual(code, 1)
        self.assertIn("statement.pdf:0: forbidden-file-type", out)

    def test_secret_on_an_unrelated_branch_does_not_block_the_range(self):
        self.stage("a.txt", "clean\n"); self.commit("base")
        base = rev(self.d)
        git(self.d, "checkout", "-q", "-b", "side")
        self.stage("leak.txt", self.SECRET); self.commit("leak on side branch")
        git(self.d, "checkout", "-q", "main")
        self.stage("b.txt", "clean too\n"); self.commit("clean on main")
        code, out = scan(self.d, "--range", "%s..%s" % (base, rev(self.d)))
        self.assertEqual(code, 0, out)

    def test_secret_added_only_in_a_merge_commit_is_found(self):
        self.stage("a.txt", "clean\n"); self.commit("base")
        base = rev(self.d)
        git(self.d, "checkout", "-q", "-b", "feature")
        self.stage("f.txt", "feature\n"); self.commit("feature")
        git(self.d, "checkout", "-q", "main")
        self.stage("m.txt", "main\n"); self.commit("main work")
        git(self.d, "merge", "--no-ff", "--no-commit", "-q", "feature")
        self.stage("sneaky.txt", self.SECRET)               # introduced only by the merge itself
        git(self.d, "commit", "-q", "-m", "merge")
        code, out = scan(self.d, "--range", "%s..%s" % (base, rev(self.d)))
        self.assertEqual(code, 1, out)
        self.assertIn("sneaky.txt:1: secret-assignment", out)

    def test_bad_range_arguments_are_rejected(self):
        self.stage("a.txt", "x\n"); self.commit("base")
        for bad in ("--all", "HEAD", "-x..HEAD", "a;b..c", "HEAD..", "..HEAD", "a b..c", "HEAD...HEAD$(id)"):
            code, out = scan(self.d, "--range", bad)
            self.assertEqual(code, 2, "range %r gave %s" % (bad, code))
        code, _ = scan(self.d, "--range")                  # missing argument
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
