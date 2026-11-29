# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Helpers for tests that run mll against the stub app of `scripts/test_server.py` in process."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://testserver/v1"
MODEL = "qwen2.5-0.5b-instruct"


def test_server():
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    ts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ts)
    return ts


def stub(mode: str | None, log: list | None = None):
    """A transport over the stub app of `mode` (in process, like tests/test_keyless.py `_stub`)."""
    from starlette.testclient import TestClient

    from modellens.detectors import endpoint as ep
    ts = test_server()
    c = TestClient(ts.make_stub_app(mode=mode, max_requests=2000))

    def transport(method, url, headers, body):
        if log is not None:
            log.append((method, url, body))
        r = c.request(method, url.split("http://testserver", 1)[-1], json=body, headers=headers)
        raw, cut = ep.read_capped(iter([r.content[i:i + 65536] for i in range(0, len(r.content), 65536)]))
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)
    return transport


def all_modes() -> list[str | None]:
    ts = test_server()
    return [None, *ts.STUB_MODES, *ts.nokey_modes()]


INDICATOR_SOURCES = ("derived:indicators", "trait:")


def without_indicators(run: dict) -> dict:
    """A run with the indicator and timing evidence removed (they are new on every probe)."""
    return {**run, "evidence": [e for e in run["evidence"] if not str(e[3]).startswith(INDICATOR_SOURCES)
                                and e[3] != "measure:timing"]}
