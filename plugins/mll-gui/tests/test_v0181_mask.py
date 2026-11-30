# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.18.1 (core, review M3; AT6 GUI half): `jobs.mask_userinfo` also masks each `://` URL's
query and fragment, so `argv.cmdline` (plans, job records, History, Copy) and `clean_text` (the shell's recall line,
console output) never hold them. Tested in Python on the server-side builders."""
from __future__ import annotations

import pytest

import gfix
from mll_gui import argv, jobs

SECRET, FRAG = "QsEcReT0434", "fRaG0434"
URL = f"https://h.example/v1?api-version=1&k={SECRET}#{FRAG}"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


def test_mask_userinfo_masks_query_and_fragment():
    assert jobs.mask_userinfo(f"probe {URL} --model m") == "probe https://h.example/v1?…#… --model m"
    assert jobs.mask_userinfo("x https://u:p@h/v1#f") == "x https://***@h/v1#…"
    assert jobs.mask_userinfo("probe openrouter?x /a/b#c") == "probe openrouter?x /a/b#c"       # no `://`: as typed
    assert jobs.mask_userinfo("'http://h/v1?q' and http://h2/v1") == "'http://h/v1?…' and http://h2/v1"


def test_cmdline_and_clean_text_hold_no_query_or_fragment():
    line = argv.cmdline(["probe", URL, "--model", "m"])
    assert SECRET not in line and FRAG not in line and "?…#…" in line
    text = jobs.clean_text(f"stored https://h.example/v1?k={SECRET}\nnext #{FRAG} plain", [])
    assert SECRET not in text and text.splitlines()[1] == f"next #{FRAG} plain"


def test_shell_recall_line_kept_is_masked(served):
    app, rec, c = served
    st, doc = c.jpost("/api/shell/parse", {"line": f"show abcdef012345 --format json https://h.example/v1?x={SECRET}#{FRAG}"})
    assert SECRET not in str(doc) and FRAG not in str(doc), doc
    assert "https://h.example/v1?…#…" in doc["kept"]


QUOTED = ['probe "https://h/v1?api_key=a SECRET" --model m', "probe 'https://h/v1?a b c' y", 'a "b\\"c https://h/?q" d',
          "probe https://h/v1?k=1#f x", "probe NAME?x", "plain line"]


def test_v0434_review_m1_quoted_urls_and_equal_to_core():
    """Work review v0.43.4: a quoted URL runs to its closing quote (a query with a space is masked whole), and
    mll-gui's copy is the core shell's function, case by case."""
    from modellens.shell import strip_url_params
    from mll_gui.jobs import mask_url_params
    for c in QUOTED:
        assert mask_url_params(c) == strip_url_params(c), c
    assert "SECRET" not in mask_url_params(QUOTED[0]) and " b c" not in mask_url_params(QUOTED[1])
