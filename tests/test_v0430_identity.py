# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.0 A1-A3; review m1, m2: version vs size, a full chat URL as the target, the token_fingerprint note."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens, parse_targets
from modellens.signatures import version_from_name
from modellens.testing import FakeAPI

BASE = "http://127.0.0.1:9/v1"


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


# ---------------------------------------------------------------- AT1: A1 table (21 ids + review m1's 4)
A1 = [("lfm-3-1.7b", "3"), ("LFM2-1.2B", "2"), ("llama-3.1-8b", "3.1"), ("Llama-3.1-8B-Instruct", "3.1"),
      ("qwen2.5-7b", "2.5"), ("gemma-3-27b", "3"), ("claude-sonnet-4-5", "4.5"), ("gpt-4o-2024-08-06", "2024-08-06"),
      ("qwen3-0.6b", "3"), ("phi-3-mini", "3"), ("mistral-7b", None), ("gpt-oss-120b", None), ("deepseek-v3.1", "3.1"),
      ("glm-4.5", "4.5"), ("liquid/lfm-2-1.2b", "2"), ("qwen-2-1.5b", "2"), ("llama-3-8b", "3"),
      ("claude-sonnet-4-5-20250929", "20250929"), ("gpt-5", "5"), ("gemini-2.5-flash", "2.5"), ("kimi-k2", "2"),
      # review m1: a major followed directly by `.digits` + unit is a size; `_` joins no minor (unchanged)
      ("tinyllama-1.1b", None), ("smollm-1.7b", None), ("qwen-1.8b-chat", None), ("llama-3_1-8b", "3")]


@pytest.mark.parametrize("name,want", A1)
def test_at1_version_table(name, want):
    assert version_from_name(name) == want


def test_at1_table_has_25_rows():
    assert len(A1) == 25 and len({n for n, _ in A1}) == 25


# ---------------------------------------------------------------- AT2: A2 full chat URL
@pytest.mark.parametrize("url,style,want", [
    ("http://h:1/v1/chat/completions", None, "http://h:1/v1"),
    ("http://h:1/v1/chat/completions/", "openai", "http://h:1/v1"),
    ("https://h/api/openai/v1/chat/completions", None, "https://h/api/openai/v1"),
    ("https://h/v1/messages", "anthropic", "https://h/v1"),
    ("https://api.anthropic.com/v1/messages", None, "https://api.anthropic.com/v1"),
    ("https://h/messages", "anthropic", None),                 # review m2: a bare /messages is never cut
    ("https://h/v1/threads/x/messages", "openai", None),       # OpenAI style: /messages is not a chat path
    ("https://h/v1/messages", None, None),                     # style unknown, not anthropic.com: not cut
    ("https://h/v1/chat/completions", "anthropic", None),
    ("https://h/v1/chat/completions?x=1", None, None),         # query or fragment: never cut (refused as before)
    ("https://h/v1/chat/completions#f", None, None),
    ("https://h/v1", None, None), ("https://h/v1/completions", None, None)])
def test_at2_chat_url_base(url, style, want):
    assert ep.chat_url_base(url, style) == want


def _probe(lz, url, api, **kw):
    return lz.probe(url, "gpt-4o-2024-08-06", None, transport=api, guardrails=False, **kw)


def test_at2_probe_of_a_chat_url_stores_the_base_and_sends_the_same_requests(tmp_path):
    a, b = FakeAPI(), FakeAPI()
    notes = []
    lz = ModelLens(tmp_path / "a.sqlite", tmp_path / "out")
    try:
        p1, _ = _probe(lz, BASE + "/chat/completions", a, names=True, note=notes.append)
        assert p1.target.location == BASE
    finally:
        lz.close()
    lz = ModelLens(tmp_path / "b.sqlite", tmp_path / "out")
    try:
        p2, _ = _probe(lz, BASE, b, names=True)
    finally:
        lz.close()
    assert [(m, u, json.dumps(x, sort_keys=True)) for m, u, x in a.log] == \
        [(m, u, json.dumps(x, sort_keys=True)) for m, u, x in b.log]
    assert notes == [f"note: using base URL {BASE} (the chat path is added by mll)"]


def test_at2_cli_prints_the_note_once_and_targets_dedupe_after_the_cut(tmp_path, monkeypatch):
    api = FakeAPI()
    monkeypatch.setattr(ep, "requests_transport", api)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", BASE + "/chat/completions/",
                                      "--model", "gpt-4o-2024-08-06", "--no-guardrails"])
    assert r.exit_code == 0, r.output
    assert r.stderr.count("(the chat path is added by mll)") == 1
    t = tmp_path / "t.txt"
    t.write_text(f"{BASE} m\n{BASE}/chat/completions m\n")
    assert len(parse_targets(t.read_bytes(), 256, 65536)) == 2
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", "--targets", str(t),
                                      "--no-guardrails"])
    assert r.exit_code == 2 and "name the same target" in r.output


# ---------------------------------------------------------------- AT3: A3 the token_fingerprint note
def test_at3_show_labels_token_fingerprint(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        p = lz.upsert(Target(kind="endpoint", location=BASE, model_hint="m", api_style="openai"),
                      [Evidence(field="deployment.token_fingerprint", value=27, confidence=0.9,
                                source="endpoint:usage.prompt_tokens")])
        pid = p.id
    finally:
        lz.close()
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "show", pid])
    assert r.exit_code == 0, r.output
    lines = r.output.splitlines()
    i = next(n for n, ln in enumerate(lines) if ln.strip().startswith("token_fingerprint"))
    assert lines[i + 1].strip() == cli.TOKEN_FINGERPRINT_NOTE
    assert "not the tokenizer measurement" in cli.TOKEN_FINGERPRINT_NOTE
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "show", pid, "--format", "json"])
    assert "deployment.token_fingerprint" in json.loads(r.output)["fields"]       # the key is a contract


def test_work_review_m1_version_parse_is_bounded_on_huge_ids():
    """Work review M1: an 8 MiB model id from an API is parsed from its first 256 characters, in bounded time."""
    import subprocess
    import sys
    code = ("from modellens.signatures import version_from_name as v; "
            "print(v('a' + '1' * (8 << 20)), v('x' + '9' * (8 << 20) + 'b'))")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10)
    assert r.returncode == 0, r.stderr
