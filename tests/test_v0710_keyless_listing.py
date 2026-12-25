# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.71.0 (plan): a drift of a profile first probed without a key compares and stores the
listing it reads without a credential. Fake transports only."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import pytest

from modellens import drift, listings, watchlist
from modellens.detectors import endpoint as ep
from modellens.refine import rebuild
from modellens.schemas import Evidence

from test_v0700_listing_drift import KEY, M, NOKEY, Router, entry
from v0530_helpers import FakeTime, lens, patch_loop, run

R1, R2 = "https://api.router.example/v1", "https://api.other.example/v1"
SWEEP = ["drift", "--all", "--host-interval", "0", "--skip", "chat-check"]
CRED = {"authorization", "x-api-key", "x-goog-api-key"}


class Rec(Router):
    """Router that keeps the headers of every request."""

    def __init__(self, *entries):
        super().__init__(*entries)
        self.sent = []

    def __call__(self, method, url, headers, body, **kw):
        self.sent.append((method, url, {k.lower() for k in headers or {}}))
        return super().__call__(method, url, headers, body)

    def reads(self, url=R1):
        return [x for x in self.sent if x[1].split("?")[0] == url + "/models"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    api = Rec()
    monkeypatch.setattr(ep, "requests_transport", api)
    return tmp_path, api


def seed(tmp, api, *models, url=R1):
    lz = lens(tmp)
    ids = [lz.probe(url, m, transport=api, no_key=True)[0].id for m in models]
    lz.close()
    api.sent.clear()
    return ids if len(ids) > 1 else ids[0]


def get(tmp, pid):
    lz = lens(tmp)
    try:
        return lz.get(pid)
    finally:
        lz.close()


def sweep(tmp, *more):
    return run(tmp / "db.sqlite", [*SWEEP, *more])


def record(p):
    return {c["signal"]: (c["from"], c["to"], c["severity"]) for c in p.get("deployment.drift") or []}


def test_1_a_sweep_reports_and_stores_the_change_once(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    before = get(tmp, pid)
    api.entries = [entry(alias_target="openai/gpt-next", context_length=64000, expiration_date="2099-01-08")]
    r = sweep(tmp)
    assert r.exit_code == 3, r.output
    p = get(tmp, pid)
    assert record(p) == {"alias target": ("(none)", "openai/gpt-next", "major"),
                         "listed context": ("128000", "64000", "minor"),
                         "listed expiry": ("(none)", "2099-01-08", "minor")}
    assert p.get("deployment.alias_target") == "openai/gpt-next" and p.get("deployment.context_length") == 64000
    assert p.get("deployment.listing_read") > before.get("deployment.listing_read")
    assert ep.keyless_profile(p)                                         # still never keyed
    assert len(api.sent) == 1 and not api.sent[0][2] & CRED              # the one request it sent before 0.71.0
    r = sweep(tmp)
    assert r.exit_code == 0 and record(get(tmp, pid)) == {}, r.output


def test_1_the_single_drift_says_what_it_compared(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    api.entries = [entry(architecture={"tokenizer": "Llama3"})]
    r = run(tmp / "db.sqlite", ["drift", pid, "--skip", "chat-check"])
    assert r.exit_code == 3 and "listed tokenizer" in r.output, r.output
    assert drift.NOKEY_LISTING_NOTE in r.output and drift.NOKEY_NOTE not in r.output


def test_2_a_model_that_leaves_and_comes_back(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    api.entries = [entry("other/c")]
    assert sweep(tmp).exit_code == 3
    p = get(tmp, pid)
    assert record(p) == {NOKEY: ("True", "False", "major")}
    assert p.get("deployment.context_length") == 128000                  # the last entry seen stays
    assert sweep(tmp).exit_code == 0
    api.entries = [entry(context_length=1000)]
    assert sweep(tmp).exit_code == 3
    assert set(record(get(tmp, pid))) == {NOKEY, "listed context"}


def test_2_one_read_per_base_and_every_profile_there_is_updated(env):
    tmp, api = env
    api.entries = [entry(), entry("x/foo-abliterated")]
    a, b = seed(tmp, api, M, "other/a")
    lz = lens(tmp)                                        # lists stored before 0.70.0 have no read time
    for pid in (a, b):
        p = lz.get(pid)
        p.evidence = [e for e in p.evidence if e.field != "deployment.listing_read"]
        lz.store.save(rebuild(p))
    rules, _ = watchlist.load(user=False)
    assert watchlist.endpoint_rows([lz.get(a), lz.get(b)], rules)
    lz.close()
    api.entries = [entry()]
    assert sweep(tmp).exit_code == 0
    assert len(api.reads()) == 1
    ps = [get(tmp, a), get(tmp, b)]
    assert all("x/foo-abliterated" not in p.get("deployment.available_models") for p in ps)
    assert not watchlist.endpoint_rows(ps, rules)


def test_2_without_a_model_id_no_entry_of_another_model_is_taken(env):
    tmp, api = env
    lz = lens(tmp)
    pid = lz.probe(R1, None, transport=api, no_key=True)[0].id
    lz.close()
    api.entries = [entry(context_length=5)]
    r = sweep(tmp)
    assert r.exit_code == 0, r.output
    p = get(tmp, pid)
    assert p.get("deployment.context_length") is None and not record(p)


@pytest.mark.parametrize("status", [401, 429, 500])
def test_3_a_failed_listing_keeps_everything(env, status):
    tmp, api = env
    pid = seed(tmp, api, M)
    before = get(tmp, pid)
    api.status = status
    assert sweep(tmp).exit_code == 1
    p = get(tmp, pid)
    assert p.evidence == before.evidence and p.updated_at == before.updated_at


def test_3_a_keyed_profile_without_its_key_is_as_before(env, monkeypatch):
    tmp, api = env
    lz = lens(tmp)
    pid = lz.probe(R1, M, transport=api, guardrails=False)[0].id
    lz.close()
    api.entries = [entry(alias_target="openai/b")]
    r = run(tmp / "db.sqlite", [*SWEEP, "--auth", "anonymous"])
    p = get(tmp, pid)
    assert r.exit_code == 0 and p.get("deployment.alias_target") is None and not record(p)
    assert not [e for e in p.evidence if e.source == "keyless:GET /models"]


def test_3_a_cut_list_is_no_proof(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    api.entries, api.top = [entry("other/c")], {"has_more": True}
    assert sweep(tmp).exit_code == 0
    p = get(tmp, pid)
    assert not record(p) and p.get("deployment.available_models_capped")
    api.entries, api.top = [entry()], {}
    assert sweep(tmp).exit_code == 0
    assert get(tmp, pid).get("deployment.available_models_capped") is None     # a complete list drops the mark


def test_4_a_record_of_a_signal_not_compared_stays_and_corrections_win(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    lz = lens(tmp)
    p = lz.get(pid)
    old = {"signal": "certificate subject", "stage": "tls", "from": "A", "to": "B", "severity": "major"}
    p.evidence.append(Evidence(field="deployment.drift", value=[old], confidence=0.9, source=drift.SOURCE))
    lz.store.save(rebuild(p))
    lz.correct(pid, corrections={"deployment.context_length": 7})
    lz.close()
    api.entries = [entry(context_length=64000)]
    assert sweep(tmp).exit_code == 3
    p = get(tmp, pid)
    assert set(record(p)) == {"certificate subject", "listed context"} and p.get("deployment.context_length") == 7


def test_4_a_listing_that_became_public(env):
    tmp, api = env
    api.status = 401
    pid = seed(tmp, api, M)
    assert get(tmp, pid).get("deployment.auth").startswith("required")
    api.status = 200
    r = sweep(tmp)
    assert r.exit_code == 3, r.output
    p = get(tmp, pid)
    assert p.get("deployment.auth") == "public listing" and M in p.get("deployment.available_models")


def test_5_repeat(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    before = get(tmp, pid)
    api.script = [[entry()], [entry("other/c")], [entry()]]
    r = sweep(tmp, "--repeat", "3")
    assert r.exit_code == 3 and "listed (no key) 1/3" in r.output, r.output
    assert get(tmp, pid).updated_at == before.updated_at                 # intermittent: reported, not stored
    api.entries = [entry(alias_target="openai/b")]
    assert sweep(tmp, "--repeat", "2").exit_code == 3
    assert set(record(get(tmp, pid))) == {"alias target"}


def test_5_two_hosts_in_parallel(env):
    tmp, api = env
    a, b = seed(tmp, api, M), seed(tmp, api, M, url=R2)
    api.entries = [entry(alias_target="openai/b")]
    assert sweep(tmp, "--parallel", "4").exit_code == 3
    assert all(set(record(get(tmp, x))) == {"alias target"} for x in (a, b))
    assert len(api.reads(R1)) == len(api.reads(R2)) == 1


# ---------------------------------------------------------------- --every

def loop(monkeypatch, start, seconds):
    ft = FakeTime(start)
    patch_loop(monkeypatch, ft, on_wait=lambda f, s: f.now > start + seconds)


def test_6_every_reads_a_listing_once_a_day(env, monkeypatch):
    tmp, api = env
    pid = seed(tmp, api, M)
    api.entries = [entry(alias_target="openai/b")]
    loop(monkeypatch, time.time() + 60, 3000)             # read minutes ago by the probe: not due
    r = sweep(tmp, "--every", "15m")
    assert r.exit_code == 130 and api.reads() == [], r.output
    lz = lens(tmp)
    p = lz.get(pid)
    past = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    for e in p.evidence:
        if e.field == listings.READ_FIELD:
            e.value = past
    lz.store.save(rebuild(p))
    lz.close()
    loop(monkeypatch, time.time() + 60, 3000)
    r = sweep(tmp, "--every", "15m")
    assert r.exit_code == 130 and len(api.reads()) == 1, r.output       # four runs, one read
    assert set(record(get(tmp, pid))) == {"alias target"}
    assert not any(h & CRED for _, _, h in api.sent)


def test_6_every_leaves_out_a_profile_without_a_public_list(env, monkeypatch):
    tmp, api = env
    api.status = 401
    pid = seed(tmp, api, M)
    loop(monkeypatch, time.time() + 2 * 86400, 60)
    r = sweep(tmp, "--every", "15m")
    assert r.exit_code == 130 and api.sent == [], r.output
    assert "1 keyless-only profile not swept" in r.output and pid in r.output


def test_6_every_still_sends_the_check_of_a_profile_it_sweeps(env, monkeypatch):
    tmp, api = env
    seed(tmp, api, M)
    loop(monkeypatch, time.time() + 2 * 86400, 60)
    r = run(tmp / "db.sqlite", ["drift", "--all", "--host-interval", "0", "--every", "15m"])
    assert r.exit_code == 130, r.output
    posts = [x for x in api.sent if x[0] == "POST"]
    assert len(posts) == 1 and len(api.reads()) == 1 and not any(h & CRED for _, _, h in api.sent)
    assert urlsplit(posts[0][1]).path == "/v1/chat/completions"


# ----------------------------------------------------------------: B1, M1-M3, m1-m4

CERT = {"protocol": "TLSv1.3", "cipher": "X", "cert": {"subject_o": "Router Inc", "issuer_o": "CA"}}


@pytest.fixture
def tls(monkeypatch):
    """Every drift client reports a certificate, as over https."""
    real = drift._measure

    def measured(*a, **kw):
        m = real(*a, **kw)
        m.tls, m.tls_seen = dict(CERT), 1
        return m
    monkeypatch.setattr(drift, "_measure", measured)


def test_b1_the_key_never_goes_to_it_after_a_drift_and_a_keyless_probe(env, tls):
    from modellens import keys
    tmp, api = env
    pid = seed(tmp, api, M)
    keys.bind(R1)
    try:
        assert sweep(tmp).exit_code == 0
        assert any(e.source == "measure:tls" for e in get(tmp, pid).evidence)
        seed(tmp, api, M)
        assert ep.keyless_profile(get(tmp, pid))
        api.entries = [entry(alias_target="openai/b")]
        assert sweep(tmp).exit_code == 3
        lz = lens(tmp)                                    # one that lost its marker before 0.71.0
        p = lz.get(pid)
        p.evidence = [e for e in p.evidence if e.source != "keyless:recon"]
        lz.store.save(rebuild(p))
        lz.close()
        assert get(tmp, pid).get("deployment.recon") is None and ep.keyless_profile(get(tmp, pid))
        sweep(tmp)
        assert api.sent and not any(h & CRED for _, _, h in api.sent)
    finally:
        keys.unbind(R1)


def test_b1_a_profile_measured_with_a_key_is_not_keyless(env):
    tmp, api = env
    lz = lens(tmp)
    pid = lz.probe(R1, M, transport=api, guardrails=False)[0].id
    lz.probe(R1, M, transport=api, no_key=True)
    assert not ep.keyless_profile(lz.get(pid))
    lz.close()


@pytest.mark.parametrize("status", [500, 401])
def test_m1_a_failing_listing_is_asked_once_a_day(env, monkeypatch, status):
    from v0530_helpers import alert_rows
    tmp, api = env
    seed(tmp, api, M)
    api.status = status
    loop(monkeypatch, time.time() + 2 * 86400, 22 * 3600)
    assert sweep(tmp, "--every", "1h").exit_code == 130
    assert len(api.reads()) == 1 and len(alert_rows(tmp / "db.sqlite")) == 1


def test_m2_the_profiles_of_one_base_are_read_together(env, monkeypatch):
    tmp, api = env
    ids = seed(tmp, api, M, "other/a", "other/b")
    lz = lens(tmp)
    for pid, h in zip(ids, (22, 17, 12)):
        p = lz.get(pid)
        for e in p.evidence:
            if e.field == listings.READ_FIELD:
                e.value = (datetime.now(timezone.utc) - timedelta(hours=h)).isoformat()
        lz.store.save(rebuild(p))
    lz.close()
    loop(monkeypatch, time.time(), 22 * 3600)
    assert sweep(tmp, "--every", "1h").exit_code == 130
    assert len(api.reads()) == 1


def test_m3_a_listing_that_opens_is_an_exposure_change(env):
    tmp, api = env
    api.status = 401
    pid = seed(tmp, api, M)
    api.status = 200
    r = sweep(tmp)
    assert r.exit_code == 3 and record(get(tmp, pid)) == {"exposure": ("closed", "open", "major")}, r.output
    assert sweep(tmp).exit_code == 0


def test_m1_minor_a_failed_listing_says_so(env, tls):
    tmp, api = env
    pid = seed(tmp, api, M)
    api.status = 500
    r = run(tmp / "db.sqlite", ["drift", pid, "--skip", "chat-check"])
    assert drift.NOKEY_NO_LIST in r.output, r.output


def test_m4_minor_ids_that_are_not_strings(env):
    tmp, api = env
    pid = seed(tmp, api, M)
    api.entries = [entry(), entry(5)]
    assert sweep(tmp).exit_code == 0
    assert all(isinstance(i, str) for i in get(tmp, pid).get("deployment.available_models"))
