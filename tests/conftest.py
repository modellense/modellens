# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core tests run with plugins disabled, so an installed plugin cannot change core results (v0.8.0 #8)."""
import os

import pytest

# Before any test module imports modellens.cli (which mounts plugin commands at import time).
os.environ["MODELLENS_PLUGINS"] = "none"
# v0.16.0 (review r3): the key-alias salt and any plugin data never go into the real ~/.modellens
import tempfile  # noqa: E402
from pathlib import Path  # noqa: E402
os.environ["MODELLENS_HOME"] = _HOME = tempfile.mkdtemp(prefix="mll-test-home-")
# v0.31.0: no shipped reference snapshot, so every earlier test and golden is unchanged; the refdata
# tests opt in (monkeypatch MODELLENS_REFDATA_SNAPSHOT to the shipped file or a fixture)
os.environ["MODELLENS_REFDATA_SNAPSHOT"] = ""

# v0.33.1: no test opens or changes a modellens.db in the checkout (in process, per test, per session),
# and the `quiet` marker for scripts/run_suites.py's quiet stage
import mll_checkout_guard  # noqa: E402

mll_checkout_guard.load_into(globals())


@pytest.fixture(autouse=True)
def _core_only(monkeypatch):
    from modellens import plugins
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.delenv("MODELLENS_PLUGINS_STRICT", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)     # v0.33.1: a run with MODELLENS_DB exported is unchanged
    plugins._STATE["key"] = None
    yield
    plugins._STATE["key"] = None
    # v0.69.0: a key binding a test left in the shared home sent the key in later tests of the same worker
    (Path(_HOME) / "keys.json").unlink(missing_ok=True)
