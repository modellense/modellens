# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.25.0 core part of the STIX train (plan v0.25.0 §1, §5 K1, K2, K5 and the revisions): the `stix` extra, the
core-version accessor, and the help texts. mll-stix's own tests live in plugins/mll-stix."""
from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path

import modellens
from modellens import cli, plugin_api, plugins

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- K1: the extra and the install hint
def test_k1_pyproject_has_the_stix_extra_and_workspace_source():
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert meta["project"]["optional-dependencies"]["stix"] == ["mll-stix"]
    assert meta["tool"]["uv"]["sources"]["mll-stix"] == {"workspace": True}
    assert "exclude" not in meta["tool"]["uv"]["workspace"]          # plan revision B3: the line is gone
    assert (ROOT / "plugins" / "mll-stix" / "pyproject.toml").is_file()


def test_k1_install_hint_names_the_extra():
    assert plugins.KNOWN_EXPORTERS["stix"] == "mll-stix"
    assert plugins.KNOWN_EXPORTER_INSTALL["mll-stix"] == "install it with: uv sync --extra stix"
    assert "uv sync --extra stix" in cli.unknown_format_message("stix")


# ---------------------------------------------------------------- K2: core_version()
def test_k2_core_version_is_the_package_version():
    assert callable(plugin_api.core_version)
    assert plugin_api.core_version() == modellens.__version__
    assert isinstance(plugin_api.core_version(), str)
    assert "core_version" in plugin_api.__all__
    assert plugin_api.PLUGIN_API == 2 and plugin_api.SUPPORTED_APIS == (1, 2)


# ---------------------------------------------------------------- §1.4: help texts name stix
def test_help_texts_mention_a_stix_bundle():
    assert "stix" in cli.EVIDENCE_TEXT_ONLY and "cyclonedx" in cli.EVIDENCE_TEXT_ONLY
    assert "a cyclonedx BOM or a stix bundle" in cli.JSON_NOTE

