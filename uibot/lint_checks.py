"""Q28: bot checks must follow the data, not a fixed count. A check like `.length > 5` passes on a messy library and fails on a tidy one.
Flags `check(` lines in the bots that compare a length/size/count with a literal of 3 or more, unless the line says why with `// fixed:`.
Run: python3 uibot/lint_checks.py   Exit 1 on findings."""
import os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__)); bad = []
for name in ("ui_bot.js", "browser_bot.js"):
    for i, line in enumerate(open(os.path.join(HERE, name), encoding="utf-8"), 1):
        if "check(" not in line or "// fixed:" in line: continue
        for m in re.finditer(r"(\w+(?:\.(?:length|size|count))?)\s*(>=|>|===|==)\s*(\d+)\b(?!\s*\))", line):
            if int(m.group(3)) >= 3 and not re.search(r"(ms|Date\.now|t0|width|height|status|code|\d{3,})", m.group(1)): bad.append(f"{name}:{i}: {m.group(0)}  ->  derive the number from the data, or explain with // fixed: why it is constant")
# #64: on the page's long lines a `//` comment swallows whatever code follows it (a whole group button vanished that way). A `//` comment must end its line;
# one in the middle of a line has to be written /* like this */.
for i, line in enumerate(open(os.path.join(os.path.dirname(HERE), sys.argv[1] if len(sys.argv) > 1 else "ui.html"), encoding="utf-8"), 1):
    m = re.search(r"\s//\s(.*)$", line)
    if m and re.search(r"[{}`]|=>|\)\s*;|\w\(\w*[.'\"$]", m.group(1)): bad.append(f"ui.html:{i}: code after a // comment is commented out  ->  write the comment as /* ... */: {m.group(1)[:90]}")
# QA r4 L9: the lockfile must carry the name package.json has, or CI's `npm install` rewrites a tracked file on every run.
import json
pkg_ = json.load(open(os.path.join(HERE, "package.json"))); lock_ = json.load(open(os.path.join(HERE, "package-lock.json")))
if (lock_.get("name"), (lock_.get("packages") or {}).get("", {}).get("name")) != (pkg_["name"], pkg_["name"]): bad.append(f"package-lock.json: its name is {lock_.get('name')!r}, package.json says {pkg_['name']!r}  ->  run `npm install --package-lock-only` in uibot and commit the lockfile")
print("\n".join(bad) if bad else "bot checks: no fixed counts, no code after a // comment on the page"); sys.exit(1 if bad else 0)
