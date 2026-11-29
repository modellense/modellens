# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.31.1 (plan mll-aa 0.1.0 §2, revisions M1-M5): a keyed, non-redistributable reference source for the core
tests. `BEHAVIOUR` (module state, set by a test) says what `fetch` does: "ok" (one GET), "extra" (one GET more than it
declared), "elsewhere" (a GET outside its declared URL), "two" (two GETs, as declared)."""
from __future__ import annotations

from modellens.plugin_api import RefRows, RefSource

KEY_ENV = "MLL_TOY_REF_KEY"
URL = "http://127.0.0.1:9/toy/models"
ATTRIBUTION = "Toy Keyed Data (test only)"
BEHAVIOUR = {"mode": "ok", "rows": None}


def default_rows() -> RefRows:
    return RefRows(
        models=[{"ref_id": "anthropic/claude-sonnet-4-5", "name": "Claude Sonnet 4.5"},
                {"ref_id": "toyvendor/toy-only-1", "name": "Toy Only 1"}],
        aliases=[{"ref_id": "toyvendor/toy-only-1", "alias": "toy-only-1", "kind": "own"}],
        prices=[{"ref_id": "anthropic/claude-sonnet-4-5", "seller": "anthropic", "input": 4.0, "output": 15.0},
                {"ref_id": "toyvendor/toy-only-1", "seller": "toyvendor", "input": 1.5, "output": 3.0}],
        speeds=[{"ref_id": "toyvendor/toy-only-1", "statistic": "mean", "tokens_per_s": 123.4, "ttft_s": 0.56}],
        facts=[{"ref_id": "toyvendor/toy-only-1", "key": "toy_index", "value": 42.5, "version": 3}])


def _fetch(client):
    mode = BEHAVIOUR["mode"]
    if mode == "elsewhere":
        client.get("http://127.0.0.1:9/other/path")
    n = {"ok": 1, "two": 2, "extra": 3}.get(mode, 1)
    for i in range(n):
        status, _ = client.get(f"{URL}?page={i + 1}")
        if status != 200:
            raise RuntimeError(f"toy: HTTP {status}")
    return None


def _load(_raw) -> RefRows:
    return BEHAVIOUR["rows"]() if BEHAVIOUR["rows"] else default_rows()


def source(url: str = URL, credential=("x-api-key", KEY_ENV), requests: int = 2, min_requests: int | None = 1,
           redistributable: bool = False, name: str = "toykey") -> RefSource:
    return RefSource(name, "LicenseRef-toy", ATTRIBUTION, redistributable, _fetch, _load, requests, url,
                     credential=credential, min_requests=min_requests,
                     labels={"facts": "Toy Data (Toy Index v{version})", "speeds": "Speed ({statistic}, toy)"})


class _Plugin:
    name, version, api = "toykeyed", "0.0.1", 2

    def __init__(self, sources):
        self._sources = sources

    def refdata_sources(self):
        return self._sources() if callable(self._sources) else self._sources


plugin = _Plugin(lambda: [source()])
cleartext = type("_Clear", (_Plugin,), {"name": "toykeyed2"})(
    lambda: [source(url="http://example.com/toy/models")])
badheader = type("_BadH", (_Plugin,), {"name": "toykeyed3"})(
    lambda: [source(credential=("x api key", KEY_ENV))])
badmin = type("_BadM", (_Plugin,), {"name": "toykeyed4"})(lambda: [source(min_requests=3)])
withquery = type("_Q", (_Plugin,), {"name": "toykeyed5"})(lambda: [source(url=URL + "?k=1")])
