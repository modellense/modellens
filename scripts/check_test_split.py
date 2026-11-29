#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Check that no test was lost when tests moved between the core and plugin suites (v0.8.0 review #13).

    python scripts/check_test_split.py v0.7.0 [--renamed old=new ...] [--removed FILE]

Collects test ids at <ref> (in a temporary git worktree) and now (core tests/ + plugins/*/tests/), compares
them by test name (file moves are expected), and exits 1 if any name from <ref> is missing.

v0.40.0 (plan revision M2): `--removed FILE` lists tests removed on purpose, one per line as `test name<TAB>reason`
(blank lines and `#` comments skipped). A line without a reason, or a listed name that still exists, exits 2. The
checkout path inside a parameter id (e.g. `test_x[/path/to/checkout]`) is compared as `<ROOT>`.
"""
from __future__ import annotations

import argparse
import collections
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def names(stdout: str, root: Path) -> list[str]:
    """Test names (the part after the first `::`) from `pytest --collect-only -q`, the checkout path made `<ROOT>`."""
    return [line.split("::", 1)[1].replace(str(root), "<ROOT>") for line in stdout.splitlines() if "::" in line]


def collect(cwd: Path, root: Path, *paths: str) -> collections.Counter:
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *paths],
                       cwd=cwd, capture_output=True, text=True)
    if r.returncode not in (0, 5):
        sys.exit(f"collection failed in {cwd}:\n{r.stdout[-2000:]}{r.stderr[-2000:]}")
    return collections.Counter(names(r.stdout, root))


def read_removed(path: Path) -> dict[str, str]:
    """`test name<TAB>reason` per line; a line without a reason exits 2."""
    out = {}
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, _, reason = line.partition("\t")
        if not name.strip() or not reason.strip():
            print(f"{path}:{n}: needs `test name<TAB>reason`: {line!r}", file=sys.stderr)
            sys.exit(2)
        out[name.strip()] = reason.strip()
    return out


def compare(before: collections.Counter, now: collections.Counter, renamed: dict[str, str],
            removed: dict[str, str], ref: str = "ref") -> tuple[int, str]:
    """(exit code, report): 2 when a name listed as removed still exists, 1 when a name is missing, else 0."""
    lines = [f"{ref}: {sum(before.values())} tests ({len(before)} names); now: {sum(now.values())} ({len(now)} names)"]
    added = sorted(set(now) - {renamed.get(n, n) for n in before})
    lines.append(f"added ({len(added)}): " + (", ".join(added) if added else "-"))
    if stale := sorted(n for n in removed if n in now):
        lines.append(f"LISTED AS REMOVED BUT STILL EXISTS ({len(stale)}):\n  " + "\n  ".join(stale))
        return 2, "\n".join(lines)
    gone = [n for n in before if renamed.get(n, n) not in now]
    on_purpose = [n for n in gone if n in removed]
    missing = [n for n in gone if n not in removed]
    if on_purpose:
        lines.append(f"removed on purpose ({len(on_purpose)}):\n  " +
                     "\n  ".join(f"{n}: {removed[n]}" for n in on_purpose))
    if missing:
        lines.append(f"MISSING ({len(missing)}):\n  " + "\n  ".join(missing))
        return 1, "\n".join(lines)
    lines.append("no test lost")
    return 0, "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("ref")
    ap.add_argument("--renamed", nargs="*", default=[], help="old=new test names")
    ap.add_argument("--removed", type=Path, help="tests removed on purpose: `test name<TAB>reason` per line")
    a = ap.parse_args()
    renamed = dict(x.split("=", 1) for x in a.renamed)
    removed = read_removed(a.removed) if a.removed else {}          # before any collection: a bad file exits 2 first
    with tempfile.TemporaryDirectory() as td:
        wt = Path(td) / "ref"
        subprocess.run(["git", "worktree", "add", "-q", "--detach", str(wt), a.ref], cwd=ROOT, check=True)
        try:
            before = collect(wt, wt.resolve(), "tests")
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(wt)], cwd=ROOT, check=True)
    now = collect(ROOT, ROOT, "tests")
    for plugin in sorted((ROOT / "plugins").glob("*/tests")):
        now += collect(plugin.parent, ROOT, "tests")
    code, text = compare(before, now, renamed, removed, a.ref)
    print(text)
    return code


if __name__ == "__main__":
    sys.exit(main())
