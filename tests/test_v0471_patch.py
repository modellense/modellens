# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.47.1 (patch, backlog 187, 190-193): the keyless auth text shared with mll-gui, no host details in `show`'s outputs,
role mailboxes without a name beside the role word, city/region text that is a place name, a cut probe stage is `cut`.

Offline as test_v0420_hostinfo / test_v0470_endpoints (resolver override, the RDAP stub through an in-process transport).
"""
from __future__ import annotations

import json

import pytest

from modellens import cli, hooks, hostinfo, plugin_api
from modellens.detectors import endpoint as ep
from modellens.hostinfo import rdap
from modellens.hostinfo import store as hstore
from test_v0420_hostinfo import Net, env, invoke  # noqa: F401


# ---------------------------------------------------------------- 187: one string for the core and mll-gui
def test_187_keyless_line_uses_the_shared_text(capsys):
    assert plugin_api.KEYLESS_AUTH_NOT_LEARNED == ep.KEYLESS_AUTH_NOT_LEARNED == "auth: not learned (no answer)"
    cli._print_keyless({"keyless": {"sent": 1, "status": None, "auth": None}})
    assert plugin_api.KEYLESS_AUTH_NOT_LEARNED in capsys.readouterr().out
    cli._print_keyless({"keyless": {"sent": 1, "status": 401, "auth": "required (bearer)"}})
    out = capsys.readouterr().out
    assert "auth: required (bearer)" in out and plugin_api.KEYLESS_AUTH_NOT_LEARNED not in out


# ---------------------------------------------------------------- 191: a role word beside a name is not a role mailbox
@pytest.mark.parametrize("email,kept", [
    ("abuse@n.example", True), ("NOC-Team@n.example", True), ("ripe.abuse@n.example", True), ("noc-12@n.example", True),
    ("abuse-reports@n.example", True), ("security.team@n.example", True),
    ("ip-admin@n.example", True), ("dns-operations@n.example", True),
    ("admin.jane@n.example", False), ("jane-support@n.example", False), ("info.j.smith@n.example", False),
    ("help_desk_bob@n.example", False), ("team@n.example", False), ("12@n.example", False),
])
def test_191_role_mailbox(email, kept):
    assert rdap.role_mailbox(email) is kept


# ---------------------------------------------------------------- 192: city/region text must be a place name
@pytest.mark.parametrize("text,kept", [
    ("Exampleton", True), ("St. Louis", True), ("Box Hill", True), ("Road Town", True), ("Lane Cove", True),
    ("FL", True), ("São Paulo", True), ("Frankfurt am Main", True),
    ("1 Main Street", False), ("Suite 400", False), ("Floor Tower B", False), ("Exampleton 12345", False),
    ("Hauptstrasse", True), ("Calle Larga", True), ("Lange Strasse", False), ("Town\nRegion", False), ("a b c d e f g", False), ("--", False),
])
def test_192_place_name(text, kept):
    assert rdap.place_name(text) is kept


def test_192_read_city_drops_street_text_whole():
    holder = {"roles": ["registrant"], "vcardArray": ["vcard", [
        ["kind", {}, "text", "org"], ["adr", {}, "text", ["", "", "", "100 Example Avenue", "Example State", "", ""]]]]}
    assert rdap.read_city(holder) == (None, "Example State")


def test_191_192_rows_stored_by_0470_are_read_by_todays_rules(env):  # noqa: F811
    hstore.write({
        "ip_rdap": [{"address": "192.0.2.99", "result": "ok", "city": "12 Example Street", "city_region": "Region",
                     "reader": 2, "contacts": [{"role": "abuse", "email": "admin.jane@n.example"},
                                               {"role": "abuse", "email": "abuse@n.example"}]}],
        "domain_rdap": [{"domain": "n.example", "result": "ok", "reader": 2,
                         "contacts": [{"role": "technical", "email": "jane-support@n.example"}]}]})
    known = hstore.read()
    ip, dom = known["ip_rdap"]["192.0.2.99"], known["domain_rdap"]["n.example"]
    assert ip["contacts"] == [{"role": "abuse", "email": "abuse@n.example"}]
    assert (ip["city"], ip["city_region"]) == (None, "Region") and dom["contacts"] is None


# ---------------------------------------------------------------- 193: a request-limit cut is `cut`, not `failed`
def _probe_lookup(monkeypatch, shrink):
    real = hostinfo.spans

    def spans(*a, **kw):
        sp = real(*a, **kw)
        return {k: ((0, 0) if k == shrink else v) for k, v in sp.items()}
    monkeypatch.setattr(hostinfo, "spans", spans)
    with hooks.command("probe", None):
        return hostinfo.probe_lookup(["api.example.com"], transport=Net())


def test_193_cut_stage_is_cut(env, monkeypatch):  # noqa: F811
    hd = _probe_lookup(monkeypatch, "rdap ip")
    assert hd["status"] == "cut" and "not asked (request limit)" in hd["note"]


def test_193_real_failure_is_still_failed(env, monkeypatch):  # noqa: F811
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, "{}")
    with hooks.command("probe", None):
        hd = hostinfo.probe_lookup(["api.example.com"], transport=Net())
    assert hd["status"] == "failed"
    monkeypatch.setenv(hostinfo.OVERRIDE_ENV, json.dumps({"api.example.com": ["192.0.2.10"]}))
    with hooks.command("probe", None):
        assert hostinfo.probe_lookup(["api.example.com"], transport=Net())["status"] == "ok"


# ---------------------------------------------------------------- 190 (core side): `show` text/json carry no host facts
def test_190_show_json_and_text_carry_no_contacts(env):  # noqa: F811
    from modellens.plugin_api import ModelLens, ModelProfile, Target
    from test_v0470_endpoints import KEPT, TS
    from test_v0420_hostinfo import run_lookup
    run_lookup(["api.example.com"], Net("rdap-contacts"))
    assert any(k in json.dumps(hstore.read()) for k in KEPT)
    lens = ModelLens(env["tmp"] / "db.sqlite", env["tmp"] / "out")
    try:
        p = ModelProfile(id="abcdef012345", target=Target(kind="endpoint", location="https://api.example.com/v1",
                                                          model_hint="m"))
        lens.store.save(p)
    finally:
        lens.close()
    for args in (("show", p.id), ("show", p.id, "--format", "json"), ("show", p.id, "--evidence")):
        r = invoke(env["tmp"], *args)
        assert r.exit_code == 0, r.output
        # Recorded exception v0.56.0 (row 229, "storing AS numbers is fine"): the text views'
        # `host:` summary line carries the AS numbers; `--format json` carries none (not added). Contacts and city stay out.
        asns = () if args[-1] != "json" else tuple(map(str, TS.RDAP_ASNS))
        assert not any(k in r.stdout for k in (*KEPT, TS.RDAP_CITY[0], *asns)), args
        if args[-1] != "json":
            assert "AS" + str(TS.RDAP_ASNS[0]) in r.stdout, args
