# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.45.0: plugin_api 2 additions for traffic mll did not send.

`RequestRecord.host_class` (last field, default None), `plugin_api.passive_record`, `plugin_api.usage_fields`
(= `endpoint.record_usage`, the one source `ChatClient._dispatch` uses) and `plugin_api.key_alias`."""
from __future__ import annotations

import dataclasses

import pytest

from modellens import hooks, plugin_api, plugins
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

KEY = "sk-passive-SENTINEL-0123456789abcdef"
URL = "http://127.0.0.1:1/v1"


class Recorder:
    name = "recorder"
    version = "0.0.1"
    api = 2

    def __init__(self, boom=False):
        self.records, self.boom = [], boom

    def after_request(self, record):
        self.records.append(record)
        if self.boom:
            raise RuntimeError("ledger broken")


@pytest.fixture
def rec(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_KEY_ALIAS", raising=False)
    r = Recorder()
    monkeypatch.setattr(plugins, "active", lambda: [r])
    return r


def call(**kw):
    args = dict(provider="openai", model="gpt-x", key=KEY, host_class="loopback", method="POST",
                path="/v1/chat/completions", status=200,
                usage={"input_tokens": 10, "output_tokens": 3, "cache_read_tokens": 4, "cache_write_tokens": None})
    args.update(kw)
    plugin_api.passive_record("proxy", **args)


def test_names_exported():
    for n in ("passive_record", "usage_fields", "key_alias"):
        assert n in plugin_api.__all__ and callable(getattr(plugin_api, n))
    f = [x.name for x in dataclasses.fields(hooks.RequestRecord)]
    assert f[-1] == "host_class"
    assert hooks.RequestRecord("c", "p", None, "a", "GET", "/", 200, "ok").host_class is None


def test_passive_record_reaches_listeners(rec):
    call()
    (r,) = rec.records
    assert (r.command, r.provider, r.model, r.method, r.path, r.status, r.outcome, r.host_class) == (
        "proxy", "openai", "gpt-x", "POST", "/v1/chat/completions", 200, "ok", "loopback")
    assert (r.input_tokens, r.output_tokens, r.cache_read_tokens, r.cache_write_tokens) == (10, 3, 4, None)
    assert r.key_alias.startswith("key-") and KEY not in repr(r)
    assert r.key_alias == plugin_api.key_alias(KEY)


def test_outcomes_and_scrubbing(rec):
    call(status=503, path=f"/v1/x/{KEY}", error=f"boom {KEY}\x1b[31m", usage=None)
    call(status=None, error="ConnectionRefusedError")
    a, b = rec.records
    assert a.outcome == "http_error" and KEY not in a.path and KEY not in a.error and "\x1b" not in a.error
    assert a.input_tokens is None
    assert b.outcome == "transport_error"
    call(key=None)
    assert rec.records[-1].key_alias == "no-key"


def test_host_class_kept_as_given(rec):
    call(host_class="api.openai.com")
    call(host_class=None)
    assert [r.host_class for r in rec.records] == ["api.openai.com", None]


@pytest.mark.parametrize("command", ["probe", "drift", "chat", "library", "Proxy", "", "x" * 40, "1abc", None])
def test_refuses_core_and_bad_command_names(rec, command):
    with pytest.raises(ValueError):
        plugin_api.passive_record(command, provider="openai", model=None, key=None, host_class="public",
                                  method="GET", path="/", status=200)
    assert rec.records == []


@pytest.mark.parametrize("path", ["/v1/x?key=abc", "/v1/x#frag", 7])
def test_refuses_query_and_fragment(rec, path):
    with pytest.raises(ValueError):
        call(path=path)
    assert rec.records == []


def test_refused_under_local_only(rec):
    with hooks.local_only() as st:
        with pytest.raises(hooks.LocalOnlyBreach):
            call()
    assert st["breaches"] == 1 and rec.records == []


def test_listener_failure_never_raises(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    r = Recorder(boom=True)
    monkeypatch.setattr(plugins, "active", lambda: [r])
    hooks._LIBRARY_WARNED.discard("recorder")
    call()
    call()
    assert len(r.records) == 2
    assert capsys.readouterr().err.count("plugin recorder failed in after_request") == 1


def test_usage_fields_both_styles():
    assert plugin_api.usage_fields({"usage": {"prompt_tokens": 12, "completion_tokens": 5,
                                              "prompt_tokens_details": {"cached_tokens": 8}}}) == {
        "input_tokens": 12, "output_tokens": 5, "cache_read_tokens": 8, "cache_write_tokens": None}
    assert plugin_api.usage_fields({"usage": {"input_tokens": 3, "output_tokens": 9, "cache_read_input_tokens": 100,
                                              "cache_creation_input_tokens": 7}}) == {
        "input_tokens": 3, "output_tokens": 9, "cache_read_tokens": 100, "cache_write_tokens": 7}
    for bad in (None, [], "x", {"usage": "x"}, {"usage": {"prompt_tokens": True}}, {"usage": {"prompt_tokens": -1}}):
        assert set(plugin_api.usage_fields(bad).values()) == {None}
    assert plugin_api.usage_fields is ep.record_usage


def test_dispatch_records_unchanged(rec, tmp_path):
    """A8: core-built records keep their fields (the old `_dispatch` computation as the oracle); host_class None."""
    api = FakeAPI()
    ModelLens(tmp_path / "db.sqlite", tmp_path / "out").probe(URL, "gpt-4o-2024-08-06", transport=api,
                                                              guardrails=False)
    assert rec.records and all(r.host_class is None for r in rec.records)
    chat = [r for r in rec.records if r.method == "POST"]
    assert chat and all(r.input_tokens is not None and r.output_tokens == 5 for r in chat)
    assert all(r.cache_read_tokens is None and r.cache_write_tokens is None for r in chat)
