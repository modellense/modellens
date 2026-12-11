# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.1 (owner, backlog 12): a keyed drift sweep follows `probe --targets`' rule P4: the one $MODELLENS_API_KEY goes
to more than one scheme+host+port only with --same-key-all-hosts. v0.60.0: instead of a refusal, the key goes only to
bound hosts (`mll keys bind`); the flag binds every host of that run (deprecated)."""
from __future__ import annotations

import json

from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens

from test_v0300_sweeps import HOST_A, HOST_B, _fleet


def _run(tmp_path, monkeypatch, fleet, args, key="sk-test-0431-key"):
    monkeypatch.setattr(ep, "requests_transport", fleet)
    if key is None:
        monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    else:
        monkeypatch.setenv("MODELLENS_API_KEY", key)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args])


def test_keyed_sweep_over_two_hosts_sends_the_key_to_neither(tmp_path, monkeypatch):
    """v0.60.0 (check ladder): no refusal any more: an unbound MODELLENS_API_KEY goes to no host of a sweep (each
    profile runs without it, with a note naming the hosts); the key never reaches two hosts."""
    lz, fleet, pids = _fleet(tmp_path)
    lz.close()
    fleet.log.clear()
    r = _run(tmp_path, monkeypatch, fleet, ["drift", "--all", "--host-interval", "0", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert [t["credentials"]["sent"] for t in doc["targets"]] == [False] * 4 and doc["needs_confirm"] is False
    assert "sk-test-0431-key" not in r.output
    assert fleet.log == []                                             # plan only: nothing sent


def test_flag_binds_the_key_to_every_host_of_that_run(tmp_path, monkeypatch):
    lz, fleet, pids = _fleet(tmp_path)
    lz.close()
    r = _run(tmp_path, monkeypatch, fleet, ["drift", "--all", "--plan-only", "--json", "--same-key-all-hosts"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert len(doc["targets"]) == 4 and all(t["credentials"]["sent"] for t in doc["targets"])
    assert "deprecated" in r.stderr
    r = _run(tmp_path, monkeypatch, fleet, ["drift", "--all", "--host-interval", "0", "--same-key-all-hosts"])
    assert r.exit_code == 0, r.output


def test_no_key_one_host_or_no_key_profiles_are_not_refused(tmp_path, monkeypatch):
    lz, fleet, pids = _fleet(tmp_path)
    lz.close()
    r = _run(tmp_path, monkeypatch, fleet, ["drift", "--all", "--plan-only", "--json"], key=None)
    assert r.exit_code == 0, r.output                                  # no key: nothing to protect
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    for (host, _), pid in pids.items():                                # host B's profiles get no key (v0.43.0)
        if host == HOST_B:
            plugin_api_none(lz, pid)
    lz.close()
    r = _run(tmp_path, monkeypatch, fleet, ["drift", "--all", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output                                  # one credential origin left


def plugin_api_none(lens, pid):
    from modellens import refine
    prof = lens.store.get(pid)                     # as a NAME probe of a remote `auth: none` endpoint stores it
    prof.evidence.extend(ep.auth_header_evidence("openai", ep.NO_AUTH))
    lens.store.save(refine.rebuild(prof))
    assert ep.stored_auth_header(lens.store.get(pid)) == ep.NO_AUTH


def test_one_provider_sweep_on_one_host_is_not_refused(tmp_path, monkeypatch):
    lz, fleet, pids = _fleet(tmp_path)
    one = [p for (h, _), p in pids.items() if h == HOST_A]
    from modellens import cli as c
    assert len(c.sweep_key_hosts(lz, one)) == 1
    assert len(c.sweep_key_hosts(lz, list(pids.values()))) == 2
    lz.close()


def test_flag_outside_a_sweep_is_a_usage_error(tmp_path, monkeypatch):
    lz, fleet, pids = _fleet(tmp_path)
    lz.close()
    r = _run(tmp_path, monkeypatch, fleet, ["drift", sorted(pids.values())[0], "--same-key-all-hosts", "--plan-only"])
    assert r.exit_code == 2 and "is for sweeps" in r.output
