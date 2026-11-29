#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Merged profile fields of every scan fixture (and a FakeAPI endpoint), as JSON (v0.12.0, plan review #7).

    uv run python scripts/make_merge_golden.py [--root <checkout>] [--out tests/golden/merge-v0.11.0.json]

--root imports `modellens` and the test fixtures from another checkout. The committed golden was produced with
--root at v0.11.0 (`c44f8c1`), before refine.merge learnt method groups; tests/test_fingerprint.py::T1 compares the
current merge with it (file profiles equal; endpoint differences listed explicitly).
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def collect(root: Path) -> dict:
    sys.path[:0] = [str(root), str(root / "tests")]
    from pickle_fixtures import malicious_pickle, write_zip_ckpt, zip_with_pickle
    from test_checkpoints import speechbrain_folder

    from modellens.service import ModelLens
    from modellens.testing import FakeAPI, make_hf_folder, make_model, write_gguf

    out: dict = {}
    with tempfile.TemporaryDirectory() as td:
        t = Path(td)
        lens = ModelLens(t / "g.db", t / "out")

        def dump(name: str, p) -> None:
            out[name] = {k: {"value": json.loads(json.dumps(r.value, default=str).replace(td, "<TMP>")),
                             "confidence": round(r.confidence, 3), "sources": sorted(r.sources),
                             "alternatives": json.loads(json.dumps(r.alternatives, default=str).replace(td, "<TMP>"))}
                         for k, r in sorted(p.fields.items())}

        (t / "hf").mkdir()
        make_hf_folder(t / "hf")
        dump("hf_folder", lens.scan(str(t / "hf"))[0])
        write_gguf(t / "q.gguf", {
            "general.architecture": "qwen2", "general.name": "Qwen2.5 7B Instruct",
            "general.file_type": 15, "general.license": "apache-2.0",
            "qwen2.context_length": 32768, "qwen2.block_count": 28,
            "tokenizer.ggml.model": "gpt2", "tokenizer.ggml.tokens": ["a", "b", "c"],
            "tokenizer.chat_template": "<|im_start|>system\nYou are Qwen.<|im_end|>"})
        dump("gguf", lens.scan(str(t / "q.gguf"))[0])
        d, _ = make_model(t / "st")
        dump("safetensors", lens.scan(str(d))[0])
        speechbrain_folder(t / "hub")
        dump("speechbrain_cache", lens.scan(str(t / "hub"))[0])
        run = t / "run"
        run.mkdir()
        write_zip_ckpt(run / "model.pt", {"w": ("FloatStorage", (10, 10))})
        write_zip_ckpt(run / "optimizer.pt", {"exp_avg": ("FloatStorage", (10, 10))})
        dump("checkpoint_run", lens.scan(str(run))[0])
        evil = t / "evil"
        evil.mkdir()
        write_zip_ckpt(evil / "model.ckpt", {"w": ("FloatStorage", (4, 4))})
        zip_with_pickle(evil / "extra.ckpt", malicious_pickle("os_system", t / "PWNED"))
        dump("malicious_checkpoint", lens.scan(str(evil))[0])
        p, _ = lens.probe("https://api.example.com/v1", transport=FakeAPI(), guardrails=False)
        dump("endpoint_fakeapi_gpt4o", p)
        p, _ = lens.probe("http://x/v1", "m", transport=FakeAPI(served="llama-3.1-70b",
                                                                persona="I'm Aria, built on Claude by Anthropic."),
                          guardrails=False)
        dump("endpoint_fakeapi_persona", p)
        lens.close()
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, default=HERE)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    text = json.dumps(collect(a.root.resolve()), indent=1, sort_keys=True, ensure_ascii=False)
    if a.out:
        a.out.write_text(text + "\n", encoding="utf-8")
        print(f"wrote {a.out}")
    else:
        print(text)


if __name__ == "__main__":
    main()
