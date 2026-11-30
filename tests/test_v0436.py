# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.6 (plan, row E): E1 `--targets` lines naming one target in two spellings are refused;
E2 `Store.find_by_target` reads only candidate rows; E3 a plan-only sweep with nothing plannable exits 1. Offline."""
from __future__ import annotations

import json
import sqlite3

import pytest
from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.schemas import Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI

M = "gpt-4o-2024-08-06"
KEY = "sk-test-v0436-0123456789abcdefghij"


@pytest.fixture
def env(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    return tmp_path


def invoke(tmp, monkeypatch, api, args):
    monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args])


# ---------------------------------------------------------------- E1
@pytest.mark.parametrize("a, b", [("http://127.0.0.1/v1", "http://127.0.0.1/v1/"),
                                  ("http://127.0.0.1/v1", "HTTP://127.0.0.1:80/v1"),
                                  ("https://api.openai.com/v1", "openai")])           # a NAME and its URL (review m2)
def test_e1_two_spellings_of_one_target_are_refused(env, monkeypatch, a, b):
    f = env / "t.txt"
    f.write_text(f"{a} {M}\n{b} {M}\n")
    api = FakeAPI(served=M)
    r = invoke(env, monkeypatch, api, ["probe", "--targets", str(f), "--no-guardrails"])
    assert r.exit_code == 2 and "--targets lines 1 and 2 name the same target" in r.output, r.output
    assert api.log == []


@pytest.mark.parametrize("b", ["http://127.0.0.1:81/v1", "http://127.0.0.1/V1"])
def test_e1_another_port_or_path_case_is_accepted(env, monkeypatch, b):
    f = env / "t.txt"
    f.write_text(f"http://127.0.0.1/v1 {M}\n{b} {M}\n")
    r = invoke(env, monkeypatch, FakeAPI(served=M), ["probe", "--targets", str(f), "--plan-only", "--same-key-all-hosts"])
    assert r.exit_code == 0, r.output


# ---------------------------------------------------------------- E2
def _lens(tmp):
    return ModelLens(tmp / "db.sqlite", tmp / "out")


@pytest.mark.parametrize("stored, asked", [
    ("http://my_host.example/v1", "HTTP://my_host.example:80/v1/"),           # `_` in the host (review M2)
    ("http://h%41.example/v1", "http://h%41.example/v1/"),                     # `%` in the host
    ("http://[::1]/v1", "http://[::1]:80/v1"),                                 # IPv6 brackets
    ("https://ｈ.example/v1", "https://h.example/v1"),                          # fullwidth letter (review M1)
    ("https://bücher.example/v1", "https://xn--bcher-kva.example/v1/"),        # IDNA
    ("https://xn--bcher-kva.example/v1", "https://BÜCHER.example/v1"),         # non-ASCII case
])
def test_e2_spellings_found(env, stored, asked):
    assert ep.location_key(stored) == ep.location_key(asked)
    lz = _lens(env)
    try:
        p = lz.upsert(Target(kind="endpoint", location=stored, model_hint=M), [])
        assert lz.store.find_by_target("endpoint", asked, M).id == p.id
        assert lz.store.find_by_target("endpoint", asked, "other") is None
    finally:
        lz.close()


def test_e2_other_hosts_are_not_compared(env, monkeypatch):
    lz = _lens(env)
    try:
        for i in range(40):
            lz.upsert(Target(kind="endpoint", location=f"https://host{i}.example/v1", model_hint=M), [])
        want = lz.upsert(Target(kind="endpoint", location="https://target.example/v1", model_hint=M), [])
        seen = []
        real = ep.location_key
        monkeypatch.setattr(ep, "location_key", lambda u: seen.append(u) or real(u))
        assert lz.store.find_by_target("endpoint", "https://TARGET.example:443/v1/", M).id == want.id
        assert all("target.example" in u.lower() for u in seen) and len(seen) <= 3, seen
    finally:
        lz.close()


# ---------------------------------------------------------------- E3
def _bad_port(tmp, pid):
    c = sqlite3.connect(tmp / "db.sqlite")
    d = json.loads(c.execute("select data from profiles where id=?", (pid,)).fetchone()[0])
    d["target"]["location"] = "http://127.0.0.2:99999/v1"
    c.execute("update profiles set data=?, location=? where id=?", (json.dumps(d), d["target"]["location"], pid))
    c.commit()
    c.close()


def _two(tmp):
    lz = _lens(tmp)
    try:
        a = lz.upsert(Target(kind="endpoint", location="http://127.0.0.1:9/v1", model_hint="m1", api_style="openai"), [])
        b = lz.upsert(Target(kind="endpoint", location="http://127.0.0.2:9/v1", model_hint="m2", api_style="openai"), [])
        return a.id, b.id
    finally:
        lz.close()


@pytest.mark.parametrize("as_json", [False, True])
def test_e3_nothing_plannable_exits_1(env, monkeypatch, as_json):
    a, b = _two(env)
    _bad_port(env, b)
    sqlite3.connect(env / "db.sqlite").execute("delete from profiles where id=?", (a,)).connection.commit()
    api = FakeAPI(served=M)
    r = invoke(env, monkeypatch, api, ["drift", "--all", "--plan-only", *(["--json"] if as_json else [])])
    assert r.exit_code == 1 and "no profile could be planned" in r.output, r.output
    assert "local model" not in r.output and api.log == []
    if as_json:
        assert "{" not in r.output.split("Error:")[0]


def test_e3_one_plannable_profile_still_exits_0(env, monkeypatch):
    a, b = _two(env)
    _bad_port(env, b)
    r = invoke(env, monkeypatch, FakeAPI(served=M), ["drift", "--all", "--plan-only"])
    assert r.exit_code == 0 and "plan only: nothing was sent" in r.output and b in r.output, r.output
