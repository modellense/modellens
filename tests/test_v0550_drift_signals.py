# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.55.0 (plan with the revisions after review): exposure and certificate
changes as drift signals. Fake transports and an injected clock only: no network, no sleep. TLS facts are planted in
`tlsinfo`'s thread-local by the fake transport (the recording connection is covered by test_v0520_tls.py)."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest

from modellens import chatcheck, drift, tlsinfo, triage
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, ModelProfile, Target

from v0530_helpers import SWEEP, URL, FakeTime, Fleet, alert_rows, lens, patch_loop, run

KEY = "sk-v0550-drift-0123456789abcdef"
CRED = {"authorization", "x-api-key", "x-goog-api-key"}
HTTPS = "https://127.0.0.1:1/v1"


def cert(subject_o="Example Inc", issuer_o="Example CA", sha="a" * 64, serial="01"):
    return {"version": "TLSv1.3", "cipher": "TLS_AES_256_GCM_SHA384", "bits": 256,
            "subject": {"cn": "127.0.0.1", "o": subject_o}, "issuer": {"cn": "R1", "o": issuer_o},
            "san": ["127.0.0.1"], "san_count": 1, "not_before": "2026-11-01", "not_after": "2027-01-30",
            "serial": serial, "sha256": sha, "chain": 2}


class Gate:
    """`closed`: a request without a credential answers 401 (listing and chat); `error`: it answers 500 instead.
    `certs`: TLS facts planted for each https call, in turn (the last repeats)."""

    def __init__(self, inner):
        self.inner, self.closed, self.error, self.certs, self.calls = inner, True, False, [], 0
        self.log, self.by_listing, self.listings = [], False, 0     # by_listing: one cert per listing (per repeat)

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {}), body))
        if url.endswith("/models") and (headers or {}):
            self.listings += 1
        if self.certs and url.startswith("https://"):
            u = urlsplit(url)
            i = max(self.listings - 1, 0) if self.by_listing else self.calls
            c = self.certs[min(i, len(self.certs) - 1)]
            self.calls += 1
            tlsinfo._TLS.last = {"scheme": "https", "host": u.hostname, "port": u.port, **c}
        keyed = bool({k.lower() for k in (headers or {})} & CRED)
        if not keyed and self.error:
            return 500, {}, {"error": {"message": "upstream down"}}
        if not keyed and self.closed:
            return 401, {}, {"error": {"message": "missing API key"}}
        return self.inner(method, url, headers, body)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    return tmp_path


def setup_fleet(tmp, monkeypatch, models, url=URL, certs=None, no_key=False):
    gate = Gate(Fleet(models=models))
    gate.certs = list(certs or [])
    lz = lens(tmp)
    pids = {}
    for m in models:
        p, _ = lz.probe(url, m, transport=gate, guardrails=False, intensity=1,      # 1: the keyless stage too
                        **({"no_key": True} if no_key and m.startswith("m-k") else {}))
        pids[m] = p.id
    lz.close()
    gate.log.clear()
    monkeypatch.setattr(ep, "requests_transport", gate)
    if not no_key:                # v0.60.0 (owner item 1): a loopback host gets the key once bound
        from modellens import keys
        keys.bind(url)
    return gate, pids


def every_once(monkeypatch):
    ft = FakeTime()
    patch_loop(monkeypatch, ft, on_wait=lambda f, s: f.now > 1_800_000_000.0 + 60)
    return ft


def stored(tmp, pid) -> ModelProfile:
    lz = lens(tmp)
    try:
        return lz.store.get(pid)
    finally:
        lz.close()


def changes_of(p: ModelProfile, signal: str) -> list[dict]:
    return [c for c in (p.get("deployment.drift") or []) if c.get("signal") == signal]


# ---------------------------------------------------------------- AT1: severities
def test_at1_severity():
    assert drift.severity_of("exposure", "closed", "open") == "major"
    assert drift.severity_of("exposure", "open", "closed") == "minor"
    assert drift.severity_of("certificate subject", "Example Inc", "Other Ltd") == "major"
    assert drift.severity_of("certificate subject", drift.NO_ORG, "Other Ltd") == "minor"
    assert drift.severity_of("certificate subject", "Example Inc", drift.NO_ORG) == "minor"
    assert drift.severity_of("certificate issuer", "Example CA", "Other CA") == "minor"
    assert drift.severity_of("no such signal") == "major"
    assert "exposure" not in {s for sigs in drift.SIGNALS.values() for s in sigs}          # M1
    assert "certificate subject" not in {s for sigs in drift.SIGNALS.values() for s in sigs}


# ---------------------------------------------------------------- AT2: closed -> open through the anonymous check
def test_at2_every_closed_to_open_is_a_major_change_row_record_and_alert(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"])
    pid = pids["m-a"]
    assert drift.exposure_state(stored(env, pid)) == "closed"
    gate.closed = False
    every_once(monkeypatch)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "major"])
    assert r.exit_code == 130, r.output
    assert "m-a  drift: exposure" in r.output
    p = stored(env, pid)
    (c,) = changes_of(p, "exposure")
    assert (c["from"], c["to"], c["severity"], c["stage"]) == ("closed", "open", "major", "exposure")
    assert drift.exposure_state(p) == "open"
    rows = alert_rows(env / "db.sqlite")
    assert len(rows) == 1 and "exposure" in json.dumps(rows[0])


def test_at2_an_error_check_gives_no_exposure_change(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"])
    gate.closed, gate.error = False, True
    every_once(monkeypatch)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert r.exit_code == 130, r.output
    assert "exposure" not in r.output
    assert changes_of(stored(env, pids["m-a"]), "exposure") == []


def test_at2_an_unchanged_state_is_listed_unchanged_once(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"])
    every_once(monkeypatch)                                  # still closed: the check is refused
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert r.exit_code == 130, r.output
    assert "m-a  no drift" in r.output
    assert changes_of(stored(env, pids["m-a"]), "exposure") == []


def test_at2_a_check_only_profile_reports_and_records_its_flip(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a", "m-k"], no_key=True)     # one keyed profile: a sweep runs
    pid = pids["m-k"]
    p0 = stored(env, pid)
    assert drift.keyless_only(p0) and drift.exposure_state(p0) == "closed"
    gate.closed = False
    every_once(monkeypatch)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "major"])
    assert r.exit_code == 130, r.output
    assert f"{pid}  drift: exposure" in r.output
    p = stored(env, pid)
    assert changes_of(p, "exposure") and drift.keyless_only(p)          # M6: a record, still keyless-only
    to_k = [h for m, u, h, b in gate.log if isinstance(b, dict) and b.get("model") == "m-k"]
    assert len(to_k) == 1 and not any({k.lower() for k in h} & CRED for h in to_k)    # one check, never the key
    assert len(alert_rows(env / "db.sqlite")) == 1


# ---------------------------------------------------------------- M4: the baseline is the newest decided state
def _prof(outcome: str, at: str) -> ModelProfile:
    from modellens.refine import rebuild
    p = ModelProfile(target=Target(kind="endpoint", location=URL, model_hint="m", api_style="openai"))
    p.evidence = [Evidence(field=chatcheck.FIELD, value={"outcome": outcome, "status": None, "at": at},
                           confidence=chatcheck.CONFIDENCE, source=chatcheck.SOURCE)]
    return rebuild(p)


def test_m4_baseline_skips_undecided_rows():
    rows = [("2026-12-01T00:00:00+00:00", _prof("refused", "2026-12-01")),
            ("2026-12-02T00:00:00+00:00", _prof("not served", "2026-12-02"))]
    assert drift.exposure_state(rows[1][1]) is None
    assert drift.exposure_baseline(rows[1][1], rows) == "closed"
    assert drift.exposure_since(rows, "closed") == "2026-12-01T00:00:00+00:00"


# ---------------------------------------------------------------- AT3: a keyed probe of an existing profile
def test_at3_keyed_reprobe_whose_keyless_stage_opens_reports_exposure(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"])
    gate.closed = False
    lz = lens(env)
    p, details = lz.probe(URL, "m-a", transport=gate, guardrails=False, intensity=1)
    lz.close()
    ex = [c for c in details.get("drift") or [] if c["signal"] == "exposure"]
    assert ex and ex[0]["severity"] == "major" and ex[0]["to"] == "open"
    assert changes_of(stored(env, pids["m-a"]), "exposure")


# ---------------------------------------------------------------- AT4: certificates
def test_at4_issuer_change_minor_subject_change_major_renewal_quiet(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"], url=HTTPS, certs=[cert()])
    pid = pids["m-a"]
    assert stored(env, pid).get("deployment.tls")["issuer"]["o"] == "Example CA"
    # renewal: new serial and digest, same organisations -> unchanged
    gate.certs, gate.calls = [cert(sha="b" * 64, serial="02")], 0
    doc = json.loads(run(env / "db.sqlite", [*SWEEP, "--json"]).output)
    (row,) = [x["result"] for x in doc["rows"]]
    assert row["changes"] == [] and {"certificate subject", "certificate issuer"} <= set(row["unchanged"])
    assert stored(env, pid).get("deployment.tls")["sha256"] == "b" * 64          # the stored field is the new one
    # another CA, same subject -> minor
    gate.certs, gate.calls = [cert(issuer_o="Other CA", sha="c" * 64)], 0
    r = run(env / "db.sqlite", [*SWEEP, "--json"])
    doc = json.loads(r.output)
    (c,) = [c for row in doc["rows"] for c in row["result"]["changes"] if c["signal"].startswith("certificate")]
    assert (c["signal"], c["severity"], c["from"], c["to"]) == ("certificate issuer", "minor", "Example CA", "Other CA")
    # another subject organisation -> major
    gate.certs, gate.calls = [cert(subject_o="Other Ltd", issuer_o="Other CA", sha="d" * 64)], 0
    r = run(env / "db.sqlite", SWEEP)
    assert "m-a  drift: certificate subject" in r.output and r.exit_code == 3
    (c,) = changes_of(stored(env, pid), "certificate subject")
    assert (c["severity"], c["from"], c["to"]) == ("major", "Example Inc", "Other Ltd")


def test_at4_two_leaves_in_one_run_are_not_compared(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"], url=HTTPS, certs=[cert()])
    gate.certs, gate.calls = [cert(subject_o="Other Ltd", sha="e" * 64), cert(sha="f" * 64)], 0
    doc = json.loads(run(env / "db.sqlite", [*SWEEP, "--json"]).output)
    (row,) = [x["result"] for x in doc["rows"]]
    assert not any(c["signal"].startswith("certificate") for c in row["changes"])
    assert drift.CERT_SEVERAL_NOTE in row["notes"]


# ---------------------------------------------------------------- AT5: no TLS, no keyless measurement: 0.54.0 output
def test_at5_http_runs_never_mention_the_new_signals(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"])
    for args in (SWEEP, [*SWEEP, "--repeat", "2"], [*SWEEP, "--json"], [*SWEEP, "--repeat", "2", "--json"]):
        r = run(env / "db.sqlite", args)
        assert r.exit_code in (0, 3), r.output
        assert "certificate" not in r.output and "exposure" not in r.output, args


# ---------------------------------------------------------------- AT6: --history; M2: --repeat counts exposure once
def test_at6_history_lists_both(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"], url=HTTPS, certs=[cert()])
    gate.certs, gate.calls = [cert(subject_o="Other Ltd", sha="d" * 64)], 0
    run(env / "db.sqlite", SWEEP)
    gate.closed = False
    lz = lens(env)
    lz.probe(HTTPS, "m-a", transport=gate, guardrails=False, intensity=1)
    lz.close()
    r = run(env / "db.sqlite", ["drift", pids["m-a"], "--history", "--json"])
    sigs = [c["signal"] for c in json.loads(r.output)]
    assert "certificate subject" in sigs and "exposure" in sigs


def test_m2_repeat_counts_exposure_once(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"])
    gate.closed = False
    every_once(monkeypatch)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m", "--repeat", "2"])
    assert r.exit_code == 130, r.output
    assert "m-a  drift: exposure" in r.output
    (c,) = changes_of(stored(env, pids["m-a"]), "exposure")            # once, never a k/M repeat count
    assert c["severity"] == "major"


# ---------------------------------------------------------------- AT7: triage
def test_at7_triage_tiers():
    def prof(changes):
        p = ModelProfile(target=Target(kind="endpoint", location=URL, model_hint="m", api_style="openai"))
        p.evidence = [Evidence(field="deployment.drift", value=changes, confidence=0.9, source=drift.SOURCE)]
        from modellens.refine import rebuild
        return rebuild(p)
    major = {"signal": "exposure", "stage": "exposure", "from": "closed", "to": "open", "severity": "major"}
    minor = {"signal": "exposure", "stage": "exposure", "from": "open", "to": "closed", "severity": "minor"}
    assert {i["tier"] for i in triage.items_of(prof([major]))} == {2}
    assert {i["tier"] for i in triage.items_of(prof([minor]))} == {3}


# ----------------------------------------------------------------: a sweep of keyless-only profiles only
def test_f1_a_sweep_of_only_keyless_only_profiles_reports_its_flip(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-k"], no_key=True)
    pid = pids["m-k"]
    assert drift.keyless_only(stored(env, pid))
    gate.closed = False
    every_once(monkeypatch)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "major"])
    assert r.exit_code == 130, r.output
    assert f"{pid}  drift: exposure" in r.output and "no endpoint profiles" not in r.output
    assert len(alert_rows(env / "db.sqlite")) == 1
    to_k = [h for m, u, h, b in gate.log if isinstance(b, dict)]
    assert len(to_k) == 1 and not any({k.lower() for k in h} & CRED for h in to_k)


def test_f1_a_sweep_of_only_keyless_only_profiles_without_a_flip_is_as_0540(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-k"], no_key=True)
    every_once(monkeypatch)                                  # still closed
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m", "--notify-on", "major"])
    assert r.exit_code == 130, r.output
    assert "no endpoint profiles" in r.output and "exposure" not in r.output
    assert alert_rows(env / "db.sqlite") == []


# ----------------------------------------------------------------: the intermittent path stores the flip
def test_f3_intermittent_repeat_stores_the_exposure_record(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a"], url=HTTPS, certs=[cert()])
    pid = pids["m-a"]
    gate.closed = False
    gate.certs, gate.by_listing, gate.listings = [cert(), cert(subject_o="Other Ltd", sha="d" * 64)], True, 0
    every_once(monkeypatch)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m", "--repeat", "2"])
    assert r.exit_code == 130, r.output
    p = stored(env, pid)
    assert p.get("deployment.drift_intermittent") == {"certificate subject": "1/2"}
    (c,) = changes_of(p, "exposure")                                   # F3: the flip has its record
    assert (c["from"], c["to"], c["severity"]) == ("closed", "open", "major")


def test_f2_a_later_quiet_check_clears_a_check_only_flip_record(env, monkeypatch):
    gate, pids = setup_fleet(env, monkeypatch, ["m-a", "m-k"], no_key=True)
    pid = pids["m-k"]
    gate.closed = False
    every_once(monkeypatch)
    run(env / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert changes_of(stored(env, pid), "exposure")
    day2 = 1_800_000_000.0 + 2 * 86400                        # the check is due again; the host is still open
    ft = FakeTime(day2)
    patch_loop(monkeypatch, ft, on_wait=lambda f, s: f.now > day2 + 60)
    r = run(env / "db.sqlite", [*SWEEP, "--every", "15m"])
    assert r.exit_code == 130, r.output
    p = stored(env, pid)
    assert p.get("deployment.drift") == [] and drift.exposure_state(p) == "open"
