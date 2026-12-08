# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Recorded exception v0.56.0 ("Yes, keyless only", 2026-12-08): a probe of a base with a path now also sends
three keyless GETs (/api/version, /api/ps, /version) at the origin root in its keyless listing-path part. The modules
that import this fixture pin request sequences, counts, outputs or evidence recorded before 0.56.0 for other features;
they run with those three root GETs turned off. The new requests are pinned by tests/test_v0560_versions.py
(test_q3_*), tests/test_v0480_families.py::test_2_probe_per_family and tests/test_v0481_patch.py::test_196_*."""
import pytest

from modellens import listing_paths as lp


@pytest.fixture(autouse=True)
def _pre_0560_root_paths(monkeypatch):
    monkeypatch.setattr(lp, "ROOT_KEYLESS", {})
