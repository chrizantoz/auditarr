"""Docs and demo-site guard (H11, #66): what people read about Auditarr stays true to the repository.
1. Every relative link in README.md, FEATURES.md, CONTRIBUTING.md, SECURITY.md and docs/*.md points at a file that exists, and at a heading that exists.
   Links to this repository's own files on GitHub (blob/main/...) in those pages, the page and how-it-works.html must name files that exist too.
2. docs/TESTING.md names every test CI runs and no file that is gone, and quotes no counts that go stale ("46 checks", "19 pinned sentences").
3. The static demo on GitHub Pages (uibot/make_demo.py) answers every request the page makes, and has no link that only the running app can answer.
Run: python tests/docs_check.py   Exit 1 on failure."""
import glob, json, os, re, subprocess, sys, tempfile, urllib.parse
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "https://github.com/chrizantoz/auditarr/blob/main/"

results = []
def check(name, cond, info=""): results.append((name, bool(cond))); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:300]}]"))
def read(rel): return open(os.path.join(ROOT, rel), encoding="utf-8").read()

def slug(heading):
    """The anchor GitHub gives a heading: lower case, punctuation and emoji dropped, spaces to hyphens."""
    h = re.sub(r"<[^>]+>", "", heading); h = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", h).replace("`", "").replace("*", "")
    return re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-")
def anchors(rel):
    out, seen, fence = set(), {}, False
    for line in read(rel).splitlines():
        if line.startswith("```"): fence = not fence
        m = None if fence else re.match(r"^#{1,6}\s+(.*?)\s*#*\s*$", line)
        if m:
            s = slug(m.group(1)); n = seen.get(s, 0); seen[s] = n + 1; out.add(s if n == 0 else f"{s}-{n}")
    return out
def md_links(text):
    text = re.sub(r"```.*?```", "", text, flags=re.S); text = re.sub(r"`[^`\n]*`", "", text)
    return re.findall(r"\]\(([^)\s]+)", text) + re.findall(r"""(?:href|src|srcset)=["']([^"']+)["']""", text)

# 1. links in the pages people read
pages = ["README.md", "FEATURES.md", "CONTRIBUTING.md", "SECURITY.md"] + sorted(os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "docs", "*.md")))
bad, n = [], 0
for page in pages:
    for link in md_links(read(page)):
        if link.startswith(REPO): target, _, frag = link[len(REPO):].partition("#")
        elif re.match(r"^[a-z]+:", link): continue
        else:
            path, _, frag = link.partition("#")
            target = os.path.relpath(os.path.normpath(os.path.join(os.path.dirname(page), urllib.parse.unquote(path))), ROOT) if path else page
        n += 1
        if not os.path.exists(os.path.join(ROOT, target)): bad.append(f"{page}: {link} (no file {target})")
        elif frag and target.endswith(".md") and frag not in anchors(target): bad.append(f"{page}: {link} (no heading #{frag} in {target})")
check(f"docs: all {n} links to files of this repository lead somewhere", not bad, "; ".join(bad))
gone = [f"{src}: {u}" for src in ("ui.html", "docs/how-it-works.html") for u in re.findall(re.escape(REPO) + r"([^\"'#?)\s]+)", read(src)) if not os.path.exists(os.path.join(ROOT, u))]
check("docs: the page and how-it-works.html link only to files that exist", not gone, "; ".join(gone))

# 2. docs/TESTING.md against what CI runs
testing, ci = read("docs/TESTING.md"), read(".github/workflows/ci.yml")
ran = set(re.findall(r"\btests/\w+\.py\b", ci)) | set(re.findall(r"\bscripts/[\w-]+\.sh\b", ci)) | {"uibot/" + f for f in re.findall(r"\b(?:node|python3) (\w+\.(?:js|py))\b", ci)}
missing = sorted(f for f in ran if f not in testing)
check(f"TESTING.md: names every one of the {len(ran)} tests and scripts CI runs", ran and not missing, "not described: " + ", ".join(missing))
named = set(re.findall(r"`((?:tests|uibot|scripts|docs)/[\w./-]+?)[`\s]", testing))
check("TESTING.md: every file it names exists", named and all(os.path.exists(os.path.join(ROOT, f)) for f in named), [f for f in named if not os.path.exists(os.path.join(ROOT, f))])
COUNT = re.compile(r"\b(?:\d+|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\s+(?:checks|pinned sentences|edge worlds|ffmpeg-generated files|synthetic files)\b|\b\d+-line\b", re.I)
check("TESTING.md: no count that goes stale with the next test (say what is checked, not how many)", not COUNT.findall(testing), COUNT.findall(testing))

# 3. the static demo on GitHub Pages
out = os.path.join(tempfile.mkdtemp(prefix="auditarr-demo-"), "index.html")
p = subprocess.run([sys.executable, os.path.join(ROOT, "uibot", "make_demo.py"), out], capture_output=True, text=True)
check("demo: uibot/make_demo.py builds the page", p.returncode == 0 and os.path.exists(out), (p.stdout + p.stderr)[-300:])
if os.path.exists(out):
    html = open(out, encoding="utf-8").read(); i = html.index("window.DEMO=") + len("window.DEMO=")
    answers = set(json.JSONDecoder().raw_decode(html, i)[0])
    gets = set(re.findall(r"""fetch\(\s*['"`]api/(\w+)""", read("ui.html"))) - {"run", "selftest"}   # those two get a fixed 'simulated' answer
    check(f"demo: answers every request the page makes ({', '.join(sorted(gets))})", gets and gets <= answers, "no answer for: " + ", ".join(sorted(gets - answers)))
    dead = sorted({h for h in re.findall(r'\shref="([^"]*)"', html) if "${" not in h and not re.match(r"^(https?:|mailto:|data:|#)", h)})
    check("demo: no link that only the running app can answer (each explains itself instead)", not dead, dead)
    check("demo: links into the user's own apps and reports explain themselves when pressed", "data-demo-link" in html and "Demo: your own Auditarr opens this" in html)

bad = sum(1 for _, ok in results if not ok); print(f"\n{len(results) - bad} passed, {bad} failed"); sys.exit(1 if bad else 0)
