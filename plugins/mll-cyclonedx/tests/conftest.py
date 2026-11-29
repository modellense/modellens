# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cyclonedx tests: plugins loaded through their entry points, strictly; a temporary mll home (never the real one);
no API key in the environment unless a test sets one."""
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ["MODELLENS_HOME"] = tempfile.mkdtemp(prefix="mll-cdx-test-home-")
sys.path.insert(0, str(Path(__file__).parent))          # catalogue, schemacheck


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    from modellens import plugins
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_PLUGINS", raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS_STRICT", "1")
    plugins._STATE["key"] = None
    yield
    plugins._STATE["key"] = None


# v0.33.1 (plan step 1): the checkout guard (no test opens or changes a modellens.db in the checkout) and the `quiet`
# marker, shared with the core suite; loaded by file path under its own name (never a package import of core tests)
def _load_guard():
    import importlib.util
    import sys as _sys
    from pathlib import Path as _Path
    if "mll_checkout_guard" not in _sys.modules:
        spec = importlib.util.spec_from_file_location(
            "mll_checkout_guard", _Path(__file__).resolve().parents[3] / "tests" / "mll_checkout_guard.py")
        mod = importlib.util.module_from_spec(spec)
        _sys.modules["mll_checkout_guard"] = mod
        spec.loader.exec_module(mod)
    return _sys.modules["mll_checkout_guard"]


_load_guard().load_into(globals())
