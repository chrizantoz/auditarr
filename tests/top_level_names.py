"""One name, one meaning at the top of audit.py (#45; lesson of 2026-11-12: a new `INFLIGHT = {}` for the busy marks would have
silently replaced the deploy's request counter of the same name; only review caught it, and the busy marks became PRESSING).
Every module-level name in audit.py is bound once: assignments (also inside top-level if/try/for/while/with blocks), annotated
assignments with a value, def, class, import and from-import, for-loop and with targets. Names inside functions and classes are
their own and do not count. Importing from the same module twice binds the same value and passes (`import urllib.request,
urllib.error` binds `urllib` twice). A name audit.py rebinds on purpose (a try/except ImportError fallback) goes into ALLOW with
the reason; an ALLOW entry that is no longer bound twice fails too, so the list cannot rot.
Before judging audit.py the lint proves on a small sample that it sees every kind of binding (a broken walker would pass anything).
Run: python tests/top_level_names.py   Exit 1 on failure."""
import ast, os, sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALLOW = {   # name -> why audit.py binds it more than once on purpose
}
results = []
def check(name, cond, info=""): results.append(bool(cond)); print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  [{str(info)[:600]}]"))

def names(t):
    """The plain names an assignment target binds (x, (x, y), [x, *y]); x.attr = and x[k] = bind nothing new."""
    if isinstance(t, ast.Name): yield t.id
    elif isinstance(t, (ast.Tuple, ast.List)):
        for e in t.elts: yield from names(e)
    elif isinstance(t, ast.Starred): yield from names(t.value)

def bindings(body):
    """(name, line, what, source) for every module-level binding; source names the module an import came from, else None."""
    for n in body:
        if isinstance(n, ast.Assign):
            for t in n.targets: yield from ((x, n.lineno, "assignment", None) for x in names(t))
        elif isinstance(n, ast.AnnAssign) and n.value is not None: yield from ((x, n.lineno, "annotated assignment", None) for x in names(n.target))
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): yield n.name, n.lineno, "def", None
        elif isinstance(n, ast.ClassDef): yield n.name, n.lineno, "class", None
        elif isinstance(n, ast.Import):
            for a in n.names: yield (a.asname, n.lineno, "import", a.name) if a.asname else (a.name.split(".")[0], n.lineno, "import", a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom):
            for a in n.names: yield a.asname or a.name, n.lineno, "import", f"{'.' * n.level}{n.module or ''}:{a.name}"
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            yield from ((x, n.lineno, "for target", None) for x in names(n.target)); yield from bindings(n.body); yield from bindings(n.orelse)
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for it in n.items: yield from ((x, n.lineno, "with target", None) for x in names(it.optional_vars) if it.optional_vars is not None)
            yield from bindings(n.body)
        elif isinstance(n, (ast.If, ast.While)): yield from bindings(n.body); yield from bindings(n.orelse)
        elif isinstance(n, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            yield from bindings(n.body)
            for h in n.handlers: yield from bindings(h.body)
            yield from bindings(n.orelse); yield from bindings(n.finalbody)
        elif isinstance(n, ast.Match):
            for c in n.cases: yield from bindings(c.body)

def twice(src):
    """name -> its bindings, for every name bound more than once at the top level with different values."""
    seen = {}
    for name, line, what, source in bindings(ast.parse(src).body): seen.setdefault(name, []).append((line, what, source))
    return {k: v for k, v in seen.items() if len(v) > 1 and not (v[0][2] is not None and all(b[2] == v[0][2] for b in v))}

# 1. the lint sees every kind of binding, and leaves alone what is not a second top-level binding
SAMPLE = '''
import urllib.request, urllib.error
from json import loads
A = 1
def f():
    A = 2; B = 3
class K:
    A = 4
B: int = 5
X: int
X = 6
if A:
    C, (D, *E) = 1, (2, 3)
try:
    import zlib as Z
except ImportError:
    Z = None
for I in range(3): pass
with open(__file__) as W: pass
G: int = 7
def C(): pass
class D: pass
loads = 8
E = G = I = W = 9
'''
found = set(twice(SAMPLE))
check("the lint finds a second binding of every kind (tuple, starred, def, class, import, from-import, for, with, annotated)", found >= {"C", "D", "E", "Z", "loads", "I", "W", "G"}, sorted({"C", "D", "E", "Z", "loads", "I", "W", "G"} - found))
check("the lint leaves alone one import of a package twice, names inside functions and classes, and a bare annotation", not found & {"urllib", "A", "B", "X", "f", "K"}, sorted(found & {"urllib", "A", "B", "X", "f", "K"}))

# 2. audit.py binds each top-level name once (or says in ALLOW why not)
dup = twice(open(os.path.join(ROOT, "audit.py"), encoding="utf-8").read())
bad = {k: v for k, v in dup.items() if k not in ALLOW}
check(f"audit.py: every top-level name is bound once ({len(ALLOW)} on purpose in ALLOW)", not bad,
      "; ".join(f"{k} at " + " and ".join(f"line {line} ({what})" for line, what, _ in v) for k, v in sorted(bad.items())) + "  ->  give the new one its own name, or add it to ALLOW with the reason")
check("ALLOW lists only names audit.py still binds more than once", not set(ALLOW) - set(dup), sorted(set(ALLOW) - set(dup)))

nbad = results.count(False); print(f"\n{len(results) - nbad} passed, {nbad} failed"); sys.exit(1 if nbad else 0)
