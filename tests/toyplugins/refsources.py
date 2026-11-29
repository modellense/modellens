# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.31.0: reference data source plugins for the refdata tests (plan v0.31.0 §2, A8, revision M7)."""
from __future__ import annotations

from modellens.plugin_api import RefRows, RefSource

SENTINEL_ID = "sentinelvendor/sentinel-model-x9"
SENTINEL_ALIAS = "sentinel-alias-q7"
SENTINEL_PRICE = 777.777
SENTINEL_GPT4O = (2.47777, 9.77777)      # near the creator's 2.50/10.00, so the systematic check accepts the source
ATTRIBUTION = "Sentinel Data Co. (test only, not redistributable)"


def _rows(_raw) -> RefRows:
    return RefRows(models=[{"ref_id": SENTINEL_ID, "name": "Sentinel X9"}, {"ref_id": "openai/gpt-4o"}],
                   aliases=[{"ref_id": SENTINEL_ID, "alias": SENTINEL_ALIAS, "kind": "own"},
                            {"ref_id": SENTINEL_ID, "alias": "gpt-4o", "kind": "own"}],
                   prices=[{"ref_id": SENTINEL_ID, "seller": "sentinelvendor", "input": SENTINEL_PRICE,
                            "output": SENTINEL_PRICE},
                           {"ref_id": "openai/gpt-4o", "seller": "openai", "input": SENTINEL_GPT4O[0],
                            "output": SENTINEL_GPT4O[1]}])


class _Plugin:
    name, version, api = "toyref", "0.0.1", 2

    def __init__(self, sources):
        self._sources = sources

    def refdata_sources(self):
        return self._sources


plugin = _Plugin([RefSource("sentinel", "LicenseRef-test", ATTRIBUTION, False, lambda client: None, _rows)])
twin = type("_Twin", (_Plugin,), {"name": "toyref2"})(
    [RefSource("sentinel", "LicenseRef-test", ATTRIBUTION, False, lambda client: None, _rows)])
reserved = type("_Res", (_Plugin,), {"name": "toyref3"})(
    [RefSource("models.dev", "MIT", "x", True, lambda client: None, _rows)])
badname = type("_Bad", (_Plugin,), {"name": "toyref4"})(
    [RefSource("Bad Name", "MIT", "x", True, lambda client: None, _rows)])
