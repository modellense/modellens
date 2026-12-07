# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.52.1 addendum K5 (AT7): drift never stores a served id (or any reply-derived string) that echoes the key, and
`drift --provider <key>` never prints it. Probe is the control. In-process fakes only; no network."""
from __future__ import annotations

import sqlite3

import pytest
from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.testing import FakeAPI

KEY = "zq-v0521-k5-Secret0123456789abcdef"
URL = "http://127.0.0.1:9/v1"
MODEL = "qwen2.5-0.5b-instruct"


class Echo(FakeAPI):
    """The served id (and a header, and the error text) echo whatever key the request carried."""

    def __init__(self, echo: bool):
        super().__init__(served=MODEL, headers={"server": "stub", "openai-organization": "org-x"})
        self.echo = echo

    def __call__(self, method, url, headers, body, **kw):
        status, hdrs, doc = super().__call__(method, url, headers, body)
        if not self.echo:
            return status, hdrs, doc
        if isinstance(doc, dict) and "data" in doc:
            doc = {"data": [{"id": f"{MODEL}-{KEY}"}, {"id": MODEL}]}
        elif isinstance(doc, dict) and "model" in doc:
            doc = {**doc, "model": f"{MODEL}-{KEY}", "system_fingerprint": f"fp_{KEY}"}
            hdrs = {**hdrs, "server": f"stub {KEY}", "openai-organization": KEY}
        return status, hdrs, doc


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    return tmp_path


def run(tmp, args, monkeypatch, transport):
    monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], catch_exceptions=False)


def no_key_in_db(tmp):
    db = tmp / "db.sqlite"
    con = sqlite3.connect(db)
    try:
        for table in ("profiles", "history"):
            for row in con.execute(f"SELECT * FROM {table}"):
                assert KEY not in repr(row), table
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        con.close()
    for f in tmp.glob("db.sqlite*"):
        assert KEY.encode() not in f.read_bytes(), f.name


def probe(tmp, monkeypatch, echo):
    r = run(tmp, ["probe", URL, "--model", MODEL, "--no-guardrails"], monkeypatch,
            Echo(echo))
    assert r.exit_code in (0, 1), r.output
    from modellens.service import ModelLens
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    try:
        return lens.store.list()[0]["id"]
    finally:
        lens.close()


def test_at7_probe_control(env, monkeypatch):
    probe(env, monkeypatch, True)
    no_key_in_db(env)


def test_at7_drift_model_id_and_sweep_store_no_key(env, monkeypatch):
    pid = probe(env, monkeypatch, False)
    r = run(env, ["drift", pid], monkeypatch, Echo(True))
    assert r.exit_code in (0, 3, 4), r.output
    assert KEY not in r.output
    no_key_in_db(env)
    r = run(env, ["drift", "--all"], monkeypatch, Echo(True))
    assert KEY not in r.output
    no_key_in_db(env)


def test_at7_drift_provider_error_prints_no_key(env, monkeypatch):
    r = run(env, ["drift", "--provider", KEY], monkeypatch, Echo(True))
    assert r.exit_code != 0 and "no provider" in r.output and KEY not in r.output


def test_work_review_m1_probe_without_model_never_picks_a_key_echoing_id(env, monkeypatch):
    r = run(env, ["probe", URL, "--no-guardrails"], monkeypatch, Echo(True))
    assert r.exit_code in (0, 1), r.output
    assert KEY not in r.output
    no_key_in_db(env)
    from modellens.service import ModelLens
    lens = ModelLens(env / "db.sqlite", env / "out")
    try:
        assert lens.get(lens.store.list()[0]["id"]).target.model_hint == MODEL   # the next listed id
    finally:
        lens.close()


def test_work_review_m1_first_model_skips_scrubbed_ids():
    assert ep.first_model([f"m-{KEY}", "m"], "openai", KEY) == "m"
    assert ep.first_model(["sk-" + "a" * 30, "m"], "openai", None) == "m"
    assert ep.first_model(["a", "b"], "openai", KEY) == "a"
