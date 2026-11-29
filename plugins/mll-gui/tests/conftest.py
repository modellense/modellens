# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui tests: the plugin loaded through its entry point, strictly; a temporary mll home and catalogue per test (never
the real ~/.modellens or ./modellens.db). The subprocess layer is replaced by a recorder wherever a real process is not
needed (gfix.Recorder); servers bind 127.0.0.1 on an ephemeral port and are shut down after each test."""
import os
import tempfile

import pytest

os.environ["MODELLENS_HOME"] = tempfile.mkdtemp(prefix="mll-gui-test-home-")


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    from modellens import plugins
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_PLUGINS", raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.delenv("MODELLENS_KEY_ALIAS", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS_STRICT", "1")
    plugins._STATE["key"] = None
    yield
    plugins._STATE["key"] = None


@pytest.fixture
def lens(tmp_path):
    from modellens.plugin_api import ModelLens
    lens = ModelLens(tmp_path / "cat.db", tmp_path / "out")
    yield lens
    lens.close()


@pytest.fixture
def gui(lens):
    """A served App with a Recorder in place of the subprocess layer; yields gfix.Client."""
    import gfix
    rec = gfix.Recorder()
    app, server, client = gfix.serve(lens, rec)
    try:
        yield client
    finally:
        gfix.stop(server)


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
