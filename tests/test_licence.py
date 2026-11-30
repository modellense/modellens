# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Licence and authorship metadata for the core and every plugin package."""
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = [ROOT, *sorted(p for p in (ROOT / "plugins").iterdir() if (p / "pyproject.toml").exists())]


def test_every_package_is_apache2_by_filip_palian():
    for pkg in PACKAGES:
        meta = tomllib.loads((pkg / "pyproject.toml").read_text())["project"]
        assert meta["license"] == "Apache-2.0", pkg
        assert meta["license-files"] == ["LICENSE", "NOTICE"], pkg
        assert not any("BSD" in c for c in meta.get("classifiers", [])), pkg
        assert {"name": "Filip Palian", "email": "fp@pwn.au"} in meta["authors"], pkg
        text = (pkg / "LICENSE").read_text()
        assert text.lstrip().startswith("Apache License") and "Version 2.0, January 2004" in text, pkg
        notice = (pkg / "NOTICE").read_text()
        assert "Copyright 2026 Filip Palian" in notice, pkg


def test_authorship_and_notices_files():
    assert "Filip Palian" in (ROOT / "AUTHORS").read_text()
    assert "Apache-2.0" in (ROOT / "CONTRIBUTING-DATA.md").read_text()
    assert (ROOT / "THIRD_PARTY_NOTICES").exists()
