# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.60.0: the check ladder end to end through the CLI with an in-process
fleet of fake deployments. Every request is recorded with its Authorization header: the assertions are about where each key
went (and where none went)."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, drift, keys
from modellens.detectors import endpoint as ep
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI
from test_v0340_parallel import Fleet

ANON = "http://anonhost:1/v1"             # one label: public for the key rules, no host-details stage
OA, GQ = "https://api.openai.com/v1", "https://api.groq.com/v1"
M = "gpt-4o-2024-08-06"
KM, KO, KG = "mll-ladder-generic-0123456789", "oa-ladder-test-0123456789", "gq-ladder-test-0123456789"


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    for var, _names in keys.VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv(keys.ENV, raising=False)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")


def run(tmp_path, args, monkeypatch, transport, env=None):
    monkeypatch.setattr(ep, "requests_transport", transport)
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: False, raising=False)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args], env=env or {})


def profiles(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        return [lz.get(r["id"]) for r in lz.store.list()]
    finally:
        lz.close()


def auths(fleet, host=None):
    return {x[5] for x in fleet.log if host is None or x[0] == host}


# ---------------------------------------------------------------- probe: a remote host without a bound key
def test_remote_host_without_a_key_gets_the_anonymous_checks_only(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["probe", ANON, "--model", M], monkeypatch, f)
    assert r.exit_code == 0, r.output
    assert auths(f) == {None}
    posts = [x for x in f.log if x[1] == "POST"]
    assert len(posts) == 1 and posts[0][2] == ANON + "/chat/completions"         # tier 1: one anonymous check
    (p,) = profiles(tmp_path)
    assert p.get("deployment.recon") == "keyless" and p.get("deployment.keyless_chat") is not None
    assert "checks: anonymous ✓ · chat check ✓ · keyed – (no key bound to this host" in r.output


def test_plan_document_names_each_tier(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["probe", ANON, "--model", M, "--plan-only", "--json"], monkeypatch, f)
    assert r.exit_code == 0, r.output
    lad = json.loads(r.stdout)["targets"][0]["ladder"]
    assert lad["anonymous"] is True and lad["chat_check"] is True and lad["keyed"] is None
    assert f.log == []


def test_auth_key_without_a_bound_key_is_exit_2_and_sends_nothing(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["probe", ANON, "--model", M, "--auth", "key"], monkeypatch, f)
    assert r.exit_code == 2 and "no key is bound to http://anonhost:1" in r.output and f.log == []


def test_one_explicit_target_takes_an_unshaped_key_and_skip_drops_the_check(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["probe", ANON, "--model", M, "--skip", "chat-check", "--intensity", "0"], monkeypatch, f,
            env={keys.ENV: KM})
    assert r.exit_code == 0, r.output
    assert auths(f) == {f"Bearer {KM}"}                                    # no anonymous request at all
    assert KM not in r.output


def test_a_bound_host_gets_the_key_and_unbind_takes_it_away(tmp_path, monkeypatch):
    f = Fleet({("https://anonhost:1/v1", M): FakeAPI(served=M), (ANON, "other"): FakeAPI(served="other")})
    t = tmp_path / "t.txt"
    t.write_text(f"https://anonhost:1/v1 {M}\nhttps://otherhost:1/v1 {M}\n")
    env = {keys.ENV: KM}
    assert run(tmp_path, ["keys", "bind", "https://anonhost:1"], monkeypatch, f, env=env).exit_code == 0
    assert keys.bound() == ["https://anonhost:1"]
    raw = (tmp_path / "home" / "keys.json").read_bytes()
    assert KM.encode() not in raw                                          # bindings only, never a value
    r = run(tmp_path, ["probe", "--targets", str(t), "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    creds = [tg["credentials"].get("sent") for tg in json.loads(r.stdout)["targets"]]
    assert creds == [True, False]                                          # the bound host only
    assert run(tmp_path, ["keys", "unbind", "https://anonhost:1"], monkeypatch, f, env=env).exit_code == 0
    r = run(tmp_path, ["probe", "--targets", str(t), "--plan-only", "--json"], monkeypatch, f, env=env)
    assert [tg["credentials"].get("sent") for tg in json.loads(r.stdout)["targets"]] == [False, False]


# ----------------------------------------------------------------: two vendors in one parallel list
def test_two_vendor_variables_each_reach_only_their_own_origin(tmp_path, monkeypatch):
    f = Fleet({(OA, M): FakeAPI(served=M), (GQ, "llama-x"): FakeAPI(served="llama-x")})
    t = tmp_path / "t.txt"
    t.write_text(f"{OA} {M}\n{GQ} llama-x\n")
    env = {"OPENAI_API_KEY": KO, "GROQ_API_KEY": KG, keys.ENV: KM}
    r = run(tmp_path, ["probe", "--targets", str(t), "--intensity", "0", "--no-guardrails",
                       "--parallel", "2"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    assert auths(f, "https://api.openai.com/v1") <= {f"Bearer {KO}", None}
    assert auths(f, "https://api.groq.com/v1") <= {f"Bearer {KG}", None}
    assert f"Bearer {KO}" in auths(f) and f"Bearer {KG}" in auths(f)
    assert f"Bearer {KM}" not in auths(f)                                  # the generic key went nowhere
    assert "note: key OPENAI_API_KEY → https://api.openai.com:443" in r.output
    for x in f.log:
        assert not (x[1] == "POST" and x[2].endswith("/chat/completions") and x[5] is None and "max_tokens\": 1" not
                    in x[3]), x                                            # an unkeyed POST is only the check


# ---------------------------------------------------------------- drift (D1)
def test_anonymous_drift_of_a_keyless_profile_is_stored_and_never_keyed(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    assert run(tmp_path, ["probe", ANON, "--model", M], monkeypatch, f).exit_code == 0
    (p,) = profiles(tmp_path)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    before = len(lz.store.history_profiles(p.id, None))
    lz.close()
    f.log.clear()
    import time
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 2 * 86400)          # the chat check is due again
    r = run(tmp_path, ["drift", p.id, "--json"], monkeypatch, f, env={keys.ENV: KM})
    assert r.exit_code in (0, 3), r.output
    assert f.log and auths(f) == {None}                                    # keyless-only: never the key
    doc = json.loads(r.stdout)
    assert drift.NOKEY_LISTING_NOTE in doc["notes"]                          # v0.71.0: its public listing counts too
    (p2,) = profiles(tmp_path)
    assert p2.get("deployment.drift_checked_at") is not None
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    assert len(lz.store.history_profiles(p.id, None)) == before + 1       # a history row for this run
    lz.close()


def test_drift_auth_key_on_a_keyless_profile_is_exit_2(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    assert run(tmp_path, ["probe", ANON, "--model", M], monkeypatch, f).exit_code == 0
    (p,) = profiles(tmp_path)
    f.log.clear()
    r = run(tmp_path, ["drift", p.id, "--auth", "key"], monkeypatch, f, env={keys.ENV: KM})
    assert r.exit_code == 2 and f.log == []


# ----------------------------------------------------------------: imported-only profiles never get a key
def _imported(tmp_path) -> str:
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        p = build_profile(Target(kind="endpoint", location=ANON, model_hint=M, api_style="openai"),
                          [Evidence(field="deployment.server", value="x", confidence=0.4, source="aimap:scan")])
        lz.store.save(p)
        return p.id
    finally:
        lz.close()


def test_imported_only_profile_evaluate_sends_no_key(tmp_path, monkeypatch):
    pid = _imported(tmp_path)
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["evaluate", pid, "--suite", "arith-smoke", "--limit", "1"], monkeypatch, f, env={keys.ENV: KM})
    assert f.log and auths(f) == {None}, r.output
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        assert keys.pick_stored(lz.get(pid), explicit=True) is None          # chat and drift ask the same rule
    finally:
        lz.close()


# ---------------------------------------------------------------- the plan's top-level `needs_confirm` (mll-gui)
def test_needs_confirm_is_false_for_an_anonymous_plan_and_true_with_a_key(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["probe", ANON, "--model", M, "--plan-only", "--json"], monkeypatch, f)
    doc = json.loads(r.stdout)
    assert doc["needs_confirm"] is False
    r = run(tmp_path, ["probe", ANON, "--model", M, "--plan-only", "--json"], monkeypatch, f, env={keys.ENV: KM})
    doc = json.loads(r.stdout)
    assert doc["targets"][0]["credentials"]["sent"] is True and doc["needs_confirm"] is True
    t = tmp_path / "t.txt"
    t.write_text(f"{ANON} {M}\n{OA} {M}\n")
    r = run(tmp_path, ["probe", "--targets", str(t), "--plan-only", "--json"], monkeypatch, f,
            env={"OPENAI_API_KEY": KO})
    doc = json.loads(r.stdout)
    assert [x["credentials"]["sent"] for x in doc["targets"]] == [False, True] and doc["needs_confirm"] is True
    assert f.log == []


def test_needs_confirm_rule():
    from modellens.hooks import needs_confirm
    anon = {"credentials": {"sent": False}, "stages": [{"credentials": "none", "requests_max": 3}]}
    assert needs_confirm([anon]) is False and needs_confirm([]) is False
    assert needs_confirm([anon, {"credentials": {"sent": None}, "stages": []}]) is True       # unknown = confirm
    assert needs_confirm([{"credentials": {"sent": False}, "stages": [{"credentials": "key", "requests_max": 1}]}])


# ----------------------------------------------------------------: imported-only = no key anywhere
def test_m1_imported_only_profile_evaluate_plan_sends_no_key(tmp_path, monkeypatch):
    pid = _imported(tmp_path)
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    r = run(tmp_path, ["evaluate", pid, "--plan-only", "--json"], monkeypatch, f,
            env={keys.ENV: KM})
    assert r.exit_code == 0, r.output
    assert json.loads(r.stdout)["targets"][0]["credentials"]["sent"] is False and f.log == []


# ----------------------------------------------------------------: the send-time origin refusal
def test_m3_a_key_never_goes_to_another_origin_at_send_time():
    sent = []

    def transport(method, url, headers, body):
        sent.append(url)
        return 200, {}, b"{}"
    c = ep.client_for("https://api.openai.com/v1", M, "openai", KO, transport)
    assert c.key_origin == keys.origin("https://api.openai.com/v1")
    c.key_origin = keys.origin("https://other.example.com/v1")             # as if bound elsewhere
    with pytest.raises(ep.KeyOriginError):
        c.chat("hi", max_tokens=1)
    assert sent == []


# ----------------------------------------------------------------: what a bind accepts
def test_m2_bind_refuses_plain_http_to_a_remote_host():
    with pytest.raises(ValueError):
        keys.bind("http://api.example.com")
    assert keys.bind("http://127.0.0.1:8080")[0] == "http://127.0.0.1:8080"
    assert keys.bind("https://api.example.com")[0] == "https://api.example.com:443"


# ---------------------------------------------------------------- field trial: an error row always says why
def test_fld_sweep_row_with_nothing_compared_names_it():
    from modellens import drift as dm
    res = dm.Result("abcdef012345", dm.EXIT_ERROR, [], [], ["listed"], {}, None, 3)
    row = dm.SweepRow("abcdef012345", "m", "error", dm.EXIT_ERROR, result=res)
    assert row.line().endswith(dm.NOTHING_COMPARED)


# ---------------------------------------------------------------- owner item 1 (2026-12-11): local hosts and the key
LOC = "http://127.0.0.1:7/v1"


def _creds(r):
    return json.loads(r.stdout)["targets"][0]["credentials"]


def test_item1_local_profile_gets_no_key_unless_bound_or_auth_key(tmp_path, monkeypatch):
    f = Fleet({(LOC, M): FakeAPI(served=M)})
    r = run(tmp_path, ["probe", LOC, "--model", M, "--no-guardrails"], monkeypatch, f)
    assert r.exit_code == 0 and auths(f) == {None}, r.output          # first probed without a key (none set)
    (p,) = profiles(tmp_path)
    env = {keys.ENV: KM}
    r = run(tmp_path, ["drift", p.id, "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0 and _creds(r) == {"sent": False, "reason": ep.NOT_BOUND_REASON}, r.output
    r = run(tmp_path, ["chat", p.id, "-m", "hi", "--plan-only"], monkeypatch, f, env=env)
    assert r.exit_code == 0 and "credentials: none" in r.output, r.output
    r = run(tmp_path, ["drift", p.id, "--auth", "key", "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0 and _creds(r)["sent"] is not False, r.output       # --auth key names it
    f.log.clear()
    r = run(tmp_path, ["drift", p.id], monkeypatch, f, env=env)
    assert auths(f) == {None} and KM not in r.output                            # the real run: no key
    keys.bind("http://127.0.0.1:7")
    r = run(tmp_path, ["drift", p.id, "--plan-only", "--json"], monkeypatch, f, env=env)
    assert _creds(r)["sent"] is not False, r.output                            # bound: the key goes


# ---------------------------------------------------------------- owner item 5: --bound-keys-only (the GUI's probes)
def test_item5_bound_keys_only_drops_the_one_target_rule(tmp_path, monkeypatch):
    _imported(tmp_path)
    f = Fleet({(ANON, M): FakeAPI(served=M)})
    env = {keys.ENV: KM}
    r = run(tmp_path, ["probe", ANON, "--model", M, "--plan-only", "--json"], monkeypatch, f, env=env)
    assert _creds(r)["sent"] is not False, r.output                       # typed on the CLI: the one target
    r = run(tmp_path, ["probe", ANON, "--model", M, "--bound-keys-only", "--plan-only", "--json"], monkeypatch, f,
            env=env)
    assert r.exit_code == 0 and _creds(r)["sent"] is False, r.output
    r = run(tmp_path, ["probe", ANON, "--model", M, "--bound-keys-only", "--auth", "key"], monkeypatch, f, env=env)
    assert r.exit_code == 2 and f.log == []
    f.log.clear()
    r = run(tmp_path, ["probe", ANON, "--model", M, "--bound-keys-only"], monkeypatch, f, env=env)
    assert auths(f) == {None} and KM not in r.output
    # the core decides; a URL with no stored profile keeps the one-target rule, a list line too
    new = "http://newhost:1/v1"
    r = run(tmp_path, ["probe", new, "--model", M, "--bound-keys-only", "--plan-only", "--json"], monkeypatch, f, env=env)
    assert _creds(r)["sent"] is not False, r.output
    tf = tmp_path / "one.txt"
    tf.write_text(f"{ANON}/chat/completions {M}\n", encoding="utf-8")                 # another spelling of the stored one
    r = run(tmp_path, ["probe", "--targets", str(tf), "--bound-keys-only", "--plan-only", "--json"], monkeypatch, f,
            env=env)
    assert r.exit_code == 0 and _creds(r)["sent"] is False, r.output


# ---------------------------------------------------------------- owner item 4: a sweep names its key variables
def test_item4_sweep_plan_names_the_key_variables_never_the_values(tmp_path, monkeypatch):
    f = Fleet({(OA, M): FakeAPI(served=M), (ANON, M): FakeAPI(served=M)})
    for u, e in ((OA, {"OPENAI_API_KEY": KO}), (ANON, {})):
        assert run(tmp_path, ["probe", u, "--model", M, "--no-guardrails"], monkeypatch, f,
                   env=e).exit_code == 0
    env = {"OPENAI_API_KEY": KO, keys.ENV: KM}
    r = run(tmp_path, ["drift", "--all", "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["key_vars"] == {"OPENAI_API_KEY": ["https://api.openai.com:443"]}
    assert "keys: OPENAI_API_KEY → https://api.openai.com:443" in doc["notes"]
    r = run(tmp_path, ["drift", "--all", "--plan-only"], monkeypatch, f, env=env)
    assert "note: keys: OPENAI_API_KEY → https://api.openai.com:443" in r.output
    assert KO not in r.output and KM not in r.output


# ---------------------------------------------------------------- owner item 3: an anonymous listing is never a major
class _KeyedListing(FakeAPI):
    """Lists more models with a key than without one (as gateways do)."""

    def __call__(self, method, url, headers, body):
        if url.endswith("/models") and not any(k.lower() == "authorization" for k in (headers or {})):
            self.log.append((method, url, body))
            return 200, {}, {"data": [{"id": self.served}]}
        return super().__call__(method, url, headers, body)


def test_item3_anonymous_drift_of_a_keyed_profile_never_reports_the_listing(tmp_path, monkeypatch):
    f = Fleet({(ANON, M): _KeyedListing(served=M)})
    r = run(tmp_path, ["probe", ANON, "--model", M, "--no-guardrails"], monkeypatch, f,
            env={keys.ENV: KM})
    assert r.exit_code == 0 and auths(f) - {None}, r.output              # keyed (the one named target)
    (p,) = profiles(tmp_path)
    for _ in range(2):
        r = run(tmp_path, ["drift", p.id, "--json"], monkeypatch, f)     # no key now: anonymous
        assert r.exit_code == 0, r.output                                 # the listing answered
        doc = json.loads(r.stdout)
        assert not any(c["signal"] == "listed" for c in doc["changes"]), doc
        assert "listed" in doc["not_compared"]


def test_recheck_m3_local_profile_measured_with_a_key_gets_a_note(tmp_path, monkeypatch):
    f = Fleet({(LOC, M): FakeAPI(served=M)})
    env = {keys.ENV: KM}
    r = run(tmp_path, ["probe", LOC, "--model", M, "--no-guardrails"], monkeypatch, f, env=env)
    assert r.exit_code == 0 and auths(f) - {None}, r.output             # typed: the one target, keyed
    (p,) = profiles(tmp_path)
    r = run(tmp_path, ["drift", p.id, "--plan-only"], monkeypatch, f, env=env)
    assert "is a local host: MODELLENS_API_KEY is not sent there unless bound" in r.output
    assert "credentials: none (no key bound to this host" in r.output
    r = run(tmp_path, ["drift", "--all", "--plan-only"], monkeypatch, f, env=env)
    assert "on a local host measured with a key get none now" in r.output
    keys.bind("http://127.0.0.1:7")
    r = run(tmp_path, ["drift", p.id, "--plan-only"], monkeypatch, f, env=env)
    assert "is a local host" not in r.output and "→ http://127.0.0.1:7" in r.output


def test_recheck2_m2_stored_by_location_alone(tmp_path, monkeypatch):
    _imported(tmp_path)                                    # stored at ANON with model M
    f = Fleet({(ANON, "other-model"): FakeAPI(served="other-model")})
    env = {keys.ENV: KM}
    r = run(tmp_path, ["probe", ANON, "--model", "other-model", "--bound-keys-only", "--plan-only", "--json"],
            monkeypatch, f, env=env)
    assert r.exit_code == 0 and _creds(r)["sent"] is False, r.output
