# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""forms come from plugin_api.command_tree (groups as `mll --help`), never a list;
excluded commands; secret-taking commands greyed; flow-owned and plan --json params never ordinary fields; MODEL_ID as a
metavar token → catalogue select; --pack from `mll pack list` when mll-packs is loaded; probe URL|NAME → endpoints."""
import json
import os
import subprocess
import sys
import textwrap

import pytest

import gfix


@pytest.fixture(scope="module")
def forms():
    from mll_gui import introspect
    return introspect.forms(gfix.real_tree())


def form(forms, *path):
    for g in forms:
        for c in g["commands"]:
            if c["path"] == list(path):
                return c
    raise KeyError(path)


def fields(f):
    return {x["name"]: x for x in f["fields"]}


def test_groups_follow_the_help(forms):
    from modellens.plugin_api import command_tree
    assert [g["group"] for g in forms] == [g["group"] for g in command_tree()]
    assert forms[0]["group"] == "Core"
    assert any(g["group"].startswith("mll-gui ") for g in forms)


def test_routes(forms):
    assert form(forms, "probe")["route"] == "plan"
    assert form(forms, "list")["route"] == "run"
    assert form(forms, "remove")["route"] == "remove"


def test_refdata_update_goes_through_plan_and_confirm(forms):
    """Core v0.31.0: `refdata update` sends a third-party request, so the GUI plans it first; the
    read-only refdata commands run."""
    assert form(forms, "refdata", "update")["route"] == "plan"
    for sub in ("status", "show", "diff"):
        assert form(forms, "refdata", sub)["route"] == "run"


@pytest.mark.parametrize("path", [["serve"], ["shell"], ["gui"]])
def test_excluded(forms, path):
    f = form(forms, *path)
    assert f["excluded"] and f["route"] is None and f["fields"] == []


def test_flow_owned_and_plan_json_not_fields(forms):
    for path in (["probe"], ["evaluate"], ["refine"], ["drift"], ["remove"]):
        names = set(fields(form(forms, *path)))
        assert not names & {"plan_only", "plan_json", "yes", "force", "dry_run"}, path
    assert "as_json" in fields(form(forms, "drift"))           # drift's own --json is the user's
    assert "as_json" not in fields(form(forms, "remove"))      # remove's --json is the flow's


def test_widgets(forms):
    probe = fields(form(forms, "probe"))
    assert probe["base_url"]["widget"] == "endpoint"
    assert probe["style"]["widget"] == "select" and probe["style"]["choices"] == ["openai", "anthropic", "responses",
                                                                                       "gemini", "ollama", "tgi",
                                                                                       "llamacpp"]   # 0.21.2
    assert probe["intensity"]["widget"] == "number" and probe["intensity"]["min"] == 0 and probe["intensity"]["max"] == 9
    assert fields(form(forms, "refine"))["sets"]["widget"] == "repeat"
    assert fields(form(forms, "show"))["pid"]["widget"] == "model"


@pytest.mark.parametrize("path,name", [(["diff"], "a"), (["diff"], "b"), (["remove"], "model_ids"), (["drift"], "pid")])
def test_model_id_token(forms, path, name):
    f = fields(form(forms, *path))[name]
    assert f["widget"] == "model" or (f["widget"] == "repeat" and f["model"] is True)


def test_model_id_is_a_token_not_a_substring():
    from mll_gui import introspect
    assert introspect.is_model_id("URL|MODEL_ID|PATH")
    assert introspect.is_model_id("[PARENT_MODEL_ID]")
    assert introspect.is_model_id("[MODEL_ID]...")
    assert not introspect.is_model_id("MODEL_IDS") and not introspect.is_model_id("NOT_A_MODEL_IDX")
    assert not introspect.is_model_id(None) and not introspect.is_model_id("JOB_ID")


def test_secret_option_greys_the_command():
    from mll_gui import introspect
    extra = {"path": ["leak"], "help": "x", "epilog": None, "plugin": "t", "sends_requests": True,
             "params": [gfix.param("api_key", ["--api-key"], secret=True), gfix.param("x", ["--x"])]}
    f = form(introspect.forms(gfix.tree_with(extra)), "leak")
    assert f["excluded"] == "takes a secret: use the terminal" and f["fields"] == []


def test_hidden_params_not_rendered():
    from mll_gui import introspect
    extra = {"path": ["hid"], "help": None, "epilog": None, "plugin": "t", "sends_requests": False,
             "params": [gfix.param("h", ["--h"], hidden=True), gfix.param("v", ["--v"])]}
    f = form(introspect.forms(gfix.tree_with(extra)), "hid")
    assert list(fields(f)) == ["v"]


def test_help_text_kept_as_text(forms):
    f = form(forms, "probe")
    assert "Find out which model and service answer" in f["help"]


def _tree_in_subprocess(tmp_path, plugins_env, extra_path=None):
    code = textwrap.dedent("""
        import json
        from modellens.plugin_api import command_tree
        from mll_gui import introspect
        print(json.dumps(introspect.forms(command_tree())))
    """)
    env = {k: v for k, v in os.environ.items() if k not in ("MODELLENS_PLUGINS_STRICT", "MODELLENS_DB")}
    env["MODELLENS_HOME"] = str(tmp_path / "home")
    if plugins_env is not None:
        env["MODELLENS_PLUGINS"] = plugins_env
    if extra_path:
        env["PYTHONPATH"] = str(extra_path)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=120,
                       cwd=str(tmp_path))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_without_plugins(tmp_path):
    f = _tree_in_subprocess(tmp_path, "none")
    assert [g["group"] for g in f] == ["Core"]
    probe = fields(form(f, "probe"))
    assert "max_cost" not in probe


def test_with_a_plugin_that_fails_to_load(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "brokenplug.py").write_text("raise ImportError('broken on purpose')\n")
    f = _tree_in_subprocess(tmp_path, "brokenplug", tmp_path / "pkg")
    groups = [g["group"] for g in f]
    assert groups[0] == "Core" and any(g.startswith("mll-cost") for g in groups)
    assert not any("broken" in g for g in groups)
    assert form(f, "probe")["route"] == "plan"


def test_probe_form_offers_no_targets_options_and_keeps_url_required(forms):
    """core 0.35.0: --targets, --parallel, --host-interval, --same-key-all-hosts are terminal-only;
    URL|NAME is optional on the CLI but required in the form."""
    f = fields(form(forms, "probe"))
    assert not {"targets", "parallel", "host_interval", "same_key"} & set(f)
    assert f["base_url"]["required"] is True and f["base_url"]["widget"] == "endpoint"
