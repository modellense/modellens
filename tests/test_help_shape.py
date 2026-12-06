# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.49.1: every core command says in plain words what it does, and what it
reads, writes and sends; `command_tree` carries each group's `about` and each subcommand's `group_help`."""
import importlib.util
import sys
from pathlib import Path

import pytest


def _shape():
    if "mll_help_shape" not in sys.modules:
        spec = importlib.util.spec_from_file_location("mll_help_shape", Path(__file__).with_name("help_shape.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["mll_help_shape"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["mll_help_shape"]


def test_at1_every_core_command_has_the_shape():
    assert _shape().check_owner(None) == []


def test_at1_network_exception_rows_exist():
    hs = _shape()
    assert hs.missing_exceptions(None) == []
    assert all(reason for _, reason in hs.NETWORK_EXCEPTIONS.values())


def test_at1_rendered_help_has_four_lines(tmp_path):
    hs = _shape()
    out = [p for path, _, _ in hs.walk(None) for p in hs.rendered_problems(path, tmp_path / "help.db")]
    assert out == []


def test_at1_the_rule_catches_a_bad_command():
    import click

    hs = _shape()

    @click.command(epilog="\b\nReads: nothing\nWrites: nothing\nNetwork: none\nExample: mll x")
    def good():
        """Do one plain thing."""

    @click.command(epilog="Reads: nothing\nWrites: nothing\nNetwork: none\nExample: mll x")
    def unwrapped():
        """v0.1.0: do a thing."""

    assert hs.problems(["good"], good, set()) == []
    assert hs.problems(["good"], good, {id(good)}) == ["good: sends requests but says Network: none"]
    bad = hs.problems(["unwrapped"], unwrapped, set())
    assert any("version prefix" in p for p in bad) and any("\\b block" in p for p in bad)


def test_at2_core_about_and_group_help():
    from modellens import cli, plugin_api
    from modellens.detectors.endpoint import escape_control
    tree = plugin_api.command_tree()
    core = tree[0]
    assert core["group"] == "Core" and core["about"] == cli.CORE_ABOUT and len(cli.CORE_ABOUT) <= cli.ABOUT_MAX
    by = {tuple(c["path"]): c for c in core["commands"]}
    look = by[("endpoints", "lookup")]
    assert look["group_help"] == escape_control(cli.main.commands["endpoints"].help)
    assert "Reads:" not in look["group_help"]                   # the group's help only, never its epilog
    assert "group_help" not in by[("endpoints",)] and "group_help" not in by[("probe",)]


@pytest.mark.parametrize("summary, want", [
    ("Local reports\x1b[31m in plain words", "Local reports\\x1b[31m in plain words"),
    ("x" * 400, "x" * 300),
    ("x" * 298 + "\x1b" + "y" * 10, "x" * 298 + "\\x1b" + "y"),   # cut first, then escaped: never half an escape
    (None, ""),
])
def test_at2_plugin_about_from_distribution_summary(monkeypatch, summary, want):
    import types
    from importlib import metadata

    from modellens import cli, plugins
    cmd = types.SimpleNamespace(mll_plugin="fake")
    monkeypatch.setattr(plugins, "info_for", lambda owner: types.SimpleNamespace(dist="fake-dist"))
    monkeypatch.setattr(metadata, "metadata", lambda dist: {} if summary is None else {"Summary": summary})
    assert cli.group_about([("x", cmd, ())]) == want


def test_at2_plugin_about_missing_distribution(monkeypatch):
    import types
    from importlib import metadata

    from modellens import cli, plugins
    cmd = types.SimpleNamespace(mll_plugin="fake")
    monkeypatch.setattr(plugins, "info_for", lambda owner: None)
    assert cli.group_about([("x", cmd, ())]) == ""

    def boom(dist):
        raise metadata.PackageNotFoundError(dist)
    monkeypatch.setattr(plugins, "info_for", lambda owner: types.SimpleNamespace(dist="gone"))
    monkeypatch.setattr(metadata, "metadata", boom)
    assert cli.group_about([("x", cmd, ())]) == ""
