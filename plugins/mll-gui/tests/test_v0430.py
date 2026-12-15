# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.43.0 (core C, AT3): `display_id`, what tells one "public listing" from another. Page side:
tests/js/v0430.test.js."""
from __future__ import annotations

import pytest

import gfix
from test_v0280 import _public_auth, _row, served  # noqa: F401 — the fixture


@pytest.mark.parametrize("url,want", [
    ("https://api.llm7.io/v1", "api.llm7.io"), ("https://api.llm7.io/v1/", "api.llm7.io"),
    ("https://ollama.com", "ollama.com/"), ("https://ollama.com/v1", "ollama.com"),
    ("https://openrouter.ai/api", "openrouter.ai/api"), ("https://openrouter.ai/api/v1", "openrouter.ai/api/v1"),
    ("https://api.novita.ai/openai/v1", "api.novita.ai/openai/v1"), ("https://x.example:8443/v1", "x.example:8443"),
    ("http://[2001:db8::1]:8000/v1", "[2001:db8::1]:8000")])
def test_at3_display_id(served, lens, url, want):
    app, rec, c = served
    p = gfix.seed_keyless(lens, url, None, auth=_public_auth())
    assert _row(c, p.id)["display_id"] == want
    assert c.jget(f"/api/model/{p.id}")[1]["display_id"] == want


def test_at3_only_for_the_label(served, lens):
    app, rec, c = served
    for p in (gfix.seed_keyless(lens, "https://closed.example.com/v1", None, auth="required (bearer)"),
              gfix.seed_keyless(lens, "https://hint.example.com/v1", "some/model", auth=_public_auth())):
        assert "display_id" not in _row(c, p.id) and "display_id" not in c.jget(f"/api/model/{p.id}")[1]
