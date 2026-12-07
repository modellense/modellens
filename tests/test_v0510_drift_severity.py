# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.51.0 D (plan with its): drift severity (`drift.SEVERITY`,
per-change and top-level `severity`), `--fail-on any|major` (JSON `code` raw, `exit` after it), sweeps (worst over
`exit`), triage kind `drift (minor)` in tier 3. Fake transports only, no network."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, drift, refine, triage
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"
M = "gpt-4o-2024-08-06"
GOLDEN = Path(__file__).parent / "golden" / "drift-json-v0.50.0.json"
MINOR_LINE = "minor changes only (exit 0 under --fail-on major)"


class Switch(FakeAPI):
    """One host, several model ids; after `drifted = True` some of them change one signal each:
    `*-minor` its system_fingerprint, `*-major` its served id."""

    def __init__(self, models=(M,)):
        super().__init__(served=M)
        self.models, self.drifted = list(models), False

    def __call__(self, method, url, headers, body):
        if url.endswith("/models"):
            self.log.append((method, url, body))
            return 200, {}, {"data": [{"id": m} for m in self.models]}
        asked = (body or {}).get("model") or M
        self.served = asked
        status, hdrs, doc = super().__call__(method, url, headers, body)
        if self.drifted and status == 200 and asked.endswith("-minor"):
            doc["system_fingerprint"] = "fp_new456"
        if self.drifted and status == 200 and asked.endswith("-major"):
            doc["model"] = asked + "-2"
        return status, hdrs, doc


def _lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


def _cli(db, args):
    return CliRunner().invoke(cli.main, ["--db", str(db), *args])


def _norm(doc):
    """A drift --json document without its run-specific values (dates, the profile ID)."""
    d = json.loads(json.dumps(doc))
    d["pid"] = "<pid>"
    for c in d.get("changes") or []:
        c["previous_since"], c["measured_at"] = "<ts>", "<ts>"
    return d


def _drop_new(doc):
    d = json.loads(json.dumps(doc))
    for k in ("severity", "exit"):
        d.pop(k, None)
    for c in d.get("changes") or []:
        c.pop("severity", None)
    return d


def _served_id_doc(tmp_path, monkeypatch, *extra):
    api = Switch(models=["gpt-4o-major"])
    lz = _lens(tmp_path)
    p, _ = lz.probe(URL, "gpt-4o-major", transport=api, guardrails=False)
    lz.close()
    api.drifted = True
    monkeypatch.setattr(ep, "requests_transport", api)
    r = _cli(tmp_path / "db.sqlite", ["drift", p.id, "--json", *extra])
    return r, json.loads(r.output)


# ---------------------------------------------------------------- AT1: the table

@pytest.mark.parametrize("signal,want", [
    ("listed", "major"), ("served id", "major"), ("prompt tokens", "major"), ("route", "major"),
    ("tokenizer", "major"),
    ("system fingerprint", "minor"), ("host", "minor"), ("server", "minor"), ("sampling control", "minor"),
    ("service", "minor"),
])
def test_AT1_severity_table(signal, want):
    assert drift.SEVERITY[signal] == want
    assert drift.severity_of(signal) == want


def test_AT1_every_signal_is_in_the_table_and_unknown_is_major():
    assert {s for sigs in drift.SIGNALS.values() for s in sigs} <= set(drift.SEVERITY)
    assert drift.severity_of("something new") == "major"
    assert drift.severity_of("model status") == "major"


def test_AT1_tokenizer_minor_only_within_one_matched_reference():
    a = {"id": "qwen2.5", "families": ["qwen"], "deltas": [1, 2, 3]}
    assert drift.severity_of("tokenizer", a, {**a, "deltas": [1, 2, 4]}) == "minor"
    # M1: two unmatched models (most served models) differ only in their deltas: a swap, major
    none_a = {"id": None, "families": [], "deltas": [1, 2, 3]}
    assert drift.severity_of("tokenizer", none_a, {**none_a, "deltas": [5, 6, 7]}) == "major"
    assert drift.severity_of("tokenizer", none_a, a) == "major"
    assert drift.severity_of("tokenizer", a, {"id": "llama3", "families": ["llama"], "deltas": [1, 2, 3]}) == "major"
    assert drift.severity_of("tokenizer", "x", "y") == "major"


# ---------------------------------------------------------------- AT2: drift against a fake

def test_AT2_served_id_change_is_major_exit_3(tmp_path, monkeypatch):
    r, doc = _served_id_doc(tmp_path, monkeypatch)
    assert r.exit_code == 3
    assert doc["severity"] == "major" and doc["code"] == 3 and doc["exit"] == 3
    sid = [c for c in doc["changes"] if c["signal"] == "served id"]
    assert sid and sid[0]["severity"] == "major"


def test_AT2_served_id_change_still_exits_3_under_fail_on_major(tmp_path, monkeypatch):
    r, doc = _served_id_doc(tmp_path, monkeypatch, "--fail-on", "major")
    assert r.exit_code == 3 and doc["exit"] == 3 and doc["code"] == 3


def _fp_case(tmp_path, monkeypatch, fail_on):
    tmp_path.mkdir(parents=True, exist_ok=True)
    api = Switch(models=["gpt-4o-minor"])
    lz = _lens(tmp_path)
    p, _ = lz.probe(URL, "gpt-4o-minor", transport=api, guardrails=False)
    lz.close()
    api.drifted = True
    monkeypatch.setattr(ep, "requests_transport", api)
    r = _cli(tmp_path / "db.sqlite", ["drift", p.id, *fail_on])
    lz = _lens(tmp_path)
    rec = lz.get(p.id).fields["deployment.drift"].value
    lz.close()
    return r, [{k: v for k, v in c.items() if k not in ("measured_at", "previous_since")} for c in rec]


def test_AT2_system_fingerprint_only_is_minor(tmp_path, monkeypatch):
    r0, rec0 = _fp_case(tmp_path / "a", monkeypatch, [])
    assert r0.exit_code == 3, r0.output
    assert "minor: system fingerprint:" in r0.output and MINOR_LINE not in r0.output
    r1, rec1 = _fp_case(tmp_path / "b", monkeypatch, ["--fail-on", "major"])
    assert r1.exit_code == 0, r1.output
    assert MINOR_LINE in r1.output
    assert rec0 == rec1                       # --fail-on decides only the exit code
    assert [c["signal"] for c in rec0] == ["system fingerprint"] and rec0[0]["severity"] == "minor"


def test_AT2_fail_on_any_is_the_default(tmp_path, monkeypatch):
    r, _ = _fp_case(tmp_path, monkeypatch, ["--fail-on", "any"])
    assert r.exit_code == 3 and MINOR_LINE not in r.output


def test_M2_empty_changes_never_lowered():
    res = drift.Result("p", drift.EXIT_DRIFT, [], [], [], {}, repeat={"runs": 2, "signals": {
        "model status": {"changed": 1, "compared": 2}}, "stored": "intermittent"})
    res.fail_on = "major"
    assert res.exit == drift.EXIT_DRIFT and res.as_dict()["code"] == drift.EXIT_DRIFT
    minor = {"signal": "system fingerprint", "severity": "minor"}
    res2 = drift.Result("p", drift.EXIT_DRIFT, [minor], [], [], {}, repeat={"runs": 2, "signals": {
        "system fingerprint": {"changed": 1, "compared": 2}, "model status": {"changed": 1, "compared": 2}},
        "stored": "intermittent"})
    res2.fail_on = "major"
    assert res2.exit == drift.EXIT_DRIFT and res2.as_dict()["severity"] == "major"
    res3 = drift.Result("p", drift.EXIT_DRIFT, [minor], [], [], {})
    res3.fail_on = "major"
    assert res3.exit == drift.EXIT_OK and res3.as_dict()["severity"] == "minor"
    old = drift.Result("p", drift.EXIT_DRIFT, [{"signal": "system fingerprint"}], [], [], {})   # no severity: major
    old.fail_on = "major"
    assert old.exit == drift.EXIT_DRIFT


@pytest.mark.parametrize("extra", [["--history"], ["--prune", "3", "--yes"]])
def test_m8_fail_on_with_history_or_prune_is_a_usage_error(tmp_path, extra):
    lz = _lens(tmp_path)
    p, _ = lz.probe(URL, M, transport=FakeAPI(), guardrails=False)
    lz.close()
    r = _cli(tmp_path / "db.sqlite", ["drift", p.id, "--fail-on", "major", *extra])
    assert r.exit_code == 2 and "--fail-on" in r.output


# ---------------------------------------------------------------- AT3: sweeps

def _sweep(tmp_path, monkeypatch, models):
    api = Switch(models=models)
    lz = _lens(tmp_path)
    for m in models:
        lz.probe(URL, m, transport=api, guardrails=False)
    lz.close()
    api.drifted = True
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    copy = tmp_path / "copy"
    copy.mkdir()
    for f in tmp_path.glob("db.sqlite*"):
        shutil.copy(f, copy / f.name)                 # the same baseline for the text and the JSON run
    base = ["drift", "--all", "--host-interval", "0", "--parallel", "1"]
    return (_cli(tmp_path / "db.sqlite", [*base, "--fail-on", "major"]),
            _cli(copy / "db.sqlite", [*base, "--fail-on", "major", "--json"]))


def test_AT3_sweep_minor_and_no_drift_rows_exit_0(tmp_path, monkeypatch):
    r, rj = _sweep(tmp_path, monkeypatch, ["gpt-4o-minor", "gpt-4o-same"])
    assert r.exit_code == 0, r.output
    assert MINOR_LINE in r.output
    doc = json.loads(rj.output)
    assert doc["exit"] == 0 and doc["code"] == 3          # code stays the raw worst
    by = {row["result"]["changes"][0]["signal"] if row["result"]["changes"] else "none": row for row in doc["rows"]}
    assert by["system fingerprint"]["code"] == 3 and by["system fingerprint"]["exit"] == 0
    assert by["none"]["exit"] == 0


def test_AT3_sweep_with_a_major_row_exits_3(tmp_path, monkeypatch):
    r, rj = _sweep(tmp_path, monkeypatch, ["gpt-4o-minor", "gpt-4o-same", "gpt-4o-major"])
    assert r.exit_code == 3, r.output
    doc = json.loads(rj.output)
    assert doc["exit"] == 3 and doc["code"] == 3


def test_AT3_sweep_default_unchanged(tmp_path, monkeypatch):
    api = Switch(models=["gpt-4o-minor", "gpt-4o-same"])
    lz = _lens(tmp_path)
    for m in api.models:
        lz.probe(URL, m, transport=api, guardrails=False)
    lz.close()
    api.drifted = True
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    r = _cli(tmp_path / "db.sqlite", ["drift", "--all", "--host-interval", "0", "--parallel", "1"])
    assert r.exit_code == 3 and MINOR_LINE not in r.output


# ---------------------------------------------------------------- AT4: triage

def _prof(model, changes):
    p = refine.build_profile(Target(kind="endpoint", location=URL, model_hint=model, api_style="openai"),
                             [Evidence(field="identity.name", value=model, confidence=0.9,
                                       source="endpoint:response.model"),
                              Evidence(field="deployment.drift", value=changes, confidence=0.9, source="drift:check")])
    return refine.rebuild_at(p, "2026-12-07T00:00:00+00:00")


def _ch(signal, severity=None):
    c = {"signal": signal, "stage": "sampling", "from": "a", "to": "b", "previous_since": "x",
         "measured_at": "2026-12-07T00:00:00+00:00"}
    if severity:
        c["severity"] = severity
    return c


def test_AT4_triage_minor_tier_3_major_tier_2_old_tier_2():
    minor = triage.items_of(_prof("m1", [_ch("system fingerprint", "minor"), _ch("host", "minor")]))
    assert [(x["kind"], x["tier"]) for x in minor] == [("drift (minor)", 3)]
    major = triage.items_of(_prof("m2", [_ch("system fingerprint", "minor"), _ch("served id", "major")]))
    assert [(x["kind"], x["tier"]) for x in major] == [("drift", 2)]
    old = triage.items_of(_prof("m3", [_ch("system fingerprint")]))           # stored before 0.51.0
    assert [(x["kind"], x["tier"]) for x in old] == [("drift", 2)]
    assert triage.TIER["drift (minor)"] == 3 and triage.TIER["drift"] == 2
    text = " ".join(d for _, k, d in triage.RULES if k == "drift (minor)")
    assert "minor" in text
    assert "minor drift" in triage.__doc__


# ---------------------------------------------------------------- AT5: the --json document

def test_AT5_json_document_keys_additive(tmp_path, monkeypatch):
    r, doc = _served_id_doc(tmp_path, monkeypatch)
    assert "severity" in doc and "exit" in doc and all("severity" in c for c in doc["changes"])
    want = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert _drop_new(_norm(doc)) == want
    assert list(_drop_new(doc)) == list(want)              # key order kept too
