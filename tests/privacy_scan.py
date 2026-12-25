"""Release check: scan every text file of the kit for things that must not ship.

    python tests/privacy_scan.py --terms <private terms file>          (release check)
    python tests/privacy_scan.py --generic-only                        (built-in rules only)

Built-in rules (always on):
  email addresses; key / secret / password / .env words; 64-character mixed-case tokens and chat-bot tokens
  that look like credentials; Windows drive paths and user-profile paths; the name of the user running the
  scan (read from the environment at run time, never stored here); non-ASCII text.
Private rules (from --terms, a plain-text file kept outside the kit, one rule per line):
  term: <text>                 fail if the text appears (case and punctuation ignored, whole words)
  term-outside-tests: <text>   the same, except in files under tests/
  group: <w1> <w2> ...         fail if 3 or more of these words appear in the same file
Exit code: 0 clean, 1 findings, 2 usage error (no --terms and no --generic-only).
This file itself is not scanned (it has to contain the built-in patterns)."""
import argparse
import getpass
import json
import os
import re
import sys

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
SECRET = re.compile(r"(?i)\b(?:api[\s_-]?keys?|apikey|secrets?|secret[\w-]*|x-mbx-apikey|listen[\s_-]?key|"
                    r"passphrase|private[\s_-]?key|passwords?)\b|\.env\b")
TOKEN64 = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{64}(?![A-Za-z0-9])")
TOKEN_LIVE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z0-9]{16,128}(?![A-Za-z0-9])")
UUID = re.compile(r"(?i)(?<![a-z0-9])[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}(?![a-z0-9])")
HEADER_NAMES = {
    "kit/live/binance_um.py": {"X-MBX-APIKEY"},
    "kit/live/okx_swap.py": {"OK-ACCESS-KEY", "OK-ACCESS-SIGN", "OK-ACCESS-TIMESTAMP", "OK-ACCESS-PASSPHRASE"},
    "kit/live/bybit_linear.py": {"X-BAPI-API-KEY", "X-BAPI-SIGN", "X-BAPI-TIMESTAMP", "X-BAPI-RECV-WINDOW"},
    "kit/live/bitget_usdtm.py": {"ACCESS-KEY", "ACCESS-SIGN", "ACCESS-TIMESTAMP", "ACCESS-PASSPHRASE"},
    "kit/live/bitget_uta.py": {"ACCESS-KEY", "ACCESS-SIGN", "ACCESS-TIMESTAMP", "ACCESS-PASSPHRASE"},
}
BOTTOKEN = re.compile(r"(?<![0-9])\d{8,10}:[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")
DRIVE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
USERDIR = re.compile(r"(?i)[\\/](?:users|home)[\\/][^\\/\s\"'<>]+")
NON_ASCII = re.compile(r"[^\x00-\x7f]")
TEXT_EXT = {".py", ".md", ".txt", ".json", ".csv", ".toml", ".cfg", ".ini", ".yml", ".yaml", ".html", ".rst", ""}
SKIP_DIRS = {".git", ".pytest_cache"}
COMMON_USERS = {"user", "users", "admin", "root", "runner", "guest", "home", "test"}


def norm(s):
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower()).strip() + " "


def load_terms(path):
    terms, outside, groups = [], [], []
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        kind, val = (x.strip() for x in line.split(":", 1))
        if kind == "term":
            terms.append(norm(val))
        elif kind == "term-outside-tests":
            outside.append(norm(val))
        elif kind == "group":
            groups.append(set(val.lower().split()))
        else:
            raise SystemExit("unknown rule kind in terms file: " + kind)
    return terms, outside, groups


def run_user_names():
    names = {os.environ.get(k, "") for k in ("USERNAME", "USER", "LOGNAME")}
    names.add(os.path.basename(os.path.expanduser("~")))
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    return {n.lower() for n in names if len(n) >= 4 and n.lower() not in COMMON_USERS}


def header_spans(text, rel):
    """Only exact Python string literals, only in the owning adapter, only for the word rule."""
    import ast
    import io
    import tokenize
    spans = {}
    allowed = HEADER_NAMES.get(rel, ())
    if not allowed:
        return spans
    try:
        for token in tokenize.generate_tokens(io.StringIO(text).readline):
            if token.type == tokenize.STRING and token.start[0] == token.end[0]:
                if ast.literal_eval(token.string) in allowed:
                    spans.setdefault(token.start[0], []).append((token.start[1], token.end[1]))
    except (SyntaxError, ValueError, tokenize.TokenError):
        return {}
    return spans


def release_artifacts(root):
    """Fail release on bytecode artifacts, including beside this source."""
    found = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for name in dns:
            if name == "__pycache__":
                rel = os.path.relpath(os.path.join(dp, name), root).replace("\\", "/")
                found.append((rel, 0, "bytecode artifact", name))
        for name in fns:
            path = os.path.join(dp, name)
            rel = os.path.relpath(path, root).replace("\\", "/")
            if name.endswith(".pyc"):
                found.append((rel, 0, "bytecode artifact", name))
                continue
    return found


def scan(root, terms=(), outside=(), groups=()):
    me = os.path.abspath(__file__)
    users = run_user_names()
    found = release_artifacts(root)
    # Only publisher-configured, venue-valid broker IDs exempt the token rules.
    patterns = {"binance_um": r"[A-Za-z0-9]{1,13}", "okx_swap": r"[A-Za-z0-9]{1,16}",
                "bybit_linear": r"[!-~]{1,64}", "bitget_usdtm": r"[!-~]{1,64}", "bitget_uta": r"[!-~]{1,64}"}
    try:
        with open(os.path.join(root, "kit", "live", "broker_ids.json"), encoding="utf-8") as f:
            ids = json.load(f)
        allowed = [v for k, v in ids.items() if k in patterns and isinstance(v, str) and
                   v != "BROKER_ID_PENDING" and re.fullmatch(patterns[k], v)]
    except (OSError, ValueError, AttributeError):
        allowed = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            path = os.path.join(dp, fn)
            rel = os.path.relpath(path, root).replace("\\", "/")
            if os.path.abspath(path) == me or os.path.splitext(fn)[1].lower() not in TEXT_EXT:
                if os.path.abspath(path) != me:
                    found.append((rel, 0, "non-text file (check by hand)", fn))
                continue
            try:
                text = open(path, encoding="utf-8").read()
            except UnicodeDecodeError:
                found.append((rel, 0, "not UTF-8 text", fn))
                continue
            in_tests = rel.startswith("tests/")
            spans = header_spans(text, rel)
            lines = [rel] + text.splitlines()                   # line 0 = the file's own path
            for i, line in enumerate(lines):
                broker_spans = [m.span() for value in allowed for m in
                                re.finditer(r"(?<![A-Za-z0-9])" + re.escape(value) + r"(?![A-Za-z0-9])", line)]
                checks = [("email", EMAIL), ("secret word", SECRET), ("bot token", BOTTOKEN), ("drive path", DRIVE),
                          ("user folder", USERDIR), ("non-ASCII", NON_ASCII)]
                for name, rx in checks:
                    checked_line = line
                    if name == "secret word":
                        for a, b in sorted(spans.get(i, ()), reverse=True):
                            checked_line = checked_line[:a] + " " * (b - a) + checked_line[b:]
                    m = rx.search(checked_line)
                    if m:
                        found.append((rel, i, name, m.group(0)))
                token_rule = TOKEN_LIVE if rel.startswith(("kit/live/", "examples/")) else TOKEN64
                for m in token_rule.finditer(line):
                    t = m.group(0)
                    if (not any(a <= m.start() and m.end() <= b for a, b in broker_spans) and
                            re.search("[a-z]", t) and re.search("[A-Z]", t) and re.search("[0-9]", t)):
                        found.append((rel, i, "credential-like token", t[:6] + "..."))
                if rel.startswith(("kit/live/", "examples/")):
                    for m in UUID.finditer(line):
                        if not any(a <= m.start() and m.end() <= b for a, b in broker_spans):
                            found.append((rel, i, "credential-like UUID", m.group(0)[:6] + "..."))
                n = norm(line)
                for u in users:
                    if " %s " % u in n:
                        found.append((rel, i, "user name of this machine", u))
                for t in list(terms) + ([] if in_tests else list(outside)):
                    if t in n:
                        found.append((rel, i, "private term", t.strip()))
            words = set(re.findall(r"[a-z0-9]+", text.lower()))
            for g in groups:
                hit = sorted(g & words)
                if len(hit) >= 3:
                    found.append((rel, 0, "private feature names together", " ".join(hit)))
    return found


def selftest():
    """Plant one violation per rule in a temporary folder and check each is found; a clean file must pass."""
    import tempfile
    planted = {
        "a.md": "contact someone@example.org", "b.py": "KEY = 'x'  # api_key", "c.txt": "see .env file",
        "d.md": "tok " + "aB3" * 21 + "x", "e.md": "path C:/data/x", "f.md": "C:\\Users\\someone\\x",
        "g.md": "neutral symbol: \u2603", "h.md": "uses foo1, foo2 and foo3", "i.md": "the Alpha-Beta trick",
        "tests/j.md": "gamma delta here", "k.md": "gamma delta here", "l.md": "123456789:" + "A" * 35,
        "kit/live/value16.py": "v = '" + "aB3" * 5 + "z'",
        "examples/value32.json": '"' + "aB3" * 10 + "xy" + '"',
        "kit/live/value128.py": "v = '" + "aB3" * 42 + "xy'",
        "kit/live/uuid.py": "v = '" + "a1" * 4 + "-" + "b2" * 2 + "-" + "c3" * 2 + "-" + "d4" * 2 + "-" + "e5" * 6 + "'",
        "kit/live/wrong_adapter.py": 'h = {"X-MBX-APIKEY": "fake"}',
        "kit/live/okx_swap.py": 'h = {"OK-ACCESS-PASSPHRASE": "fake"}  # api_key',
    }
    clean = "Limits, targets and runs; see docs/LIVE.md and https://github.com/noahedgebooks."
    with tempfile.TemporaryDirectory() as tmp:
        for rel, txt in planted.items():
            os.makedirs(os.path.dirname(os.path.join(tmp, rel)), exist_ok=True)
            open(os.path.join(tmp, rel), "w", encoding="utf-8").write(txt)
        open(os.path.join(tmp, "clean.md"), "w", encoding="utf-8").write(clean)
        open(os.path.join(tmp, "kit", "live", "binance_um.py"), "w", encoding="utf-8").write('h = {"X-MBX-APIKEY": "fake"}')
        found = scan(tmp, [norm("alpha beta")], [norm("gamma delta")], [{"foo1", "foo2", "foo3", "foo4"}])
    hit = {rel for rel, _, _, _ in found}
    want = set(planted) - {"tests/j.md"}
    assert hit == want, (sorted(hit ^ want), found)
    with tempfile.TemporaryDirectory() as tmp:
        os.mkdir(os.path.join(tmp, "__pycache__"))
        open(os.path.join(tmp, "loose.pyc"), "wb").write(b"fake bytecode")
        violations = release_artifacts(tmp)
        assert len(violations) == 2, violations
        assert {r[2] for r in violations} == {"bytecode artifact"}
    print("privacy_scan artifact selftest PASS (2 planted violations found)")
    print("privacy_scan selftest PASS (%d planted rules found, clean file and tests/ exemption respected)" % len(want))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--terms", default="")
    ap.add_argument("--generic-only", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        selftest()
        return 0
    if not a.terms and not a.generic_only:
        print("privacy_scan: pass --terms <private terms file> (release check) or --generic-only")
        return 2
    terms, outside, groups = load_terms(a.terms) if a.terms else ([], [], [])
    found = scan(a.root, terms, outside, groups)
    nfiles = sum(len(f) for _, _, f in os.walk(a.root))
    for rel, i, name, what in found:
        print("%s:%d: %s: %s" % (rel, i, name, what))
    print("privacy_scan: %d files, %d private rules, %s" % (
        nfiles, len(terms) + len(outside) + len(groups), "CLEAN" if not found else "%d FINDINGS" % len(found)))
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
