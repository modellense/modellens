# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.56.0: the host facts in `mll show`'s first look; the probe's own host line unchanged;
nothing new in JSON."""
from __future__ import annotations

import json

from click.testing import CliRunner

from modellens import cli, hostinfo
from modellens.service import ModelLens
from test_v0420_hostinfo import KEY, Net, _chat, env  # noqa: F401 — env is a fixture

URL = "https://api.example.com/v1"


def _probe(env, monkeypatch, mode="rdap-contacts"):
    lens = ModelLens(env["tmp"] / "db.sqlite", env["tmp"] / "out")
    try:
        p, d = lens.probe(URL, "qwen2.5-0.5b-instruct", transport=Net(mode, chat=_chat()), api_key=KEY, intensity=2)
    finally:
        lens.close()
    assert d["host_details"]["status"] == "ok"
    return p


def _show(env, *args):
    r = CliRunner().invoke(cli.main, ["--db", str(env["tmp"] / "db.sqlite"), "show", *args])
    assert r.exit_code == 0, r.output
    return r.stdout


def test_h1_show_puts_country_network_and_holder_in_the_first_look(env, monkeypatch):
    p = _probe(env, monkeypatch)
    out = _show(env, p.id).splitlines()
    i = next(n for n, ln in enumerate(out) if ln.startswith("  host: "))
    first_section = next(n for n, ln in enumerate(out) if ln.strip() in ("identity", "deployment"))
    assert i < first_section                                             # with the summary lines, above the table
    line = out[i]
    assert "(NL, US, registry country)" in line and "AS64500, AS64501" in line
    assert line.index("registry country") < line.index("AS64500") < line.index("addresses the resolver gave on")
    assert sum(1 for ln in out if ln.startswith("  host: ")) == 1        # moved, not repeated


def test_m2_probe_host_line_is_unchanged(env, monkeypatch):
    p = _probe(env, monkeypatch)
    assert "AS64500" not in (hostinfo.host_line(hostinfo.host_of(p.target.location)) or "x")
    assert hostinfo.host_line(hostinfo.host_of(p.target.location)).startswith("  host: 192.0.2.10")


def test_h2_nothing_new_in_json_or_the_profile(env, monkeypatch):
    p = _probe(env, monkeypatch)
    doc = _show(env, p.id, "--format", "json")
    assert "64500" not in doc and "AS645" not in doc
    lens = ModelLens(env["tmp"] / "db.sqlite", env["tmp"] / "out")
    try:
        blob = json.dumps([e.model_dump() for e in lens.get(p.id).evidence], default=str)
    finally:
        lens.close()
    assert "64500" not in blob


def test_h2_as_values_rechecked_on_print(monkeypatch):
    view = {"host": "h", "looked_at": "2026-12-08T00:00:00Z", "countries": ["US"], "domain": None,
            "addresses": [{"address": "192.0.2.1", "class": "public",
                           "rdap": {"holder": "Org\x1b[31m", "name": "NET-1", "asns": [13335, "AS2; rm", 0, True, 7, 8, 9]}}]}
    monkeypatch.setattr(hostinfo, "view", lambda host, known=None: view)
    line = hostinfo.summary_line("h")
    assert "AS13335, AS7, AS8 NET-1" in line and "rm" not in line and "AS0" not in line and "\x1b" not in line


def test_n1_n2_no_holder_names_the_network_once_and_cuts_before_escaping(monkeypatch):
    view = {"host": "h", "looked_at": "2026-12-08T00:00:00Z", "countries": ["US"], "domain": None,
            "addresses": [{"address": "192.0.2.1", "class": "public",
                           "rdap": {"holder": None, "name": "NET-ONE", "asns": [64500]}}]}
    monkeypatch.setattr(hostinfo, "view", lambda host, known=None: view)
    line = hostinfo.summary_line("h")
    assert "AS64500" in line and (hostinfo.host_line("h") or "").count("NET-ONE") == line.count("NET-ONE")
    view["addresses"][0]["rdap"] = {"holder": "Org", "name": "N" * 59 + "\x1b" + "tail", "asns": []}
    line = hostinfo.summary_line("h")
    assert "\x1b" not in line and "tail" not in line and line.count("N" * 59) == 1
