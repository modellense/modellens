# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Owner (2026-11-29): `mll refine` only corrects what is stored (local, no request): --set replaces the user's earlier
correction of a field, --unset drops it; the measured evidence stays; REST /refine takes corrections and unset only."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.refine import USER
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:9/v1"


@pytest.fixture
def lz(tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lens
    lens.close()


def _ep(lz):
    p, _ = lz.probe(URL, "gpt-4o-2024-08-06", transport=FakeAPI(served="gpt-4o-2024-08-06"), guardrails=False)
    return p


def user_ev(p, field):
    return [e.value for e in p.evidence if e.source == USER and e.field == field]


def test_set_replaces_unset_removes_and_measured_evidence_stays(lz):
    p = _ep(lz)
    measured = [e for e in p.evidence if e.field == "identity.name"]
    p, rep = lz.correct(p.id, {"identity.family": "qwen", "identity.version": "3.1"})
    assert rep == {"corrected": ["identity.family", "identity.version"], "removed": []}
    p, _ = lz.correct(p.id, {"identity.family": "mistral"})
    assert user_ev(p, "identity.family") == ["mistral"] and p.get("identity.family") == "mistral"
    p, rep = lz.correct(p.id, unset=["identity.family"])
    assert rep["removed"] == ["identity.family"] and user_ev(p, "identity.family") == []
    assert user_ev(p, "identity.version") == ["3.1"]
    assert [e for e in lz.get(p.id).evidence if e.field == "identity.name"] == measured


@pytest.mark.parametrize("kw,msg", [
    ({"corrections": {"security.findings": []}}, "security and exposure"),
    ({"corrections": {"exposure.findings": []}}, "security and exposure"),
    ({"corrections": {"deployment.rogue_indicators": []}}, "indicators and vendor traits"),
    ({"unset": ["identity.family"]}, "no correction stored"),
    ({"corrections": {"identity.family": "x"}, "unset": ["identity.family"]}, "both set and unset"),
    ({"corrections": {" ": "x"}}, "not a field name")])
def test_refusals_write_nothing(lz, kw, msg):
    p = _ep(lz)
    before = lz.get(p.id).evidence
    with pytest.raises(ValueError, match=msg):
        lz.correct(p.id, **kw)
    assert lz.get(p.id).evidence == before


def test_cli_sends_nothing_and_old_options_are_gone(tmp_path, monkeypatch):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = _ep(lens)
    lens.close()
    api = FakeAPI(served="gpt-4o-2024-08-06")
    monkeypatch.setattr(ep, "requests_transport", api)
    run = lambda *a: CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "refine", p.id, *a])  # noqa: E731
    r = run("--set", "identity.version=9", "--set", "training.datasets=[\"a\", \"b\"]")
    assert r.exit_code == 0 and "corrected identity.version, training.datasets" in r.stdout, r.output
    r = run("--unset", "identity.version")
    assert r.exit_code == 0 and "removed your correction of identity.version" in r.stdout
    for old in (["--guardrails"], ["--guardrail-level", "1"], ["--threshold", "0.5"], ["--auth-header", "bearer"],
                ["--route-pref", "none"], ["--plan-only"]):
        assert run(*old).exit_code == 2, old
    assert run("--set", "novalue").exit_code == 2
    assert api.log == []
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    assert user_ev(lens.get(p.id), "training.datasets") == [["a", "b"]]          # JSON values stay JSON
    lens.close()


def test_rest_corrections_unset_and_removed_fields(lz):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    p = _ep(lz)
    c = TestClient(create_app(lz))
    r = c.post(f"/models/{p.id}/refine", json={"corrections": {"identity.version": "9"}})
    assert r.status_code == 200 and r.json()["correction"] == {"corrected": ["identity.version"], "removed": []}
    r = c.post(f"/models/{p.id}/refine", json={"unset": ["identity.version"]})
    assert r.status_code == 200 and r.json()["correction"]["removed"] == ["identity.version"]
    assert c.post(f"/models/{p.id}/refine", json={"unset": ["identity.version"]}).status_code == 400
    for old in ({"plan_only": True}, {"threshold": 0.5}, {"guardrail_rerun": True}, {"api_key": "x"}):
        assert c.post(f"/models/{p.id}/refine", json=old).status_code == 422, old
