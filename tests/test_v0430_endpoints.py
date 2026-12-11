# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.0 D; review M5 and: pollinations and llm7, and the key rule: a remote
`auth: none` endpoint named by NAME never gets the key, and neither does any later run of the profile it stored."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, endpoints
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

KEY = "sk-test-v0430-keyrule-0123456789abcdef"
POLL = "https://gen.pollinations.ai/v1"
M = "openai-fast"
QUICK = ["--no-guardrails", "--intensity", "0"]      # v0.60.0: pre-0.60.0 default intensity


class Rec(FakeAPI):
    """FakeAPI that records the credential headers of every request (the transport never leaves the process)."""

    def __init__(self, **kw):
        super().__init__(served=M, **kw)
        self.sent = []

    def __call__(self, method, url, headers, body, **kw):
        self.sent.append((method, url, {k.lower(): v for k, v in (headers or {}).items()
                                        if k.lower() in ("authorization", "x-api-key")}))
        return super().__call__(method, url, headers, body)

    def keyed(self):
        return [x for x in self.sent if x[2]]


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)


def run(tmp_path, monkeypatch, api, args):
    monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


def creds(r):
    assert r.exit_code == 0, r.output
    return json.loads(r.stdout)["targets"][0]["credentials"]


# ---------------------------------------------------------------- AT7 the entries
def test_at7_entries():
    names = {e.name: e for e in endpoints.read_file(endpoints.FILE)}
    for name, base in (("pollinations", POLL), ("llm7", "https://api.llm7.io/v1")):
        e = names[name]
        assert (e.base_url, e.api_style, e.auth, e.docs, e.local) == (base, "openai", "none", None, False)


# ---------------------------------------------------------------- AT7 the probe by NAME
def test_at7_name_probe_sends_no_key_and_stores_none(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "pollinations", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    assert api.sent and api.keyed() == [] and all(u.startswith(POLL + "/") for _, u, _ in api.sent)
    assert "expects no key; none is sent" in r.stderr and f"mll probe {POLL}" in r.stderr
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        p = lz.store.find_by_target("endpoint", POLL, M)
        assert p.get("deployment.auth_header_used") == ep.NO_AUTH
    finally:
        lz.close()
    assert creds(run(tmp_path, monkeypatch, api, ["probe", "pollinations", "--model", M, "--plan-only", "--json"])) \
        == {"sent": False, "reason": "auth: none endpoint"}


def test_at7_name_probe_without_a_key(tmp_path, monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY")
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "llm7", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    assert api.sent and api.keyed() == [] and "expects no key" not in r.stderr
    c = creds(run(tmp_path, monkeypatch, api, ["probe", "llm7", "--model", M, "--plan-only", "--json"]))
    assert c["sent"] is False


def test_at7_the_url_form_sends_the_key(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", POLL, "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    assert api.keyed() and all(h.get("authorization") == f"Bearer {KEY}" for _, _, h in api.keyed())
    assert creds(run(tmp_path, monkeypatch, api, ["probe", POLL, "--model", M, "--plan-only", "--json"]))["sent"]


def test_at7_auth_header_with_such_a_name_is_refused(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "pollinations", "--model", M, "--auth-header", "bearer", *QUICK])
    assert r.exit_code != 0 and api.sent == []


def test_at7_local_auth_none_entries_unchanged(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "ollama", "--model", M, *QUICK])
    assert r.exit_code == 0 and api.keyed()            # a keyed probe still sends it (test_t9)


def test_at7_multi_target_name_is_no_second_credential_origin(tmp_path, monkeypatch):
    api = Rec()
    t = tmp_path / "t.txt"
    t.write_text(f"pollinations {M}\nhttp://127.0.0.1:9/v1 {M}\n")
    r = run(tmp_path, monkeypatch, api, ["probe", "--targets", str(t), *QUICK])
    assert r.exit_code == 0, r.output
    assert {u.split("/v1")[0] for _, u, _ in api.keyed()} == {"http://127.0.0.1:9"}


# ---------------------------------------------------------------- AT7 later runs of the stored profile
@pytest.fixture
def stored(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "pollinations", "--model", M, *QUICK])
    assert r.exit_code == 0, r.output
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        return lz.store.find_by_target("endpoint", POLL, M).id
    finally:
        lz.close()


@pytest.mark.parametrize("args", [["drift", "{pid}"], ["evaluate", "{pid}", "--suite", "arith-smoke",
                                                                           "--limit", "1"],
                                  ["chat", "{pid}", "-m", "hi", "--no-log"]])
def test_at7_drift_evaluate_chat_of_the_profile_send_no_key(tmp_path, monkeypatch, stored, args):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    args = [a.replace("{pid}", stored) for a in args]
    api = Rec()
    r = run(tmp_path, monkeypatch, api, args)
    assert r.exit_code in (0, 3), r.output
    assert api.sent and api.keyed() == []
    plan_args = args[:-1] if args[-1] == "--no-log" else args
    assert creds(run(tmp_path, monkeypatch, api, [*plan_args, "--plan-only", "--json"])) == \
        {"sent": False, "reason": "auth: none endpoint"}


def test_at7_fingerprint_build_of_the_profile_sends_no_key(tmp_path, monkeypatch, stored):
    c = ep.credential_origin(POLL, "openai", KEY, profile=_profile(tmp_path, stored))
    assert c == {"sent": False, "reason": "auth: none endpoint"}
    client = ep.client_for(POLL, M, "openai", KEY, Rec(), profile=_profile(tmp_path, stored), auth_header="bearer")
    assert client.api_key is None and client._headers() == {"content-type": "application/json"}


def _profile(tmp_path, pid):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        return lz.get(pid)
    finally:
        lz.close()


def test_at7_none_is_never_a_typed_header():
    with pytest.raises(ep.AuthHeaderError):
        ep.check_auth_header("openai", "none")
