# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.52.0 (with its revisions; owner report 2026-12-07): a `--targets` line without MODEL is the
keyless check of that host: never the key, never a listing-picked model, and one key still goes to one host
only. Mixed lists, trailing slashes, blank lines and comments are accepted; a bad line is named."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, drift, keys, plugin_api
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens, parse_targets
from test_v0340_parallel import Fleet
from modellens.testing import FakeAPI

H1, H2 = "http://127.0.0.1:1/v1", "http://127.0.0.2:1/v1"
M1 = "gpt-4o-2024-08-06"
KEY = "sk-test-v0520-0123456789abcdef"
QUICK = ["--no-guardrails"]


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


def tfile(tmp_path, lines, name="targets.txt"):
    p = tmp_path / name
    p.write_text("".join(f"{x}\n" for x in lines))
    return str(p)


def run(tmp_path, args, monkeypatch, transport, env=None, db="db.sqlite"):
    monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / db), *args], env=env or {})


def stored(tmp_path, db="db.sqlite"):
    lz = ModelLens(tmp_path / db, tmp_path / "out")
    try:
        return [lz.get(r["id"]) for r in lz.store.list()]
    finally:
        lz.close()


# ---------------------------------------------------------------- U1: the parser

def test_U1_url_only_mixed_trailing_slash_comments_and_blanks():
    text = ("﻿# the owner's list\n\nhttps://api.meta.ai/v1\n  https://api.inference.crusoecloud.com/v1/  \n"
            "https://api.openai.com/v1 gpt-4o\n# done\n\n")
    assert parse_targets(text.encode(), 256, 64 * 1024) == [
        (3, "https://api.meta.ai/v1", None),
        (4, "https://api.inference.crusoecloud.com/v1/", None),
        (5, "https://api.openai.com/v1", "gpt-4o"),
    ]


@pytest.mark.parametrize("line, text", [
    ("https://a.example/v1 m extra", "line 1: expected `URL|NAME` or `URL|NAME MODEL`, got 3 fields"),
    ("https://u:p@a.example/v1", "line 1:"),
    ("http://127.0.0.1:99999/v1", "line 1: the URL's host or port is not valid"),
])
def test_U1_bad_lines_are_named(line, text):
    with pytest.raises(ValueError) as e:
        parse_targets(f"{line}\n".encode(), 256, 64 * 1024)
    assert text in str(e.value)


# ---------------------------------------------------------------- U2: the CLI

def test_U2_35_url_only_lines_with_a_key_plan_keyless_and_no_P4_refusal(tmp_path, monkeypatch):
    lines = [f"http://127.0.0.{i}:1/v1" for i in range(1, 36)]
    f = Fleet({})
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, lines), "--plan-only"], monkeypatch, f,
            env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert "the key would go to a second host" not in r.output and KEY not in r.output
    creds = [ln for ln in r.output.splitlines() if ln.startswith("credentials:")]
    assert len(creds) == 35
    assert all(ln.startswith("credentials: none (keyless check: no MODEL on line ") for ln in creds), creds[:3]
    assert "plan only: nothing was sent" in r.output and f.log == [] and stored(tmp_path) == []


def test_U2_mixed_list_key_only_to_the_model_line_and_key_options_skip_url_only(tmp_path, monkeypatch):
    f = Fleet({(H1, M1): FakeAPI(served=M1), (H2, "x"): FakeAPI(served="x")})
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [H2, f"{H1} {M1}"]), "--guardrail-level", "2"],
            monkeypatch, f, env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert "note: --guardrail-level applies to lines with a MODEL only; 1 line without one runs the keyless check" \
        in r.output
    sent = {(h, a) for h, _m, _u, _b, _t, a in f.log}
    assert all(a is None for h, a in sent if h == H2) and any(h == H2 for h, _ in sent)
    assert any(h == H1 and a == f"Bearer {KEY}" for h, a in sent)
    assert "(keyless check)" in r.output and KEY not in r.output
    profs = {p.target.location: p for p in stored(tmp_path)}
    assert profs[H2].get("deployment.recon") == "keyless" and not profs[H2].target.model_hint


def test_U2_url_only_line_never_gets_route_pref_or_auth_header(tmp_path, monkeypatch):
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, ["https://api.example.net/v1"]), "--plan-only",
                       "--route-pref", "strict-privacy"], monkeypatch, Fleet({}), env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert "credentials: none (keyless check: no MODEL on line 1)" in r.output


def test_U2_P4_still_holds_for_two_model_lines(tmp_path, monkeypatch):
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", "http://127.0.0.9:1/v1",
                                                              f"{H2} {M1}"]), "--plan-only"],
            monkeypatch, Fleet({}), env={"MODELLENS_API_KEY": KEY, "MODELLENS_HOME": str(tmp_path / "home")})
    # v0.60.0: no refusal any more; the unbound key goes to no host of a list naming several
    assert r.exit_code == 0, r.output
    assert not any(ln.startswith("credentials:") and "→" in ln for ln in r.output.splitlines()), r.output


def test_U2_duplicate_url_only_lines_refused(tmp_path, monkeypatch):
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [H1, H1 + "/"]), "--plan-only"], monkeypatch, Fleet({}))
    assert r.exit_code == 2 and "lines 1 and 2 name the same target" in r.output


# ---------------------------------------------------------------- U4: sweeps never start to send a key there

def test_U4_drift_all_skips_keyless_only_profiles(tmp_path, monkeypatch):
    f = Fleet({(H1, M1): FakeAPI(served=M1), (H2, "x"): FakeAPI(served="x")})
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [H2, f"{H1} {M1}"]), *QUICK], monkeypatch, f,
            env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    profs = {p.target.location: p for p in stored(tmp_path)}
    assert drift.keyless_only(profs[H2]) and not drift.keyless_only(profs[H1])
    f.log.clear()
    keys.unbind(H1)                     # another test of this process may have bound the shared stub address
    r = run(tmp_path, ["drift", "--all", "--plan-only"], monkeypatch, f, env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    # v0.60.0: every profile drifts; the keyless-only one never gets the key; owner item 1 (2026-12-11): the
    # loopback one gets it only once bound (or with --auth key)
    assert "(part 2 of 2)" in r.output and f.log == []
    creds = [ln for ln in r.output.splitlines() if ln.startswith("credentials:")]
    assert sorted(creds) == ["credentials: none (no key bound to this host: `mll keys`)",
                             "credentials: none (this profile was first probed without a key)"], r.output
    assert KEY not in r.output


# ---------------------------------------------------------------- U3: plugin_api.targets_check

def test_U3_targets_check_shape():
    ok = plugin_api.targets_check("# c\nhttps://a.example/v1\n\nhttps://b.example/v1 m\n")
    assert ok == {"ok": True, "line": None, "problem": None, "targets": [
        {"line": 2, "target": "https://a.example/v1", "model": None, "keyless": True},
        {"line": 4, "target": "https://b.example/v1", "model": "m", "keyless": False}]}
    bad = plugin_api.targets_check("https://a.example/v1\nx y z\n")
    assert bad == {"ok": False, "line": 2, "problem": "expected `URL|NAME` or `URL|NAME MODEL`, got 3 fields",
                   "targets": []}
    assert plugin_api.targets_check("")["line"] is None
    assert plugin_api.targets_check("") ["problem"] == "no targets in the file"
    cred = plugin_api.targets_check("https://u:p@a.example/v1\n")
    assert cred["line"] == 1 and "p@" not in json.dumps(cred)
    assert plugin_api.targets_check(None)["ok"] is False          # never raises



def test_m1_global_no_key_keeps_the_guardrail_level_refusal(tmp_path, monkeypatch):
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [H1]), "--no-key", "--guardrail-level", "2",
                       "--plan-only"], monkeypatch, Fleet({}))
    s = run(tmp_path, ["probe", H1, "--no-key", "--guardrail-level", "2", "--plan-only"], monkeypatch, Fleet({}))
    assert r.exit_code == 2 and s.exit_code == 2, (r.output, s.output)


def test_m2_two_url_only_lines_name_the_keyless_check_not_none(tmp_path, monkeypatch):
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [H1, H1]), "--plan-only"], monkeypatch, Fleet({}))
    assert r.exit_code == 2 and "(keyless check)" in r.output and "None" not in r.output


def test_m4_a_bare_cr_or_line_separator_never_makes_a_url_the_model():
    for sep in ("\r", "\u2028", "\x0b", "\u00a0", "\x1b"):
        for line in (f"https://a.example/v1{sep}https://b.example/v1", f"https://a.example/v1 m{sep}x"):
            with pytest.raises(ValueError) as e:
                parse_targets(f"# ok\n{line}\n".encode(), 256, 64 * 1024)
            assert f"line 2: holds the character U+{ord(sep):04X}" in str(e.value)
    assert parse_targets(b"https://a.example/v1\tm\r\n", 256, 64 * 1024) == [(1, "https://a.example/v1", "m")]
