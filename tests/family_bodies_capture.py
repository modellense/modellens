# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.48.0: the request bodies of the five new API families. Run as a script
(`python tests/family_bodies_capture.py OUT.json`) to write `tests/golden/family-bodies-v0.48.0.json`;
`tests/test_v0480_families.py` runs `capture` against the current code and compares.

Two parts: `cases` (ChatClient.converse per family: plain, system + two turns + temperature, temperature known to be
rejected, both thinking modes) and `probes` (every request of a probe against the family's stub in
scripts/test_server.py: guardrails off, tokenizer on, so the sampling check, listing, tokenizer/count bodies and the
want-text bodies are all pinned; for the thinking stubs also the retries). Headers are kept by name only, with the
credential header's value masked."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

from modellens.detectors import endpoint as ep

ROOT = Path(__file__).resolve().parents[1]
KEY = "sk-test-v0480-bodies-0123456789abcdef"
MSGS3 = [{"role": "user", "content": "one"}, {"role": "assistant", "content": "echo 1: one"},
         {"role": "user", "content": "two ü ’"}]
FAMILIES = ("responses", "gemini", "ollama", "tgi", "llamacpp")
BASES = {"responses": "/v1", "gemini": "/v1beta", "ollama": "", "tgi": "", "llamacpp": ""}
MODELS = {"responses": "gpt-5-mini", "gemini": "gemini-2.5-flash", "ollama": "qwen2.5:0.5b",
          "tgi": "Qwen2.5-0.5B-Instruct", "llamacpp": "qwen"}
CASES = [
    # name suffix, temperature_ok, thinking_mode, messages, system, max_tokens, temperature
    ("plain", None, None, [{"role": "user", "content": "hi"}], None, 1024, None),
    ("system-temp", None, None, MSGS3, "be brief", 77, 0.7),
    ("temp-zero", None, None, [{"role": "user", "content": "hi"}], None, 8, 0),
    ("temp-rejected", False, None, MSGS3, None, 1024, 0.7),
    ("disabled", None, "disabled", MSGS3, "s", 50, None),
    ("budget", None, "budget", MSGS3, None, 50, 0.5),
]
PROBE_MODES = tuple(f"family-{f}" for f in FAMILIES) + (
    "family-responses-thinking", "family-gemini-thinking", "family-gemini-thinking-always", "family-ollama-thinking")


def _server():
    if "mll_test_server" not in sys.modules:
        spec = importlib.util.spec_from_file_location("mll_test_server", ROOT / "scripts" / "test_server.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["mll_test_server"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["mll_test_server"]


def _headers(h: dict) -> dict:
    out = {}
    for k, v in sorted((h or {}).items()):
        k = k.lower()
        out[k] = "<key>" if KEY in str(v) else v
    return out


def cases() -> dict:
    out = {}
    for fam in FAMILIES:
        for name, tok, mode, msgs, system, mt, temp in CASES:
            seen: list = []

            def transport(method, url, headers, body, seen=seen, **kw):
                seen.append({"method": method, "path": url[len("http://stub"):], "headers": _headers(headers),
                             "body": body})
                return 200, {}, {}
            c = ep.ChatClient("http://stub" + BASES[fam], MODELS[fam], fam, KEY, transport, temperature_ok=tok,
                              thinking_mode=mode)
            c.converse([dict(m) for m in msgs], system=system, max_tokens=mt, temperature=temp)
            out[f"{fam}-{name}"] = seen[:1]            # the first body (an empty reply may be retried)
    return out


def probes() -> dict:
    from starlette.testclient import TestClient

    from modellens.service import ModelLens
    ts = _server()
    out = {}
    for mode in PROBE_MODES:
        fam = mode.split("-")[1]
        client = TestClient(ts.make_stub_app(mode=mode))
        seen: list = []

        def transport(method, url, headers, body, seen=seen, client=client, **kw):
            path = url[len("http://testserver"):]
            seen.append({"method": method, "path": path, "headers": _headers(headers), "body": body})
            r = client.request(method, path, headers=headers, json=body, follow_redirects=False)
            raw, cut = ep.read_capped([r.content])
            return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)
        d = tempfile.mkdtemp(prefix="mll-family-bodies-")
        lens = ModelLens(Path(d) / "db.sqlite", Path(d) / "out")
        try:
            lens.probe("http://testserver" + BASES[fam], MODELS[fam], fam, api_key=KEY, guardrails=False,
                       transport=transport)
        finally:
            lens.close()
        out[mode] = seen
    return out


def capture() -> dict:
    return {"cases": cases(), "probes": probes()}


if __name__ == "__main__":
    os.environ.setdefault("MODELLENS_PLUGINS", "none")
    os.environ.setdefault("MODELLENS_HOME", tempfile.mkdtemp(prefix="mll-family-bodies-home-"))
    os.environ.pop("MODELLENS_API_KEY", None)
    doc = {"_note": "v0.48.0 request bodies of the five new API families (tests/family_bodies_capture.py)",
           **capture()}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True, ensure_ascii=False)
        f.write("\n")
