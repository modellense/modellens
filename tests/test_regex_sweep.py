# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.26.1 (plan v0.26.1 §1 + revisions M1-M3): one regex timing sweep for the whole core (RULES 15).

Every regex the core can run is discovered from five places, so a new one is covered without anyone registering it:
1. compiled `re.Pattern` objects reachable from `modellens.*` module globals and class attributes (also inside
   tuples, lists, sets and dict values);
2. literal patterns passed to `re.compile/search/match/fullmatch/sub/subn/findall/finditer/split` in
   `modellens/**/*.py` (AST scan, with a literal `flags` argument; anything built at runtime is listed as not
   discoverable, never claimed as covered);
3. the regexes of `service_probes.yaml` (as `service_probes.load()` compiles them: they run on API replies);
4. regex lists in the data files (`signatures.yaml` `name_patterns` with `re.I`, `tensor_patterns` with `re.M`);
5. (v0.28.0) patterns the core builds from plugin data (`secrets.form_pattern`), through `secrets.SAMPLE_FORMS`.

Each pattern runs `search` and `sub(..., count=1000)` on generic adversarial strings plus one built from the pattern's
own literal characters. Every case runs in a child process: first on 256 KiB with a hard bound of 0.25 s (SIGALRM in
the child, `subprocess.run(timeout=)` around it); cases over 30 ms go on to 8 MiB with a hard bound of 2 s. A case
fails only when the best of two runs is over its bound (M2). This is a heuristic guard against backtracking regexes,
not a proof of linear time.

`python tests/test_regex_sweep.py` prints the report (counts, timings, slowest case) as JSON.
"""
from __future__ import annotations

import ast
import dataclasses
import importlib
import json
import pkgutil
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.quiet     # v0.33.1: wall-clock limits; scripts/run_suites.py runs it alone

ROOT = Path(__file__).resolve().parent.parent
CORE = ROOT / "modellens"

SMALL, BIG = 256 * 1024, 8 * 1024 * 1024
SMALL_LIMIT, SCREEN, LIMIT = 0.25, 0.030, 2.0       # seconds: pre-screen bound, go-on threshold, 8 MiB bound
COUNT = 1000                                        # sub's count (M2)
BATCH = 400                                         # cases per child process
STARTUP = 15.0                                      # child start-up allowance in the backstop timeout
GENERIC = {"a": "a", "spaces": " ", "digits": "1", "brace-quote": '{"', "escaped-quote": '\\"', "a:": "a:",
           "u:p@": "u:p@", "://": "://", "[": "["}
OPS = ("search", "sub")
RE_FUNCS = {"compile": 1, "search": 2, "match": 2, "fullmatch": 2, "sub": 4, "subn": 4, "findall": 2, "finditer": 2,
            "split": 3}                         # positional index of `flags`

# Only regexes that run on trusted, short input (CLI values, version strings, our own file names). Key: the pattern
# text or a `module:name` location. A stale entry fails the sweep. "OWNER: <finding>" = caught, left for the owner.
ALLOW: dict[str, str] = {
    r"\{[^}]*\}": "route path templates: plugins._shape (a plugin's own route paths) and service_probes._check_path "
                  "(paths of the bundled service_probes.yaml, after PATH_RE); never API or user input",
    r"(?<![\w.])(\d+(?:\.\d+)?x?\d*(?:\.\d+)?[bBmM])(?![a-zA-Z])":
        "signatures.size_from_name: the name is cut to 256 characters first (v0.26.1)",
}


# ---------------------------------------------------------------- discovery
@dataclasses.dataclass
class Found:
    pattern: str | bytes
    flags: int
    where: list[str]
    sources: set[str]
    ops: set[str] = dataclasses.field(default_factory=set)

    @property
    def key(self):
        return (self.pattern, self.flags & ~re.UNICODE)


def _add(table: dict, rx: re.Pattern, where: str, source: str, ops=OPS) -> None:
    k = (rx.pattern, rx.flags & ~re.UNICODE)
    f = table.setdefault(k, Found(rx.pattern, rx.flags & ~re.UNICODE, [], set()))
    f.where.append(where)
    f.sources.add(source)
    f.ops |= set(ops)


def _patterns_in(value, depth=0):
    if isinstance(value, re.Pattern):
        yield "", value
    elif depth < 3 and isinstance(value, (tuple, list, set, frozenset)):
        for i, v in enumerate(value):
            for sub, rx in _patterns_in(v, depth + 1):
                yield f"[{i}]{sub}", rx
    elif depth < 3 and isinstance(value, dict):
        for k, v in value.items():
            for sub, rx in _patterns_in(v, depth + 1):
                yield f"[{k!r}]{sub}", rx


def core_modules() -> list:
    import modellens
    mods = [modellens]
    for info in pkgutil.walk_packages(modellens.__path__, "modellens."):
        mods.append(importlib.import_module(info.name))
    return mods


def from_globals(table: dict) -> int:
    n = 0
    for mod in core_modules():
        for name, value in vars(mod).items():
            items = []
            if isinstance(value, type) and value.__module__ == mod.__name__:
                items = [(f"{name}.{a}", v) for a, v in vars(value).items()]
            else:
                items = [(name, value)]
            for label, v in items:
                for sub, rx in _patterns_in(v):
                    _add(table, rx, f"{mod.__name__}:{label}{sub}", "globals")
                    n += 1
    return n


def _flags_of(node) -> int | None:
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "re":
        v = getattr(re, node.attr, None)
        return int(v) if isinstance(v, (int, re.RegexFlag)) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        a, b = _flags_of(node.left), _flags_of(node.right)
        return None if a is None or b is None else a | b
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value
    return None


def from_ast(table: dict, not_discoverable: list) -> int:
    n = 0
    for path in sorted(CORE.rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "re"
                    and node.func.attr in RE_FUNCS and node.args):
                continue
            where = f"{rel}:{node.lineno}"
            arg = node.args[0]
            if not (isinstance(arg, ast.Constant) and isinstance(arg.value, (str, bytes))):
                not_discoverable.append(f"{where}: re.{node.func.attr}({ast.unparse(arg)[:60]})")
                continue
            fnode = next((k.value for k in node.keywords if k.arg == "flags"), None)
            i = RE_FUNCS[node.func.attr]
            if fnode is None and len(node.args) > i:
                fnode = node.args[i]
            flags = 0 if fnode is None else _flags_of(fnode)
            if flags is None:
                not_discoverable.append(f"{where}: flags {ast.unparse(fnode)[:60]}")
                flags = 0
            fn = node.func.attr                       # an anchored call runs as such; anything else: search + sub
            _add(table, re.compile(arg.value, flags), where, "ast", (fn,) if fn in ("match", "fullmatch") else OPS)
            n += 1
    return n


def _walk_spec(value, label, out, depth=0):
    if isinstance(value, re.Pattern):
        out.append((label, value))
    elif depth > 6:
        return
    elif dataclasses.is_dataclass(value):
        for f in dataclasses.fields(value):
            _walk_spec(getattr(value, f.name), f"{label}.{f.name}", out, depth + 1)
    elif isinstance(value, dict):
        for k, v in value.items():
            _walk_spec(v, f"{label}[{k}]", out, depth + 1)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            _walk_spec(v, f"{label}[{getattr(v, 'id', i)}]", out, depth + 1)


def from_service_probes(table: dict) -> int:
    from modellens import service_probes as sp
    out: list = []
    _walk_spec(sp.load(), "service_probes.yaml", out)
    for label, rx in out:
        _add(table, rx, label, "service_probes.yaml")
    return len(out)


def from_data_files(table: dict) -> int:
    """M3: regex lists in the data files, compiled with the flags they run with (signatures.py)."""
    from modellens import signatures
    doc = signatures.load()
    n = 0
    for fam, spec in doc["families"].items():
        for i, pat in enumerate(spec.get("name_patterns", [])):
            _add(table, re.compile(pat, re.IGNORECASE), f"signatures.yaml:{fam}.name_patterns[{i}]", "data")
            n += 1
    for i, rule in enumerate(doc.get("tensor_patterns", [])):
        _add(table, re.compile(rule["pattern"], re.MULTILINE), f"signatures.yaml:tensor_patterns[{i}]", "data")
        n += 1
    return n


def from_built(table: dict) -> int:
    """v0.28.0 (plan v0.28.0 revision M3): patterns the core builds at runtime from plugin data (secrets.form_pattern),
    timed through the sample forms (the builder only varies the escaped literals and the bounded count)."""
    from modellens import secrets
    n = 0
    for form in secrets.SAMPLE_FORMS:
        _add(table, secrets.form_pattern(form), f"secrets.form_pattern:{form['name']}", "built")
        n += 1
    for item in secrets.SAMPLE_HASHED:            # hashed literals: runs of one alphabet of one length
        _add(table, secrets.hashed_pattern(item["alphabet"], item["length"]),
             f"secrets.hashed_pattern:{item['name']}", "built")
        n += 1
    return n


def discover() -> tuple[list[Found], dict, list[str]]:
    table: dict = {}
    not_discoverable: list[str] = []
    counts = {"globals": from_globals(table), "ast": from_ast(table, not_discoverable),
              "service_probes.yaml": from_service_probes(table), "data": from_data_files(table),
              "built": from_built(table)}
    return list(table.values()), counts, not_discoverable


# ---------------------------------------------------------------- the child process
CHILD = r'''
import json, re, signal, sys, time
try:
    from re import _parser as P, _constants as C
except ImportError:                                   # pragma: no cover
    import sre_parse as P, sre_constants as C

class Over(Exception):
    pass

def _alarm(*_):
    raise Over()

def literal(pattern, flags):
    out = []
    def walk(items):
        for op, av in items:
            if op is C.LITERAL:
                out.append(av)
            elif op is C.IN:
                for o, a in av:
                    if o is C.LITERAL:
                        out.append(a); break
                    if o is C.RANGE:
                        out.append(a[0]); break
            elif op is C.SUBPATTERN:
                walk(av[-1])
            elif op in (C.MAX_REPEAT, C.MIN_REPEAT, getattr(C, "POSSESSIVE_REPEAT", None)):
                walk(av[2])
            elif op is C.BRANCH:
                for b in av[1]:
                    walk(b)
            elif op in (C.ASSERT, C.ASSERT_NOT):
                walk(av[1])
    try:
        walk(P.parse(pattern, flags))
    except Exception:
        return []
    return out

def build(unit, size):
    return (unit * (size // max(1, len(unit)) + 1))[:size]

def main():
    job = json.load(sys.stdin)
    size, limit, count = job["size"], job["limit"], job["count"]
    signal.signal(signal.SIGALRM, _alarm)
    cache, rxs, over = {}, {}, set()
    for i, (pid, src, is_bytes, flags, iname, op) in enumerate(job["cases"]):
        if pid in over:                                # one case over the bound is enough: the rest wait
            print(json.dumps([i, "deferred"]), flush=True)
            continue
        pat = src.encode("latin-1") if is_bytes else src
        if pid not in rxs:
            rxs[pid] = re.compile(pat, flags)
        rx = rxs[pid]
        key = (pid if iname == "literal" else None, iname, is_bytes)
        if key not in cache:
            if iname == "literal":
                chars = literal(pat, flags)
                unit = bytes(chars) if is_bytes else "".join(map(chr, chars))
            else:
                unit = job["generic"][iname]
                unit = unit.encode("latin-1") if is_bytes else unit
            cache[key] = build(unit, size) if unit else None
        text = cache[key]
        if text is None:
            print(json.dumps([i, "skip"]), flush=True)
            continue
        empty = b"" if is_bytes else ""
        signal.setitimer(signal.ITIMER_REAL, limit)
        t0 = time.perf_counter()
        try:
            if op == "search":
                rx.search(text)
            elif op == "match":
                rx.match(text)
            elif op == "fullmatch":
                rx.fullmatch(text)
            else:
                rx.sub(empty, text, count=count)
            t = time.perf_counter() - t0
        except Over:
            t = None
            over.add(pid)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        print(json.dumps([i, t]), flush=True)

main()
'''


def _case(f: Found, pid: int, iname: str, op: str) -> list:
    src = f.pattern.decode("latin-1") if isinstance(f.pattern, bytes) else f.pattern
    return [pid, src, isinstance(f.pattern, bytes), f.flags, iname, op]


def _run(cases: list, size: int, limit: float) -> dict[int, float | None | str]:
    """{index: seconds | None (over the hard bound) | "skip"} for `cases`, in child processes of BATCH cases each.
    The backstop timeout kills a child that does not come back; its unfinished cases re-run one per child (M1)."""
    out: dict[int, float | None | str] = {}

    def child(idx: list[int]) -> tuple[dict, bool]:
        job = {"size": size, "limit": limit, "count": COUNT, "generic": GENERIC, "cases": [cases[i] for i in idx]}
        got, timed_out = {}, False
        try:
            r = subprocess.run([sys.executable, "-I", "-c", CHILD], input=json.dumps(job), capture_output=True,
                               text=True, timeout=STARTUP + len(idx) * limit * 1.5 * (1 + BIG // size // 32))
            text, timed_out = r.stdout, r.returncode != 0
        except subprocess.TimeoutExpired as exc:
            text = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            timed_out = True
        for line in text.splitlines():
            try:
                j, t = json.loads(line)
            except ValueError:
                continue
            got[idx[j]] = t
        return got, timed_out

    for start in range(0, len(cases), BATCH):
        idx = list(range(start, min(start + BATCH, len(cases))))
        got, timed_out = child(idx)
        out.update(got)
        if timed_out:
            for i in idx:
                if i not in out:
                    one, failed = child([i])
                    out[i] = one.get(i) if not failed or i in one else None
    return out


def _stage(cases: list, idxs: list[int], size: int, limit: float) -> tuple[dict, dict]:
    """Times {case: seconds | "skip"} and failures {case: seconds | None} of one stage. A case over the bound runs once
    more alone and fails only if that run is over too (M2); a child stops a pattern at its first case over the bound
    and its other cases wait for the next round, unless the pattern failed."""
    times: dict = {}
    failed: dict = {}
    failed_pids: set = set()
    pending = list(idxs)
    while pending:
        got = _run([cases[i] for i in pending], size, limit)
        res = {i: got.get(k) for k, i in enumerate(pending)}
        for i in pending:
            t = res[i]
            if t == "deferred":
                continue
            if t is None or (t != "skip" and t > limit):
                t2 = _run([cases[i]], size, limit).get(0)
                if t2 is None or t2 == "skip" or t2 > limit:
                    failed[i] = None if t is None or t2 is None else min(t, t2)
                    failed_pids.add(cases[i][0])
                    continue
                t = t2
            times[i] = t
        pending = [i for i in pending if res[i] == "deferred" and cases[i][0] not in failed_pids]
    return times, failed


def sweep(found: list[Found], allow: dict | None = None) -> dict:
    """Run every case; return the report (failures, timings, counts)."""
    allow = ALLOW if allow is None else allow
    t_start = time.perf_counter()
    cases = [_case(f, pid, iname, op) for pid, f in enumerate(found) for iname in (*GENERIC, "literal")
             for op in sorted(f.ops or OPS)]
    small, small_failed = _stage(cases, list(range(len(cases))), SMALL, SMALL_LIMIT)
    big_idx = [i for i, t in small.items() if t != "skip" and t > SCREEN]
    big, big_failed = _stage(cases, big_idx, BIG, LIMIT)
    failures = [(i, "256 KiB", t) for i, t in small_failed.items()] + [(i, "8 MiB", t) for i, t in big_failed.items()]

    def label(i):
        f = found[cases[i][0]]
        return {"pattern": cases[i][1][:200], "flags": f.flags, "where": f.where[:3], "input": cases[i][4],
                "op": cases[i][5]}

    def allowed(i):
        f = found[cases[i][0]]
        return f.pattern in allow or any(w in allow for w in f.where)

    fails = [{**label(i), "size": size, "seconds": t} for i, size, t in failures if not allowed(i)]
    allowed_fails = [{**label(i), "size": size, "seconds": t} for i, size, t in failures if allowed(i)]
    per_pattern: dict[str, float] = {}         # the slowest case of each pattern, scaled to 8 MiB when screened only
    for i, t in small.items():
        if t == "skip" or (i in big_idx and i not in big):
            continue
        t8 = big[i] if i in big else t * BIG / SMALL
        w = found[cases[i][0]].where[0]
        per_pattern[w] = round(max(per_pattern.get(w, 0.0), t8), 4)
    timings = [(t, "8 MiB", i) for i, t in big.items()] + \
              [(t, "256 KiB", i) for i, t in small.items() if t != "skip" and i not in big_idx]
    slowest = max(timings, key=lambda x: x[0] / (1 if x[1] == "8 MiB" else SMALL / BIG), default=None)
    return {"patterns": len(found), "cases": len(cases),
            "skipped": sum(1 for t in small.values() if t == "skip"),
            "to_8_mib": len(big_idx), "failures": fails, "allowed_failures": allowed_fails,
            "slowest": None if slowest is None else {**label(slowest[2]), "size": slowest[1], "seconds": slowest[0]},
            "per_pattern_max_8mib_equiv": per_pattern,
            "seconds": round(time.perf_counter() - t_start, 2)}


def stale_allow(found: list[Found], allow: dict) -> list[str]:
    keys = {f.pattern for f in found} | {w for f in found for w in f.where}
    return [k for k in allow if k not in keys]


# ---------------------------------------------------------------- tests
@pytest.fixture(scope="module")
def discovered():
    return discover()


def test_a1_allowlist_has_reasons_and_no_stale_entries(discovered):
    found, _, _ = discovered
    assert all(isinstance(v, str) and v.strip() for v in ALLOW.values())
    assert stale_allow(found, ALLOW) == []


def test_a1_every_core_regex_is_fast_on_adversarial_input(discovered):
    found, counts, _ = discovered
    report = sweep(found)
    print(f"\nregex sweep: {report['patterns']} patterns, {report['cases']} cases, {report['to_8_mib']} went on to "
          f"8 MiB, {report['seconds']} s; slowest: {report['slowest']}; allowlisted failures: "
          f"{len(report['allowed_failures'])}")
    assert report["failures"] == [], json.dumps(report["failures"], indent=1)


def test_a2_a_quadratic_or_exponential_regex_fails_within_its_bound():
    bad = [Found(r"(a|a?)+b", 0, ["fixture:exponential"], {"fixture"}),
           Found(r"[^@]*:[^@]*@", 0, ["fixture:quadratic"], {"fixture"}),
           Found(r"\bclaude", re.IGNORECASE, ["fixture:linear"], {"fixture"})]
    t0 = time.perf_counter()
    report = sweep(bad, allow={})
    assert time.perf_counter() - t0 < 10.0
    failed = {w for f in report["failures"] for w in f["where"]}
    assert failed == {"fixture:exponential", "fixture:quadratic"}, report["failures"]
    assert all(f["size"] == "256 KiB" for f in report["failures"])            # caught by the pre-screen


def test_a2_an_allowlist_entry_exempts_and_a_stale_one_is_reported():
    bad = [Found(r"[^@]*:[^@]*@", 0, ["fixture:quadratic"], {"fixture"})]
    report = sweep(bad, allow={"fixture:quadratic": "test"})
    assert report["failures"] == [] and report["allowed_failures"]
    assert stale_allow(bad, {"fixture:gone": "test", r"[^@]*:[^@]*@": "test"}) == ["fixture:gone"]


if __name__ == "__main__":
    found, counts, nd = discover()
    rep = sweep(found)
    rep["sources"], rep["not_discoverable"], rep["allowlist"] = counts, nd, len(ALLOW)
    print(json.dumps(rep, indent=1, default=str))


def test_a1_discovery_reaches_all_four_sources(discovered):
    found, counts, not_discoverable = discovered
    print(f"\nregex sweep sources: {counts}; distinct patterns: {len(found)}; not discoverable: "
          f"{len(not_discoverable)}")
    for line in not_discoverable:
        print(f"  not discoverable: {line}")
    assert all(n > 0 for n in counts.values()), counts
    where = {w for f in found for w in f.where}
    assert any(w.startswith("modellens.") and ":" in w and "/" not in w for w in where)   # globals
    assert any(w.startswith("modellens/evals/scoring.py:") for w in where)       # literal calls
    assert any(w.startswith("service_probes.yaml") for w in where)
    assert "secrets.form_pattern:sample-dns" in where                           # v0.28.0: built from data
    claude = next(f for f in found if f.pattern == r"\bclaude")
    assert claude.flags & re.IGNORECASE and "data" in claude.sources            # M3: run with re.I
    # M3: the AST scan carries a literal flags argument
    assert any(f.flags & re.IGNORECASE and "ast" in f.sources for f in found)
