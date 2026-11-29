# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Console entry points: `modellens` and its short alias `mll` run the same CLI."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_mll_alias_points_at_the_same_cli():
    scripts = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["scripts"]
    assert scripts["modellens"] == "modellens.cli:main"
    assert scripts["mll"] == scripts["modellens"]
