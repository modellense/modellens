# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.30.1 (core): every command of this plugin says in plain words what
it does, and what it reads, writes and sends (the core's shared check, `tests/help_shape.py`, loaded by file path)."""
import importlib.util
import sys
from pathlib import Path

OWNER = "gui"


def _shape():
    if "mll_help_shape" not in sys.modules:
        spec = importlib.util.spec_from_file_location(
            "mll_help_shape", Path(__file__).resolve().parents[3] / "tests" / "help_shape.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["mll_help_shape"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["mll_help_shape"]


def test_every_command_has_the_shape():
    hs = _shape()
    assert hs.walk(OWNER), "the plugin's commands are not loaded"
    assert hs.check_owner(OWNER) == []


def test_network_exception_rows_exist():
    assert _shape().missing_exceptions(OWNER) == []


def test_rendered_help_has_four_lines(tmp_path):
    hs = _shape()
    assert [p for path, _, _ in hs.walk(OWNER) for p in hs.rendered_problems(path, tmp_path / "help.db")] == []


def test_introspect_passes_about_and_group_help():
    """0.30.1: /api/tree's forms carry each group's `about` and a subcommand's `group_help` (both
    optional: an older core gives None)."""
    from modellens import plugin_api

    from mll_gui import introspect
    groups = introspect.forms(plugin_api.command_tree())
    core = groups[0]
    assert core["group"] == "Core" and core["about"]
    look = next(f for f in core["commands"] if f["label"] == "endpoints lookup")
    assert look["group_help"] and "Reads:" not in look["group_help"]
    assert next(f for f in core["commands"] if f["label"] == "probe")["group_help"] is None
    gui = next(g for g in groups if g["group"].startswith("mll-gui"))
    assert gui["about"].startswith("ModelLens plugin:")
    old = introspect.forms([{"group": "Core", "commands": [{"path": ["list"], "help": "x", "epilog": None,
                                                            "params": [], "sends_requests": False}]}])
    assert old[0]["about"] is None and old[0]["commands"][0]["group_help"] is None
