# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""G6-G9 (plan mll-gui 0.2.0 §3.2, §3.8, owner D2, revision m8): the page's DOM-free functions (router, keys,
catalogue tree, N2 reloads, renderers on the adversarial corpus) under `node --test`, with the node already on this
machine (nothing installed). Without node the test is skipped, unless MLL_GUI_REQUIRE_NODE=1 (FLD and release runs),
which turns the skip into a failure."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parent / "js"


def node_or_skip():
    node = shutil.which("node")
    if node is None:
        if os.environ.get("MLL_GUI_REQUIRE_NODE") == "1":
            pytest.fail("node is required (MLL_GUI_REQUIRE_NODE=1) but not on PATH")
        pytest.skip("node is not on PATH (set MLL_GUI_REQUIRE_NODE=1 to make this a failure)")
    return node


def test_node_unit_tests():
    node = node_or_skip()
    files = sorted(str(p) for p in JS.glob("*.test.js"))
    assert len(files) >= 4
    r = subprocess.run([node, "--test", *files], capture_output=True, text=True, timeout=180, cwd=str(JS))
    assert r.returncode == 0, (r.stdout[-6000:], r.stderr[-3000:])


def test_require_node_turns_the_skip_into_a_failure(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setenv("MLL_GUI_REQUIRE_NODE", "1")
    with pytest.raises(pytest.fail.Exception):
        node_or_skip()
    monkeypatch.delenv("MLL_GUI_REQUIRE_NODE")
    with pytest.raises(pytest.skip.Exception):
        node_or_skip()
