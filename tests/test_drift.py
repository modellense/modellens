# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.17.0: drift detection."""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from click.testing import CliRunner

from modellens import cli, drift, plugin_api, plugins, refine, service_probes as sp
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"
M = "gpt-4o-2024-08-06"


def lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


def probed(tmp_path, api=None, **kw):
    lz = lens(tmp_path)
    p, _ = lz.probe(URL, M, transport=api or FakeAPI(), guardrails=False, **kw)
    return lz, p


class Variant(FakeAPI):
    """FakeAPI with one knob turned: served id, tokenizer, temperature rejection, header, listing."""

    def __init__(self, served=M, rejects_temperature=False, headers=None, listing=None,
                 not_found=None, **kw):
        super().__init__(served=served, headers=headers, **kw)
        self.rejects, self.listing, self.not_found = rejects_temperature, listing, not_found

    def __call__(self, method, url, headers, body):
        if url.endswith("/models"):
            self.log.append((method, url, body))
            ids = self.listing if self.listing is not None else [self.served, "other-model"]
            return 200, {}, {"data": [{"id": i} for i in ids]}
        if self.not_found is not None and body:
            self.log.append((method, url, body))
            return 404, {}, self.not_found
        if self.rejects and body and "temperature" in body:
            self.log.append((method, url, body))
            return 400, {}, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this "
                                                  "model.", "type": "invalid_request_error"}}
        return super().__call__(method, url, headers, body)


def run_drift(lz, pid, api, **kw):
    return lz.drift(pid, transport=api, **kw)


# ---------------------------------------------------------------- 1: nothing changed

def test_1_same_fake_twice_is_no_drift(tmp_path):
    lz, p = probed(tmp_path)
    r = run_drift(lz, p.id, FakeAPI())
    assert r.code == 0 and r.changes == []
    assert {"served id", "sampling control"} <= set(r.unchanged)
    q = lz.get(p.id)
    assert q.fields["deployment.drift"].value == []                   # M4: an empty list is a result
    assert q.get("deployment.drift_checked_at")


# ---------------------------------------------------------------- 2, M8: changes, with their expected sets from the detector

def test_M7_unrelated_listing_changes_are_information_only(tmp_path):
    lz, p = probed(tmp_path)
    r = run_drift(lz, p.id, Variant(listing=[M, "other-model", "brand-new-model"]))
    assert r.code == 0 and r.listing_info == {"added": 1, "removed": 0}


# ---------------------------------------------------------------- 2, M8: changes, with their expected sets from the detector

@pytest.mark.parametrize("api,signal", [
    (Variant(served="gpt-4o-2024-11-20"), "served id"),
    (Variant(rejects_temperature=True), "sampling control"),
    (Variant(listing=["other-model", "x"]), "listed"),
])
def test_2_a_change_is_reported_with_from_to_and_date(tmp_path, api, signal):
    lz, p = probed(tmp_path)
    r = run_drift(lz, p.id, api)
    assert r.code == 3
    hit = [c for c in r.changes if c["signal"] == signal]
    assert hit, r.changes
    c = hit[0]
    assert c["from"] != c["to"] and c["previous_since"] and c["measured_at"]
    assert lz.get(p.id).fields["deployment.drift"].value == r.changes


# ---------------------------------------------------------------- 3: one-sided signals

# ---------------------------------------------------------------- 4, R1: service-probe rule

@pytest.mark.parametrize("prev,pi,now,ni,want", [
    ("A", 2, "A", 0, "unchanged"), ("A", 2, None, 0, "not comparable"), ("A", 2, None, 2, "drift"),
    ("A", 2, None, 3, "drift"), (None, 0, "A", 3, "not comparable"), (None, 3, "A", 0, "drift"),
    (None, 2, "A", 2, "drift"), ("A", 2, "B", 2, "drift"), ("A", 2, "B", 4, "not comparable"),
    ("A", None, None, 2, "not comparable"), ("A", None, "A", 2, "unchanged")])
def test_R1_service_change_table(prev, pi, now, ni, want):
    assert drift.service_change(prev, pi, now, ni) == want


def test_R2_sigprobe_intensity_stored_only_with_a_summary(tmp_path):
    lz, p = probed(tmp_path)
    assert "deployment.sigprobe_intensity" not in p.fields                 # intensity 0, no match: nothing
    from test_service_probes import ProbeAPI
    (tmp_path / "b").mkdir()
    lz2, p2 = probed(tmp_path / "b", ProbeAPI(), intensity=2)
    assert p2.get("deployment.sigprobe_intensity") == 2


# ---------------------------------------------------------------- 5, M1: stage replacement

def test_5_drift_keeps_other_evidence_and_replaces_stages(tmp_path):
    lz, p = probed(tmp_path)
    before = {(e.field, e.source) for e in p.evidence}
    n_hist = len(lz.store.history(p.id))
    run_drift(lz, p.id, Variant(headers={"server": "new-front"}))
    q = lz.get(p.id)
    after = {(e.field, e.source) for e in q.evidence}
    for keep in [x for x in before if x[1].startswith(("probe:", "derived:self_report"))]:
        assert keep in after                                             # identity/cutoff evidence survives
    assert ("deployment.server", "endpoint:header:server") in after
    assert not any(s.startswith("endpoint:header:openai") for _, s in after)   # the header the new run did not send
    assert len(lz.store.history(p.id)) == n_hist + 1


# ---------------------------------------------------------------- 6: requests and hooks

def test_6_hooks_plan_and_veto(tmp_path, monkeypatch):
    class Rec:
        name, version, api = "rec", "1", 2
        plans = []

        def before_requests(self, plan):
            self.plans.append(plan)
            raise plugin_api.Veto("no")
    rec = Rec()
    lz, p = probed(tmp_path)
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    api = FakeAPI()
    with pytest.raises(Exception, match="refused by plugin rec"):
        run_drift(lz, p.id, api)
    assert api.log == [] and rec.plans[0].command == "drift"
    assert [s.name for s in rec.plans[0].stages] == ["models", "sampling check", "retry after"]   # v0.43.0: 0-4 retries


# ---------------------------------------------------------------- 7, M5, R3: retired / not served

@pytest.mark.parametrize("style,status,body,model,want", [
    ("openai", 404, {"error": {"message": "The model `gpt-x` does not exist", "code": "model_not_found"}}, "gpt-x", True),
    ("openai", 404, {"error": {"message": "The model gpt-x does not exist or you do not have access to it."}}, "gpt-x",
     True),
    ("anthropic", 404, {"type": "error", "error": {"type": "not_found_error", "message": "model: claude-sonnet-4-5"}},
     "claude-sonnet-4-5", True),
    ("anthropic", 404, {"type": "error", "error": {"type": "not_found_error", "message": "Not found"}},
     "claude-sonnet-4-5", False),                                                       # unknown path
    ("anthropic", 404, {"type": "error", "error": {"type": "not_found_error", "message": "Not found"}}, "fo", False),
    ("openai", 404, {"error": {"message": "model m not found"}}, "m", False),         # id too short
    ("openai", 404, {"error": {"message": "model other-model not found"}}, "gpt-x", False),
    ("openai", 404, {"error": {"message": "model: gpt-xyz", "type": "invalid_request_error", "code": None}}, "gpt-xyz",
     False),                                                                           # test server: no phrase
    ("openai", 403, {"error": {"message": "model gpt-x not found", "code": "model_not_found"}}, "gpt-x", False),
    ("openai", 200, {}, "gpt-x", False),
    ("openai", 410, {"error": {"message": "gpt-x is not available"}}, "gpt-x", True),
])
def test_7_model_not_found_rule(style, status, body, model, want):
    assert ep.model_not_found(style, status, body, model) is want


def test_7_drift_records_not_served_and_keeps_the_profile(tmp_path):
    lz, p = probed(tmp_path)
    api = Variant(not_found={"error": {"message": f"The model `{M}` does not exist", "code": "model_not_found"}})
    r = run_drift(lz, p.id, api)
    assert r.code == 4
    q = lz.get(p.id)
    st = q.get("deployment.model_status")
    assert st["status"] == "not served" and st["http"] == 404 and st["at"]
    assert q.get("training.knowledge_cutoff") == p.get("training.knowledge_cutoff")     # M6
    assert q.get("identity.name") == p.get("identity.name")
    assert len(api.log) == 2                                                             # listing + check, then stop
    r2 = run_drift(lz, p.id, FakeAPI())
    assert lz.get(p.id).get("deployment.model_status")["status"] == "served"


def test_7_other_404_stays_an_error(tmp_path):
    lz, p = probed(tmp_path)
    with pytest.raises(RuntimeError):
        run_drift(lz, p.id, Variant(not_found={"error": {"message": "Not Found"}}))


# ---------------------------------------------------------------- 8: probe warns; goldens

def test_8_probe_404_with_profile_exit_4_without_profile_one_line(tmp_path, monkeypatch):
    lz, p = probed(tmp_path)
    lz.close()
    nf = Variant(not_found={"error": {"message": f"The model `{M}` does not exist", "code": "model_not_found"}})
    monkeypatch.setattr(ep, "requests_transport", nf)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", URL, "--model", M,
                                      "--no-guardrails"])
    assert r.exit_code == 4 and "not served" in r.output
    r2 = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "other.sqlite"), "probe", URL, "--model", M,
                                       "--no-guardrails"])
    assert r2.exit_code == 1 and "Traceback" not in r2.output and "404" in r2.output


def test_m10_probe_http_error_is_one_line(tmp_path, monkeypatch):
    monkeypatch.setattr(ep, "requests_transport", lambda m, u, h, b: (500, {}, {"error": {"message": "boom"}}))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.db"), "probe", URL, "--model", M])
    assert r.exit_code == 1 and "HTTP 500" in r.output and (r.exception is None or isinstance(r.exception, SystemExit))


# ---------------------------------------------------------------- 9, R5: history and dates

def _set_history_ts(lz, pid, stamps):
    rows = lz.store._conn.execute("SELECT rowid FROM history WHERE profile_id=? ORDER BY ts", (pid,)).fetchall()
    for (rowid,), ts in zip(rows, stamps):
        lz.store._conn.execute("UPDATE history SET ts=? WHERE rowid=?", (ts, rowid))
    lz.store._conn.commit()


def test_9_history_lists_changes_with_dates_and_sends_nothing(tmp_path):
    lz, p = probed(tmp_path)
    run_drift(lz, p.id, Variant(served="gpt-4o-2024-11-20"))
    run_drift(lz, p.id, Variant(served="gpt-4o-2024-11-20"))
    _set_history_ts(lz, p.id, ["2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00", "2026-11-03T00:00:00+00:00"])
    h = drift.history(lz, p.id)
    served = [c for c in h if c["signal"] == "served id"]
    assert len(served) == 1 and served[0]["at"].startswith("2026-11-02")
    assert lz.profile_history(p.id, limit=1) and len(lz.profile_history(p.id, limit=1)) == 1


def test_R5_value_that_came_back_is_dated_from_its_newest_run(tmp_path):
    lz, p = probed(tmp_path)                                                         # A
    run_drift(lz, p.id, Variant(served="gpt-4o-2024-11-20"))                         # B
    run_drift(lz, p.id, FakeAPI())                                                   # A again
    _set_history_ts(lz, p.id, ["2026-11-01T00:00:00+00:00", "2026-11-02T00:00:00+00:00", "2026-11-03T00:00:00+00:00"])
    r = run_drift(lz, p.id, Variant(served="gpt-4o-2024-12-01"))
    c = next(c for c in r.changes if c["signal"] == "served id")
    assert c["previous_since"].startswith("2026-11-03")


# ---------------------------------------------------------------- 10, M11: reference age

# ---------------------------------------------------------------- 12: adversarial

def test_12_file_profile_refused_before_any_request(tmp_path):
    from modellens.testing import make_hf_folder
    lz = lens(tmp_path)
    (p,) = lz.scan(str(make_hf_folder(tmp_path / "m")))
    api = FakeAPI()
    with pytest.raises(ValueError, match="endpoint"):
        run_drift(lz, p.id, api)
    assert api.log == []


def test_12_values_escaped_and_key_never_in_record(tmp_path, monkeypatch):
    key = "sk-drifttest-0123456789abcdef"
    monkeypatch.setenv("MODELLENS_API_KEY", key)
    lz, p = probed(tmp_path)
    r = run_drift(lz, p.id, Variant(served=f"evil\x1b[31m{key}"))
    rec = json.dumps(lz.get(p.id).get("deployment.drift"))
    assert key not in rec
    out = drift.format_report(r)
    assert "\x1b" not in out and key not in out


def test_12_two_runs_in_a_row_compare_with_each_other(tmp_path):
    lz, p = probed(tmp_path)
    assert run_drift(lz, p.id, Variant(served="b-model")).code == 3
    assert run_drift(lz, p.id, Variant(served="b-model")).code == 0


def test_12_alternating_served_id_reports_each_flip(tmp_path):
    lz, p = probed(tmp_path)
    codes = [run_drift(lz, p.id, Variant(served=s)).code for s in ("x-1", M, "x-1")]
    assert codes == [3, 3, 3]


# ---------------------------------------------------------------- CLI, exit statuses, m2

def test_cli_exit_statuses_and_report(tmp_path, monkeypatch):
    lz, p = probed(tmp_path)
    lz.close()
    db = str(tmp_path / "db.sqlite")
    monkeypatch.setattr(ep, "requests_transport", FakeAPI())
    r0 = CliRunner().invoke(cli.main, ["--db", db, "drift", p.id])
    assert r0.exit_code == 0 and "no drift" in r0.output
    monkeypatch.setattr(ep, "requests_transport", Variant(served="other-id"))
    r3 = CliRunner().invoke(cli.main, ["--db", db, "drift", p.id])
    assert r3.exit_code == 3 and "served id" in r3.output
    rj = CliRunner().invoke(cli.main, ["--db", db, "drift", p.id, "--json"])
    assert json.loads(rj.output)["code"] in (0, 3)
    rh = CliRunner().invoke(cli.main, ["--db", db, "drift", p.id, "--history"])
    assert rh.exit_code == 0 and "served id" in rh.output


def test_13_contract_and_shell_rows():
    import inspect
    from modellens import shell
    assert "drift" in shell.CORE_TABLE
    assert list(inspect.signature(ModelLens.profile_history).parameters) == ["self", "pid", "limit"]
    assert ("drift",) in cli.REQUEST_COMMANDS
    for f in ("deployment.drift", "deployment.drift_checked_at", "deployment.sigprobe_intensity",
              "deployment.model_status"):
        assert f.startswith(refine.LATEST_WINS)
    assert "deployment.drift".startswith(refine.KEEP_EMPTY)
    assert "drift" in refine.CORE_SOURCE_PREFIXES


# ---------------------------------------------------------------- work-review fixes F1-F11

def _shapes_then_plain(tmp_path):
    """Probe while the service matched (OpenAI rate-limit headers), then the endpoint stops sending them."""
    lz, p = probed(tmp_path, FakeAPI(headers={"x-ratelimit-limit-requests": "500"}))
    assert p.get("deployment.service")
    return lz, p


def test_F1_lost_match_at_intensity_0_is_reported_once(tmp_path):
    lz, p = _shapes_then_plain(tmp_path)
    codes = [run_drift(lz, p.id, FakeAPI()).code for _ in range(3)]
    assert codes[1:] == [0, 0], codes


def test_F1_reprobe_without_match_then_drift_does_not_loop(tmp_path):
    lz, p = _shapes_then_plain(tmp_path)
    lz.probe(URL, M, transport=FakeAPI(), guardrails=False)
    assert run_drift(lz, p.id, FakeAPI()).code == 0


def test_F2_bookkeeping_evidence_does_not_grow(tmp_path):
    lz, p = probed(tmp_path)
    counts = []
    for _ in range(5):
        run_drift(lz, p.id, FakeAPI())
        counts.append(len(lz.get(p.id).evidence))
    assert len(set(counts)) == 1, counts


def test_F3_rest_probe_of_a_retired_id_with_a_profile(tmp_path, monkeypatch):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    lz, p = probed(tmp_path)
    nf = Variant(not_found={"error": {"message": f"The model `{M}` does not exist", "code": "model_not_found"}})
    monkeypatch.setattr(ep, "requests_transport", nf)
    r = TestClient(create_app(lz)).post("/probe", json={"base_url": URL, "model": M, "guardrails": False})
    assert r.status_code == 410 and "not served" in r.json()["error"]


def test_F4_drift_prints_a_plan_line(tmp_path, monkeypatch):
    lz, p = probed(tmp_path)
    lz.close()
    monkeypatch.setattr(ep, "requests_transport", FakeAPI())
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: True, raising=False)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "drift", p.id])
    assert r.stderr.splitlines()[0].startswith("drift: at least")


def test_F5_requests_count_every_http_request(tmp_path):
    lz, p = probed(tmp_path)
    api = FakeAPI()
    r = run_drift(lz, p.id, api)
    assert r.requests == len(api.log)


def test_F6_values_are_not_cut_silently():
    long = {"deployment.service": "x" * 500}
    assert len(drift._shown(long, None)) > 500


def test_F7_string_error_shape():
    assert ep.model_not_found("openai", 404, {"error": "model 'llama3:8b' not found"}, "llama3:8b") is True


def test_F10_served_again_after_a_probe(tmp_path):
    lz, p = probed(tmp_path)
    nf = Variant(not_found={"error": {"message": f"The model `{M}` does not exist", "code": "model_not_found"}})
    r = run_drift(lz, p.id, nf)
    assert lz.get(p.id).get("deployment.drift_checked_at")                        # written on the not-served path
    lz.probe(URL, M, transport=FakeAPI(), guardrails=False)
    assert lz.get(p.id).get("deployment.model_status")["status"] == "served"


def test_F11_nothing_compared_stores_no_empty_drift(tmp_path):
    lz, p = probed(tmp_path)
    q = lz.get(p.id)
    q.evidence = [e for e in q.evidence if drift.stage_of(e.source) is None]       # a profile with no stage evidence
    lz.store.save(q)
    lz.store._conn.execute("DELETE FROM history WHERE profile_id=?", (p.id,))
    lz.store._conn.commit()

    class Down(FakeAPI):
        def __call__(self, method, url, headers, body):
            if url.endswith("/models"):
                self.log.append((method, url, body))
                return 500, {}, {}
            return super().__call__(method, url, headers, body)
    r = run_drift(lz, p.id, Down())
    assert r.code in (0, 1)
    if r.code == 1:
        assert "deployment.drift" not in lz.get(p.id).fields


@pytest.mark.parametrize("api,signal", [
    (Variant(headers={"server": "nginx/2"}), "server"),
    (Variant(headers={"x-ratelimit-limit-requests": "500"}), "service"),
])
def test_F9_more_signals(tmp_path, api, signal):
    lz, p = probed(tmp_path, Variant(headers={"server": "nginx/1"}))
    r = run_drift(lz, p.id, api)
    assert signal in [c["signal"] for c in r.changes]


def test_F9_key_in_url_query_never_in_record(tmp_path):
    key = "sk-querykey-0123456789abcdef"
    lz = lens(tmp_path)
    with pytest.raises(ep.CredentialURLError) as ei:       # v0.43.3: such a URL is never probed
        lz.probe(f"http://127.0.0.1:1/v1?api-key={key}", M, transport=FakeAPI(), guardrails=False)
    assert key not in str(ei.value)
    p, _ = lz.probe("http://127.0.0.1:1/v1", M, transport=FakeAPI(), guardrails=False)
    r = lz.drift(p.id, transport=Variant(served="changed"), api_key=key)
    assert key not in json.dumps(r.as_dict())
    # a stored location that still carries one (a pre-0.43.3 row the start-up cleaning could not reach) is refused
    d = json.loads(lz.store._conn.execute("SELECT data FROM profiles WHERE id=?", (p.id,)).fetchone()[0])
    d["target"]["location"] = f"http://127.0.0.1:1/v1?api-key={key}"
    lz.store._conn.execute("UPDATE profiles SET location=?, data=? WHERE id=?",
                           (d["target"]["location"], json.dumps(d), p.id))
    lz.store._conn.commit()
    sent = Variant(served="changed")
    with pytest.raises(ep.StoredLocationError) as ei:
        lz.drift(p.id, transport=sent, api_key=key)
    assert key not in str(ei.value) and sent.log == []


def test_F9_unparseable_history_row_is_skipped(tmp_path):
    lz, p = probed(tmp_path)
    lz.store._conn.execute("INSERT INTO history VALUES (?,?,?)", (p.id, "2099-01-01", "{not json"))
    lz.store._conn.commit()
    assert run_drift(lz, p.id, FakeAPI()).code == 0



def test_F15_lower_intensity_run_keeps_the_stored_result(tmp_path):
    from test_service_probes import ProbeAPI
    lz, p = probed(tmp_path, ProbeAPI(), intensity=2)          # match appears only at intensity >= 2
    assert p.get("deployment.service")
    assert run_drift(lz, p.id, ProbeAPI(), intensity=0).code == 0
    assert lz.get(p.id).get("deployment.service") == p.get("deployment.service")     # not wiped
    assert run_drift(lz, p.id, ProbeAPI()).code == 0                 # default (stored 2)


def test_F16_unknown_intensity_with_a_stored_match_is_not_comparable(tmp_path):
    from test_service_probes import ProbeAPI
    lz, p = probed(tmp_path, ProbeAPI(), intensity=2)
    q = lz.get(p.id)                                           # a 0.16.0-style profile: match, no stored intensity
    q.evidence = [e for e in q.evidence if e.field != "deployment.sigprobe_intensity"]
    lz.store.save(refine.rebuild(q))
    r = run_drift(lz, p.id, FakeAPI(), intensity=0)
    assert r.code == 0 and "service" in r.not_compared


def test_F17_unknown_baseline_is_replaced_after_one_not_comparable_run(tmp_path):
    from test_service_probes import ProbeAPI
    lz, p = probed(tmp_path, ProbeAPI(), intensity=2)
    q = lz.get(p.id)
    q.evidence = [e for e in q.evidence if e.field != "deployment.sigprobe_intensity"]   # 0.16.0-style
    lz.store.save(refine.rebuild(q))
    # v0.26.0 (field trial F1 / R12): the probes must answer without a match. A plain FakeAPI raises on the GET probes,
    # which is now "no answer", a failed stage that keeps its evidence
    class Plain404(FakeAPI):
        def __call__(self, method, url, headers, body):
            if method == "GET" and not url.endswith("/models"):
                self.log.append((method, url, body))
                return 404, {}, {"_text": "Not Found"}
            return super().__call__(method, url, headers, body)
    r1 = run_drift(lz, p.id, Plain404(), intensity=2)     # the match is gone: not comparable once
    assert r1.code == 0 and "service" in r1.not_compared
    q = lz.get(p.id)
    assert q.get("deployment.service") is None and q.get("deployment.sigprobe_intensity") == 2   # new baseline
    assert run_drift(lz, p.id, Plain404(), intensity=2).code == 0
