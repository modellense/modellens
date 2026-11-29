# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.30.1 (plan v0.30.1 items 3-4, revisions M1, M4, M5): `show options` one line per key with a kind filter,
subcommand rows (route suggest / canary seed filled, provider link/unlink guided), plugin tables and `missing_rows`."""
from __future__ import annotations

import io

import click
import pytest

import stub_harness as rc
from modellens import plugins
from modellens import shell as sh
from modellens.cli import FriendlyGroup, main
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import make_model

KEY = "sk-shell-v0301-test-0123456789abcdef"
TS = rc.test_server()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist" / "history"))
    monkeypatch.setenv("MODELLENS_OUTPUT", str(tmp_path / "out"))
    lens = ModelLens(tmp_path / "t.db", tmp_path / "out")
    a, _ = make_model(tmp_path / "models", name="tiny-a")
    pa = lens.scan(str(a))[0]
    pe, _ = lens.probe(rc.BASE, TS.ROUTER_MODEL, "openai", api_key=KEY, guardrails=False,
                       transport=rc.stub("router-acme", None), intensity=3, route_pref=["only=Acme"])
    return {"lens": lens, "file": pa, "ep": pe}


def new_shell(env, group=None):
    out, err = io.StringIO(), io.StringIO()
    return sh.Shell(env["lens"], group=group or main, out=out, err=err), out, err


def run(s, out, err, line):
    out.seek(0), out.truncate(), err.seek(0), err.truncate()
    code = s.execute(line)
    return code, out.getvalue(), err.getvalue()


ALL_KEYS = (*sh.SESSION_KEYS, *sh.SESSION_SETTINGS)


def key_lines(text):
    return {ln.split()[0]: ln for ln in text.splitlines()[1:] if ln.startswith("  ")}


# ---------------------------------------------------------------- A3 show options
def test_a3_one_line_per_key_without_a_model(env):
    s, out, err = new_shell(env)
    run(s, out, err, "set suite arith-smoke")
    code, o, _ = run(s, out, err, "show options")
    lines = o.splitlines()
    assert code == 0 and lines[0] == "selected model: -"
    assert len(lines) == 1 + len(ALL_KEYS) == 15                       # review M5: 12 keys + 2 settings (0.40.0: threshold gone, 7d9ea58)
    keys = key_lines(o)
    assert set(keys) == set(ALL_KEYS)
    assert keys["suite"].split()[1] == "arith-smoke" and "applies to:" in keys["suite"]
    assert keys["max-tokens"].split()[1] == "-"
    assert "evaluate" in keys["suite"]
    assert "keys:" not in o and "filtered" not in o                     # the comma-separated line is gone


def test_a3_filtered_for_the_selected_kind_and_all(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['file'].id}")
    o = run(s, out, err, "show options")[1]
    assert o.splitlines()[0].startswith(f"selected model: {env['file'].id}") and "(filtered for file)" in o
    keys = key_lines(o)
    assert "top" in keys and "inspect" in keys["top"]                  # inspect: file only
    run(s, out, err, f"use {env['ep'].id}")
    o = run(s, out, err, "show options")[1]
    assert "(filtered for endpoint)" in o
    keys = key_lines(o)
    assert "top" not in keys and "position" not in keys                # inspect/directions never take an endpoint
    assert "limit" in keys and "drift" in keys["limit"] and "suite" in keys
    o = run(s, out, err, "show options --all")[1]
    assert "filtered" not in o and set(key_lines(o)) == set(ALL_KEYS)
    assert "inspect" in key_lines(o)["top"]


def test_a3_show_options_other_forms_still_go_to_show(env):
    s, out, err = new_shell(env)
    code, o, e = run(s, out, err, "show options --evidence")         # test_AT14's rule kept
    assert code != 0 and "selected model" not in o


# ---------------------------------------------------------------- A4 subcommand rows
def test_a4_route_suggest_uses_the_selected_model(env, monkeypatch):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['ep'].id}")
    assert s.expand("route suggest") == ["route", "suggest", env["ep"].id]
    assert s.expand("route suggest --json") == ["route", "suggest", env["ep"].id, "--json"]
    assert s.expand(f"route suggest {env['file'].id}") == ["route", "suggest", env["file"].id]   # explicit wins
    calls = []
    monkeypatch.setattr(ep, "requests_transport", lambda *a: calls.append(a))
    code, o, e = run(s, out, err, "route suggest")
    assert code == 0, e
    assert "--route-pref pin:Acme" in o and not calls


def test_a4_provider_link_without_an_id_gets_the_guidance_line(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['ep'].id}")
    code, o, e = run(s, out, err, "provider link openrouter")
    assert code == 2
    assert "Missing argument" not in e
    lines = [ln for ln in e.splitlines() if ln.strip()]
    assert len(lines) == 1
    assert "never uses the selected model" in lines[0]
    assert lines[0].endswith(f"type: provider link openrouter {env['ep'].id}")
    code, o, e = run(s, out, err, "provider unlink")
    assert code == 2 and e.strip().endswith(f"type: provider unlink NAME {env['ep'].id}")
    assert env["lens"].store.provider("openrouter")[0] is None        # nothing linked
    s.selected = None
    code, o, e = run(s, out, err, "provider link openrouter")
    assert code == 2 and e.strip().endswith("type: provider link openrouter MODEL_ID")


def test_v0302_guide_line_counts_positionals_not_option_values(env):
    """v0.30.2 (work review m1): an option value before the name is not a positional; the ID is still appended."""
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['ep'].id}")
    code, o, e = run(s, out, err, "provider link --hop 2 openrouter")
    assert code == 2 and e.strip().endswith(f"type: provider link --hop 2 openrouter {env['ep'].id}")
    code, o, e = run(s, out, err, "provider link --hop=2")
    assert code == 2 and e.strip().endswith(f"type: provider link --hop=2 NAME {env['ep'].id}")


def test_a4_provider_link_with_both_arguments_runs(env):
    s, out, err = new_shell(env)
    run(s, out, err, f"use {env['ep'].id}")
    code, o, e = run(s, out, err, f"provider link acme2 {env['ep'].id}")
    assert code == 0, e


# ---------------------------------------------------------------- A6 missing_rows
def test_a6_missing_rows_empty_with_all_plugins_loaded(tmp_path):
    """Every plugin installed in this environment loaded (the core suite runs with plugins off, so a child process)."""
    import json
    import os
    import subprocess
    import sys
    code = ("import json; from modellens import cli, shell, plugins;"
            "print(json.dumps([shell.missing_rows(cli.main), sorted({getattr(c, 'mll_plugin', None) or '' "
            "for c in cli.main.commands.values()} - {''}), [i.name for i in plugins._INFOS.values() "
            "if i.status == 'loaded']]))")
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
    env.update(MODELLENS_HOME=str(tmp_path / "home"), MODELLENS_DB=str(tmp_path / "x.db"))
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    missing, owners, loaded = json.loads(r.stdout.strip().splitlines()[-1])
    assert missing == [], missing
    assert set(owners) <= set(sh.PLUGIN_TABLES), owners
    if not loaded:
        pytest.skip("no plugin installed in this environment")


def test_v0303_help_set_one_line_per_key_with_description(env):
    """v0.30.3 (owner, 2026-11-26): `help set` / `? set` list every key on its own line with what it is for."""
    assert set(sh.KEY_HELP) == {*sh.SESSION_KEYS, *sh.SESSION_SETTINGS}       # drift: one text per key, no stale ones
    s, out, err = new_shell(env)
    for line in ("help set", "? set"):
        code, text, _ = run(s, out, err, line)
        assert code == 0
        for k in (*sh.SESSION_KEYS, *sh.SESSION_SETTINGS):
            mine = [ln for ln in text.splitlines() if ln.startswith(f"  {k} ") or ln.startswith(f"  {k:<15} ")]
            assert len(mine) == 1 and sh.KEY_HELP[k] in mine[0], (k, text)
        assert "used by: evaluate" in text and "verbose|normal|quiet" in text
    assert "progress" in sh.VERB_HELP["set <key> <value>"] and "help set" in sh.VERB_HELP["set <key> <value>"]
