#!/usr/bin/env python3
"""Secret and sensitive-data scanner (gitleaks-style, stdlib only).

Modes:
  --staged    scan the staged change (pre-commit hook)
  --history   scan every commit on every branch
  --range A..B  scan only the commits in that range (used by codyhq-apply on incoming commits)
Two independent checks:
  * file NAMES (git ... --name-only -z), so binaries and force-added files are caught
    even though they have no text diff: .env / .env.* (except .env.example), *.env, .envrc[.*], and
    data/key extensions (csv, ofx, xlsx, pdf, zip, dump, age, pem, key, gpg ...)
  * added LINES against content rules (keys, tokens, long digit runs, emails ...)
Reports "path:line: rule [commit]" ONLY. Never prints the matched text.
Exit 0 = clean, 1 = findings, 2 = scanner error.
"""
import ast
import re
import subprocess
import sys

RULES = [
    ("private-key-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("age-secret-key", re.compile(r"AGE-SECRET-KEY-1[A-Z0-9]{20,}")),
    ("anthropic-api-key", re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("tailscale-auth-key", re.compile(r"tskey-[A-Za-z0-9\-]{16,}")),
    ("github-token", re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}")),
    ("aws-access-key", re.compile(r"AKIA[0-9A-Z]{16}")),
    (
        "secret-assignment",
        re.compile(r"(?i)(password|passwd|secret|token|api[_-]?key|encryption[_-]?key)\w*\s*[:=]\s*['\"]?([A-Za-z0-9/+_\-]{16,})"),
    ),
    ("possible-account-or-card-number", re.compile(r"(?<![\w.\-])\d{12,19}(?![\w\-])")),
    ("email-address", re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")),
]

# Lines that are clearly placeholders / references, not values.
PLACEHOLDER = re.compile(r"CHANGE_ME|\$\{|\$\(|\$[A-Z_]{3,}|:\?|<[^>]+>|example\.(com|org)|users\.noreply\.github\.com|noreply@anthropic\.com")

FORBIDDEN_EXT = re.compile(r"\.(csv|ofx|qfx|xlsx|xls|pdf|zip|dump|age|pem|key|gpg)$", re.I)
ENV_EXAMPLE = ".env.example"


def forbidden_name(path):
    """True if the file name alone makes it unsafe to commit."""
    base = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base == ENV_EXAMPLE:
        return False
    if base == ".env" or base.startswith(".env.") or base.endswith(".env"):
        return True
    if base == ".envrc" or base.startswith(".envrc."):   # direnv files usually export secrets
        return True
    return bool(FORBIDDEN_EXT.search(base))


def git(args):
    """Run git with unquoted paths and literal pathspecs; return decoded stdout."""
    res = subprocess.run(
        ["git", "-c", "core.quotepath=off", "--literal-pathspecs", *args],
        capture_output=True,
    )
    if res.returncode != 0:
        print("scanner error: git %s" % " ".join(args[:2]), file=sys.stderr)
        sys.exit(2)
    return res.stdout.decode("utf-8", errors="surrogateescape")


def split_z(text):
    return [p for p in text.split("\0") if p]


def header_path(raw):
    """Path from a '+++ b/<path>' diff header (handles git's C-style quoting and trailing TAB)."""
    p = raw[4:].rstrip("\t")
    if p == "/dev/null":
        return None
    if p.startswith('"') and p.endswith('"') and len(p) >= 2:
        try:
            p = ast.literal_eval(p)
        except (ValueError, SyntaxError):
            p = p[1:-1]
    return p[2:] if p.startswith("b/") else p


def scan_diff(text, findings, fixed_path=None):
    """Scan added lines of a unified diff. If fixed_path is given the path comes from the
    caller (robust for odd names); otherwise it is parsed from the '+++' headers."""
    commit, path, lineno, in_hunk = "", fixed_path, 0, False
    for raw in text.splitlines():
        if in_hunk and raw.startswith("+"):          # added content, even if it looks like '+++ ...'
            lineno += 1
            line = raw[1:]
            if path is None or PLACEHOLDER.search(line):
                continue
            for name, rx in RULES:
                if rx.search(line):
                    findings.append((path, lineno, name, commit))
            continue
        if raw.startswith("commit:"):
            commit, in_hunk = raw[7:15], False
            if fixed_path is None:
                path = None
        elif raw.startswith("diff --git "):
            in_hunk = False
            if fixed_path is None:
                path = None
        elif not in_hunk and raw.startswith("+++ "):
            if fixed_path is None:
                path = header_path(raw)
        elif raw.startswith("@@"):
            in_hunk = True
            m = re.search(r"\+(\d+)", raw)
            lineno = int(m.group(1)) - 1 if m else 0
        elif in_hunk and not raw.startswith(("-", "\\")):
            lineno += 1


def scan_staged(findings):
    names = split_z(git(["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"]))
    for name in names:
        if forbidden_name(name):
            findings.append((name, 0, "forbidden-file-type", ""))
        # --no-ext-diff/--no-textconv: never run user-configured converters on files we inspect
        # (Git for Windows maps pdf/zip/doc to a textconv helper that fails on Unicode names).
        diff = git(["diff", "--cached", "-U0", "--no-color", "--no-ext-diff", "--no-textconv", "--", name])
        scan_diff(diff, findings, fixed_path=name)


RANGE_RE = re.compile(r"^[0-9A-Za-z._/~^][0-9A-Za-z._/~^-]*\.\.[0-9A-Za-z._/~^][0-9A-Za-z._/~^-]*$")


def scan_commits(revargs, findings):
    """Scan every commit selected by revargs (e.g. ["--all"] or ["<a>..<b>"]).
    -m diffs merge commits against each parent, so a secret added only while resolving a
    merge cannot hide."""
    for sha in git(["rev-list", *revargs, "--"]).split():
        names = split_z(git(["diff-tree", "-m", "--root", "-r", "--no-commit-id", "--name-only", "-z",
                             "--diff-filter=ACMR", sha]))
        for name in names:
            if forbidden_name(name):
                findings.append((name, 0, "forbidden-file-type", sha[:8]))
    scan_diff(git(["log", *revargs, "-m", "-p", "-U0", "--no-color", "--no-ext-diff", "--no-textconv",
                   "--format=commit:%H", "--"]), findings)


def scan_history(findings):
    scan_commits(["--all"], findings)


def scan_range(rng, findings):
    if not RANGE_RE.match(rng):
        print("scanner error: bad range", file=sys.stderr)
        sys.exit(2)
    scan_commits([rng], findings)


def safe(text):
    """Make a path printable on one line (no control characters)."""
    return "".join(c if c.isprintable() else "\\x%02x" % ord(c) for c in text)


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except AttributeError:
        pass
    mode = sys.argv[1] if len(sys.argv) > 1 else "--staged"
    findings = []
    if mode == "--staged":
        scan_staged(findings)
    elif mode == "--history":
        scan_history(findings)
    elif mode == "--range" and len(sys.argv) == 3:
        scan_range(sys.argv[2], findings)
    else:
        print(__doc__)
        return 2
    unique = sorted(set(findings))
    for path, line, rule, commit in unique:
        print("%s:%s: %s%s" % (safe(path), line, rule, " [%s]" % commit if commit else ""))
    print("secret-scan %s: %d finding(s)" % (mode, len(unique)))
    return 1 if unique else 0


if __name__ == "__main__":
    sys.exit(main())
