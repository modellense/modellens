# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.34.1 (plan): no served static file and no part of the mll-gui README says
"re-probe" (any case): the action is called Probe."""
import re
from pathlib import Path

import pytest

import gfix
from mll_gui import server

ROOT = Path(server.__file__).parent
PLUGIN = ROOT.parent
WORD = re.compile(rb"re-probe", re.IGNORECASE)


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield client
    gfix.stop(srv)


def test_no_served_static_file_says_re_probe(served):
    paths = ["/"] + [p for p, (_, ctype) in server.FILES.items() if not ctype.startswith(("font/", "image/"))]
    assert len(paths) > 10
    for p in paths:
        st, _, body = served.get(p)
        assert st == 200, p
        assert not WORD.search(body if isinstance(body, bytes) else body.encode()), p


def test_no_static_file_on_disk_says_re_probe():
    for f in sorted((ROOT / "static").rglob("*")):
        if f.is_file() and f.suffix not in (".woff2", ".png"):
            assert not WORD.search(f.read_bytes()), f.name


def test_readme_says_probe_not_re_probe():
    assert not WORD.search((PLUGIN / "README.md").read_bytes())
