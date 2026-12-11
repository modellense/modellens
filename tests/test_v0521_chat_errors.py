# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.52.1: plain chat error lines: rate limits, a refused key vs a missing one, provider links
reduced to their host; scrub → reduce → escape → cut; the URL regex is linear (8 MiB timing case)."""
from __future__ import annotations

import time

import pytest
from click.testing import CliRunner

from modellens import chat as cm
from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

KEY = "sk-v0521-errors-0123456789abcdef"
URL = "http://127.0.0.1:9/v1"
MODEL = "m"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = build_profile(Target(kind="endpoint", location=URL, model_hint=MODEL, api_style="openai"),
                      [Evidence(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
                                source="endpoint:sampling_check")])
    pid = lens.store.save(p).id
    lens.close()
    return tmp_path, pid


def chat(env, monkeypatch, reply, key=KEY):
    tmp, pid = env
    if key:
        monkeypatch.setenv("MODELLENS_API_KEY", key)
        from modellens import keys
        keys.bind(URL)            # v0.60.0 (owner item 1): a loopback host gets the key once bound
    seen = []

    def transport(method, url, headers, body, **kw):
        seen.append(dict(headers or {}))
        return reply
    monkeypatch.setattr(ep, "requests_transport", transport)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), "chat", pid, "-m", "hi", "--no-log"],
                           catch_exceptions=False)
    assert r.exit_code == 1, r.output
    return r.stderr, seen


def test_429_with_retry_after(env, monkeypatch):
    err, _ = chat(env, monkeypatch, (429, {"retry-after": "7"}, {"error": {"message": "slow down"}}))
    assert "Rate limited by 127.0.0.1 (HTTP 429): try again later (Retry-After: 7 s)" in err
    assert "slow down" in err


def test_429_without_a_valid_retry_after(env, monkeypatch):
    err, _ = chat(env, monkeypatch, (429, {"retry-after": "soon"}, {}))
    assert "Rate limited by 127.0.0.1 (HTTP 429): try again later" in err and "Retry-After" not in err


@pytest.mark.parametrize("status", [400, 403, 503])
def test_rate_limit_body_on_another_status(env, monkeypatch, status):
    err, _ = chat(env, monkeypatch, (status, {}, {"message": "API rate limit exceeded"}))
    assert f"Rate limited by 127.0.0.1 (HTTP {status}): try again later" in err
    assert "refused the key" not in err


def test_403_with_a_key_sent(env, monkeypatch):
    err, seen = chat(env, monkeypatch, (403, {}, {"message": "Forbidden: authentication failed"}))
    assert seen and seen[0].get("authorization") == f"Bearer {KEY}"
    assert "127.0.0.1 refused the key (HTTP 403): Forbidden: authentication failed" in err


def test_401_without_a_key(env, monkeypatch):
    err, seen = chat(env, monkeypatch, (401, {}, {"error": {"message": "no auth"}}), key=None)
    assert seen and "authorization" not in {k.lower() for k in seen[0]}
    assert ("127.0.0.1 needs a key (HTTP 401): probe its URL with MODELLENS_API_KEY set to use one") in err


def test_provider_link_reduced_to_its_host(env, monkeypatch):
    msg = ("authentication failed. Please generate a new one at https://x.example/oauth/authorize?token=abc and "
           f"see http://user:pw@y.example:8080/a?b=c#d, key {KEY}")
    err, _ = chat(env, monkeypatch, (403, {}, {"message": msg}))
    assert "x.example/…" in err and "y.example:8080/…" in err
    assert "token=abc" not in err and "oauth" not in err and "user:pw" not in err and "b=c" not in err
    assert KEY not in err


def test_other_errors_keep_their_old_line(env, monkeypatch):
    err, _ = chat(env, monkeypatch, (500, {}, {"error": {"message": "boom"}}))
    assert "HTTP 500: boom" in err


def test_error_line_order_and_escape():
    line = cm.error_line(403, {"message": "bad \x1b[2J at https://h.example/p?q=1"}, {}, "127.0.0.1", True, [KEY])
    assert line == "127.0.0.1 refused the key (HTTP 403): bad \\x1b[2J at h.example/…"
    assert cm.reduce_urls("see https://h.example") == "see h.example"
    assert cm.reduce_urls("HTTPS://H.example/x") == "H.example/…"


def test_url_regex_is_linear_on_8_mib():
    for text in ("http://" * (8 * 1024 * 1024 // 7), "h" * (8 * 1024 * 1024), "https://" + "a" * (8 * 1024 * 1024)):
        t0 = time.monotonic()
        cm.reduce_urls(text)
        assert time.monotonic() - t0 < 2.0
