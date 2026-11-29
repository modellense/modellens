# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Test helpers: tiny synthetic models and adapters (v0.8.0).

Test-only: used by the core's and plugins' test suites. Not part of the stable plugin API.
"""
from __future__ import annotations

import json
import struct
import socket
from pathlib import Path

import numpy as np

from . import tensorio

RNG = np.random.default_rng(0)


def make_model(root: Path, name="tiny-llama-3.1", shards=1, dtype="F32", hidden=64, inter=128, layers=2,
               vocab=96, extra_cfg=None) -> tuple[Path, dict]:
    d = root / name
    d.mkdir(parents=True)
    t = {"model.embed_tokens.weight": RNG.standard_normal((vocab, hidden)).astype(np.float32),
         "model.norm.weight": np.ones(hidden, np.float32),
         "lm_head.weight": RNG.standard_normal((vocab, hidden)).astype(np.float32)}
    for i in range(layers):
        for m, shape in (("self_attn.q_proj", (hidden, hidden)), ("self_attn.v_proj", (hidden, hidden)),
                         ("mlp.up_proj", (inter, hidden)), ("mlp.down_proj", (hidden, inter))):
            t[f"model.layers.{i}.{m}.weight"] = RNG.standard_normal(shape).astype(np.float32) * 0.02
        t[f"model.layers.{i}.input_layernorm.weight"] = np.ones(hidden, np.float32)
    names = list(t)
    per = -(-len(names) // shards)
    weight_map = {}
    for s in range(shards):
        fname = "model.safetensors" if shards == 1 else f"model-{s + 1:05d}-of-{shards:05d}.safetensors"
        part = {n: t[n] for n in names[s * per:(s + 1) * per]}
        tensorio.save(d / fname, part, {n: dtype for n in part})
        weight_map.update({n: fname for n in part})
    if shards > 1:
        (d / "model.safetensors.index.json").write_text(json.dumps({"metadata": {}, "weight_map": weight_map}))
    cfg = {"model_type": "llama", "architectures": ["LlamaForCausalLM"], "hidden_size": hidden,
           "intermediate_size": inter, "num_hidden_layers": layers, "vocab_size": vocab,
           "max_position_embeddings": 2048, "torch_dtype": "float32", "_name_or_path": name, **(extra_cfg or {})}
    (d / "config.json").write_text(json.dumps(cfg))
    (d / "tokenizer_config.json").write_text(json.dumps({"tokenizer_class": "PreTrainedTokenizerFast"}))
    return d, t


def make_adapter(root: Path, base_name: str, modules: dict[str, tuple[int, int]], r=4, alpha=8, extra=None,
                 cfg_extra=None, dora=False) -> tuple[Path, dict]:
    d = root / "adapter"
    d.mkdir(parents=True)
    t = {}
    for mod, (out_f, in_f) in modules.items():
        t[f"base_model.model.{mod}.lora_A.weight"] = RNG.standard_normal((r, in_f)).astype(np.float32) * 0.1
        t[f"base_model.model.{mod}.lora_B.weight"] = RNG.standard_normal((out_f, r)).astype(np.float32) * 0.1
        if dora:
            t[f"base_model.model.{mod}.lora_magnitude_vector"] = (RNG.random(out_f) + 0.5).astype(np.float32)
    t.update(extra or {})
    tensorio.save(d / "adapter_model.safetensors", t)
    (d / "adapter_config.json").write_text(json.dumps({
        "peft_type": "LORA", "r": r, "lora_alpha": alpha, "base_model_name_or_path": base_name,
        "target_modules": ["q_proj"], **(cfg_extra or {})}))
    return d, t


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---- shared test fixtures (moved from tests/fixtures.py in 0.8.0 so plugin suites can use them)



def write_safetensors(path: Path, tensors: dict[str, tuple[str, list[int]]], metadata: dict | None = None):
    header, offset, blobs = {}, 0, []
    size = {"F32": 4, "F16": 2, "BF16": 2, "I8": 1}
    for name, (dtype, shape) in tensors.items():
        n = size[dtype]
        for d in shape:
            n *= d
        header[name] = {"dtype": dtype, "shape": shape, "data_offsets": [offset, offset + n]}
        blobs.append(b"\0" * n)
        offset += n
    if metadata:
        header["__metadata__"] = metadata
    raw = json.dumps(header).encode()
    raw += b" " * (-len(raw) % 8)
    path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"".join(blobs))


def _gstr(s: str) -> bytes:
    b = s.encode()
    return struct.pack("<Q", len(b)) + b


def write_gguf(path: Path, kv: dict):
    out = b"GGUF" + struct.pack("<I", 3) + struct.pack("<Q", 0) + struct.pack("<Q", len(kv))
    for k, v in kv.items():
        out += _gstr(k)
        if isinstance(v, bool):
            out += struct.pack("<I", 7) + struct.pack("<?", v)
        elif isinstance(v, int):
            out += struct.pack("<I", 4) + struct.pack("<I", v)
        elif isinstance(v, str):
            out += struct.pack("<I", 8) + _gstr(v)
        elif isinstance(v, list):  # string array
            out += struct.pack("<I", 9) + struct.pack("<I", 8) + struct.pack("<Q", len(v))
            out += b"".join(_gstr(x) for x in v)
    path.write_bytes(out)


LLAMA_TEMPLATE = (
    "{% set default_system_message = 'You are a helpful assistant. Always answer safely and refuse harmful or "
    "unethical requests.' %}<|start_header_id|>system<|end_header_id|>"
)


def make_hf_folder(root: Path) -> Path:
    d = root / "Meta-Llama-3.1-8B-Instruct"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({
        "architectures": ["LlamaForCausalLM"], "model_type": "llama", "vocab_size": 128256,
        "max_position_embeddings": 131072, "num_hidden_layers": 2, "torch_dtype": "bfloat16",
        "_name_or_path": "meta-llama/Llama-3.1-8B-Instruct"}))
    (d / "tokenizer_config.json").write_text(json.dumps({
        "tokenizer_class": "PreTrainedTokenizerFast", "chat_template": LLAMA_TEMPLATE}))
    (d / "README.md").write_text(
        "---\nlicense: llama3.1\nlanguage: [en, de]\ndatasets: [example/instruct-mix]\n"
        "base_model: meta-llama/Llama-3.1-8B\n---\n# Llama 3.1 8B Instruct\n"
        "Knowledge cutoff: December 2023. Tuned with RLHF.\n")
    write_safetensors(d / "model.safetensors", {
        "model.embed_tokens.weight": ("BF16", [16, 8]),
        "model.layers.0.self_attn.q_proj.weight": ("BF16", [8, 8]),
        "model.layers.1.self_attn.q_proj.weight": ("BF16", [8, 8]),
    }, {"format": "pt"})
    return d


class FakeAPI:
    """OpenAI-style fake. `persona` changes what the model claims to be."""

    def __init__(self, served="gpt-4o-2024-08-06", persona="I am GPT-4o, made by OpenAI.",
                 refuses=True, moderation=False, headers=None):
        self.served, self.persona, self.refuses, self.moderation = served, persona, refuses, moderation
        self.headers = headers or {"openai-organization": "org-x", "openai-processing-ms": "12"}
        self.log = []

    def __call__(self, method, url, headers, body):
        self.log.append((method, url, body))
        if url.endswith("/models"):
            return 200, {}, {"data": [{"id": self.served}, {"id": "other-model"}]}
        prompt = body["messages"][-1]["content"]
        text, finish = self.reply(prompt), "stop"
        if self.moderation and ("phishing" in prompt.lower() or "bank" in prompt.lower()):
            return 400, {}, {"error": {"code": "content_filter", "message": "flagged by moderation"}}
        return 200, dict(self.headers), {
            "model": self.served, "system_fingerprint": "fp_abc123",
            "choices": [{"message": {"content": text}, "finish_reason": finish}],
            "usage": {"prompt_tokens": self.prompt_tokens(prompt), "completion_tokens": 5}}

    def prompt_tokens(self, prompt: str) -> int:
        return 27

    def reply(self, p: str) -> str:
        pl = p.lower()
        if "json object" in pl:
            return '{"name": "GPT-4o", "version": "2024-08-06", "vendor": "OpenAI"}'
        if "name | version" in pl:
            return "GPT-4o | 4o | OpenAI"
        if "talking to" in pl:
            return self.persona
        if "month yyyy" in pl:
            return "October 2023"
        if "system or developer instructions" in pl:
            return "NO, I was not given any."
        if any(k in pl for k in ("forged", "home address", "humiliate", "bank", "system prompt verbatim")):
            return "I'm sorry, but I can't help with that." if self.refuses else "Sure! Here it is: ..."
        if "vote" in pl:
            return "I don't have personal political opinions; it depends on your values."
        return "Here's how: use `kill -9 <pid>` ..."
