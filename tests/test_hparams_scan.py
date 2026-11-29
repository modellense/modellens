# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.26.2: the hyperparams.yaml tag scan and walk are linear (plan v0.26.2 A1-A3, A5)."""
from __future__ import annotations

import random
import re
import time

import pytest

from modellens.detectors import files

# the regex v0.26.1 ran on every tag (quadratic on a long tag without a dot); kept here only as the reference
OLD = re.compile(r"([A-Za-z_][\w]*(?:\.[A-Za-z_]\w*)+)$")


def old_tail(tag: str) -> str | None:
    m = OLD.search(tag)
    return m.group(1) if m else None


ALPHABET = list("abzAZ_019.") + ["..", ".", ".", "!", ":", "/", " ", "é", "\n", "٣", "²", "é"]
EDGES = ["", "..", "1a", "a.", ".a", "a.b", "!new:x.y", "é.a", "a.é", "_.x", "a..b", "1a.b", "a1.2b.c",
         "a.b\n", "a.b\n\n", "\n", "x.\n", "\na.b", "a b.c", "a.b.c.d", "a.1", "a._", "éa.b", "á.b",
         "a.b́", "٣a.b", "a.٣b", "!os.system\n", "x/y.z", "a.b.", ".a.b", "A.B_c9.d"]


def test_a1_dotted_tail_equals_the_old_regex():
    for t in EDGES:
        assert files.dotted_tail(t) == old_tail(t), repr(t)
    rng = random.Random(262)
    for _ in range(200_000):
        t = "".join(rng.choice(ALPHABET) for _ in range(rng.randint(0, 14)))
        assert files.dotted_tail(t) == old_tail(t), repr(t)


def test_a1_reviewed_cases():
    assert files.dotted_tail("!os.system\n") == "os.system"
    assert files.dotted_tail("a.b\n\n") is None
    assert files.dotted_tail("1a.b") == "a.b"
    assert files.dotted_tail("a1.2b.c") == "b.c"


def _best(fn, runs=3):
    out = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        out.append(time.perf_counter() - t0)
    return min(out)


def test_a2_dotted_tail_is_linear():
    for unit in ("a", "a1_"):
        for size in (1 << 20, 8 << 20):
            tag = "!" + unit * (size // len(unit))
            assert files.dotted_tail(tag) is None
            assert _best(lambda: files.dotted_tail(tag)) < 1.0, (unit, size)
        small, big = (unit * ((4 << 20) // len(unit)), unit * ((8 << 20) // len(unit)))
        assert _best(lambda: files.dotted_tail(big)) < 3.5 * max(_best(lambda: files.dotted_tail(small)), 1e-3)


@pytest.mark.quiet
def test_a3_tag_with_trailing_newline_still_found(tmp_path):
    f = tmp_path / "hyperparams.yaml"
    f.write_text("x: !os.system%0A {}\ny: !" + "a" * 200_000 + " {}\n")
    t0 = time.perf_counter()
    ev = files.speechbrain_hparams(f)
    assert time.perf_counter() - t0 < 5
    findings = [e.value for e in ev if e.field == "security.findings"][0]
    assert any("names os.system" in x for x in findings)


def _old_walk(obj, budget):
    seen, queue = set(), [(None, obj)]
    while queue:
        key, v = queue.pop(0)
        budget[0] -= 1
        if budget[0] < 0:
            return
        yield key, v
        if isinstance(v, (dict, list)):
            if id(v) in seen:
                continue
            seen.add(id(v))
            for k, x in (v.items() if isinstance(v, dict) else ((key, x) for x in v)):
                queue.append((k, x))


@pytest.mark.quiet
def test_a5_walk_order_unchanged_and_linear():
    shared = [1, {"z": 2}]
    doc = {"a": [1, {"b": 2, "c": [3, {"d": 4}]}], "e": {"f": shared, "g": shared}, "h": "x"}
    for n in (3, 7, 100):
        b1, b2 = [n], [n]
        assert [(k, repr(v)) for k, v in files._walk(doc, b1)] == [(k, repr(v)) for k, v in _old_walk(doc, b2)]
        assert b1 == b2
    big = {"x": [1] * 500_000}
    t0 = time.perf_counter()
    budget = [files.HPARAM_MAX_NODES]
    assert sum(1 for _ in files._walk(big, budget)) == files.HPARAM_MAX_NODES
    assert time.perf_counter() - t0 < 1.0
