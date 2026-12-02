# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.45.2 (backlog row I, housekeeping: 74, 75, 99, 156): no behaviour change, one source per computation."""
from __future__ import annotations

import io

import pytest

from modellens import hostinfo
from modellens import shell as sh
from modellens.cli import main
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens


# ---------------------------------------------------------------- 74: sig_party had no caller
def test_74_sig_party_removed():
    assert not hasattr(ep, "sig_party")
    assert ep.PARTY_RE.search(ep.fold_apostrophes("I’d recommend X"))      # the rule it wrapped stays


# ---------------------------------------------------------------- 75: one "used by" computation
@pytest.fixture
def shell(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist" / "history"))
    out, err = io.StringIO(), io.StringIO()
    return sh.Shell(ModelLens(tmp_path / "t.db", tmp_path / "out"), group=main, out=out, err=err), out


def _users(text, marker):
    got = {}
    for ln in text.splitlines():
        if ln.startswith("  ") and marker in ln:
            v = ln.split(marker, 1)[1].strip()
            got[ln.split()[0]] = [] if v.startswith("-") else v.split(", ")
    return got


def test_75_help_set_and_show_options_agree(shell):
    s, out = shell
    assert hasattr(sh.Shell, "_key_users")
    s.execute("show options")
    shown = _users(out.getvalue(), "applies to:")
    out.seek(0), out.truncate()
    s.execute("help set")
    helped = _users(out.getvalue(), "used by:")
    assert set(shown) == set(helped) == {*sh.SESSION_KEYS, *sh.SESSION_SETTINGS}
    assert shown == helped
    assert helped["guardrail-level"] == ["probe"] and "probe" in helped["progress"]


# ---------------------------------------------------------------- 99: the unused paraphrase probes are gone
def test_99_identity_probes_are_self_id_only():
    assert [p["id"] for p in ep.load_probes()["identity"]] == ["self_id"]


# ---------------------------------------------------------------- 156: host-lookup planning computed once
def test_156_plan_once(monkeypatch):
    hosts = ["api.example.com", "8.8.8.8"]
    kw = dict(refresh=False, now=hostinfo.now_iso(), base=hostinfo.BOOTSTRAP_URL)
    sp, ti, boot = hostinfo.lookup_plan(hosts, {}, **kw)
    assert sp == hostinfo.spans(hosts, {}, **kw) and ti == hostinfo.tiers(hosts, {}, **kw)
    assert boot == hostinfo.dns_bootstrap(hosts, {}, **kw)
    calls = []
    real = hostinfo._plan_units
    monkeypatch.setattr(hostinfo, "_plan_units", lambda *a, **k: calls.append(1) or real(*a, **k))
    hostinfo.lookup_plan(hosts, {}, **kw)
    assert len(calls) == 1
