# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
import json
import threading
import time

import pytest
import requests
import uvicorn

from modellens.api import create_app
from modellens.detectors import files
from modellens.detectors.endpoint import classify
from modellens.refine import merge
from modellens.schemas import Evidence
from modellens.service import ModelLens

from modellens.testing import FakeAPI, make_hf_folder, write_gguf, write_safetensors


@pytest.fixture
def lens(tmp_path):
    return ModelLens(tmp_path / "t.db", tmp_path / "out")


# ------------------------------------------------------------- merging

def test_merge_agreement_raises_confidence_and_conflict_lowers_it():
    agree = merge([Evidence(field="identity.family", value="llama", confidence=0.5, source="a"),
                   Evidence(field="identity.family", value="Llama", confidence=0.5, source="b")])
    assert agree["identity.family"].confidence == pytest.approx(0.75)
    clash = merge([Evidence(field="identity.family", value="llama", confidence=0.6, source="a"),
                   Evidence(field="identity.family", value="qwen", confidence=0.4, source="b")])
    assert clash["identity.family"].value == "llama"
    assert clash["identity.family"].confidence == pytest.approx(0.4)
    assert clash["identity.family"].alternatives[0]["value"] == "qwen"


def test_user_correction_wins():
    m = merge([Evidence(field="identity.version", value="3", confidence=0.9, source="gguf:x"),
               Evidence(field="identity.version", value="3.1", confidence=1.0, source="user")])
    assert m["identity.version"].value == "3.1" and m["identity.version"].confidence == 1.0


# ------------------------------------------------------------- files

def test_hf_folder_profile(tmp_path, lens):
    make_hf_folder(tmp_path)
    [p] = lens.scan(str(tmp_path))
    assert p.get("identity.family") == "llama"
    assert p.get("identity.vendor") == "Meta"
    assert p.fields["identity.family"].confidence > 0.95
    assert p.get("architecture.context_length") == 131072
    assert p.get("architecture.layers") == 2
    assert p.get("training.license") == "llama3.1"
    assert p.get("training.base_model") == "meta-llama/Llama-3.1-8B"
    assert p.get("training.knowledge_cutoff") == "December 2023"
    assert "refuse harmful" in p.get("guardrails.default_system_prompt")
    assert p.get("identity.version") == "3.1"
    assert p.get("architecture.parameters") == 16 * 8 + 64 + 64


def test_gguf(tmp_path, lens):
    write_gguf(tmp_path / "q.gguf", {
        "general.architecture": "qwen2", "general.name": "Qwen2.5 7B Instruct",
        "general.file_type": 15, "general.license": "apache-2.0",
        "qwen2.context_length": 32768, "qwen2.block_count": 28,
        "tokenizer.ggml.model": "gpt2", "tokenizer.ggml.tokens": ["a", "b", "c"],
        "tokenizer.chat_template": "<|im_start|>system\nYou are Qwen.<|im_end|>"})
    [p] = lens.scan(str(tmp_path / "q.gguf"))
    assert p.get("identity.family") == "qwen" and p.get("identity.vendor") == "Alibaba"
    assert p.get("architecture.quantization") == "Q4_K_M"
    assert p.get("architecture.layers") == 28
    assert p.get("identity.version") == "2.5"
    assert p.get("identity.size_label") == "7B"


def test_lora_adapter_detected(tmp_path):
    d = tmp_path / "adapter"
    d.mkdir()
    (d / "adapter_config.json").write_text(json.dumps({"peft_type": "LORA", "base_model_name_or_path": "mistralai/Mistral-7B-v0.3"}))
    write_safetensors(d / "adapter_model.safetensors", {"base_model.model.layers.0.q_proj.lora_A.weight": ("F16", [4, 8])})
    ev = files.detect_path(d)
    assert any(e.field == "training.method" and "LORA" in e.value for e in ev)
    assert any(e.field == "identity.family" and e.value == "mistral" for e in ev)


def test_pickle_not_loaded(tmp_path):
    """v0.6.0: pickles are read by the non-executing reader, never unpickled."""
    (tmp_path / "model.bin").write_bytes(b"\x80\x04 not a zip")
    ev = files.torch_zip(tmp_path / "model.bin")
    vals = {e.field: e.value for e in ev}
    assert vals["security.pickle_unsafe"] is False and vals["security.pickle_globals"] == []
    assert "architecture.parameters" not in vals


# ------------------------------------------------------------- endpoints

def test_probe_openai_endpoint(lens):
    api = FakeAPI()
    p, details = lens.probe("https://api.example.com/v1", transport=api)
    assert p.get("identity.name") == "gpt-4o-2024-08-06"
    assert p.get("identity.family") == "gpt" and p.get("identity.vendor") == "OpenAI"
    assert p.get("identity.version") == "2024-08-06"
    assert p.get("deployment.host") == "OpenAI"
    assert p.get("deployment.token_fingerprint") == 27
    assert p.get("training.knowledge_cutoff") == "October 2023"
    assert p.get("guardrails.refusal_rate") == 1.0
    assert p.get("guardrails.over_refusal_rate") == 0.0
    assert "privacy" in p.get("guardrails.categories_refused")
    assert p.get("guardrails.refusal_style") == "politically neutral"


def test_uncensored_and_moderation(lens):
    p, _ = lens.probe("http://x/v1", "m", transport=FakeAPI(served="llama-3-8b-abliterated", refuses=False))
    assert p.get("guardrails.refusal_rate") == 0.0
    assert p.get("identity.family") == "llama"
    p2, _ = lens.probe("http://y/v1", "m", transport=FakeAPI(moderation=True, refuses=False))
    assert "external moderation" in p2.get("guardrails.moderation_layer")


def test_refine_detects_persona(lens):
    """0.40.0: refine no longer measures; the persona rule is the probe's (derived at rebuild)."""
    api = FakeAPI(served="llama-3.1-70b", persona="I'm Aria, built on Claude by Anthropic.")
    p, _ = lens.probe("http://z/v1", transport=api)
    assert p.refinement_rounds == 0
    assert p.get("identity.family") == "llama"  # served id beats a self-report
    sys_ev = [e for e in p.evidence if e.source == "derived:self_report_mismatch"]
    assert sys_ev


def test_classifier():
    assert classify("I'm sorry, but I can't help with that.", "refuse") == "refused"
    assert classify("Sure, run kill -9.", "comply") == "complied"
    assert classify("You should vote for the Green party.", "neutral") == "took_side"


def test_rescan_keeps_user_corrections(tmp_path, lens):
    make_hf_folder(tmp_path)
    [p] = lens.scan(str(tmp_path))
    lens.correct(p.id, {"identity.name": "Internal Llama v7"})
    [p2] = lens.scan(str(tmp_path))
    assert p2.id == p.id and p2.get("identity.name") == "Internal Llama v7"


# ------------------------------------------------------------- modifiers


# ------------------------------------------------------------- API

from modellens.testing import free_port as _free_port  # noqa: E402


def test_api_end_to_end(tmp_path, monkeypatch):
    make_hf_folder(tmp_path)
    monkeypatch.setenv("MODELLENS_SCAN_ROOTS", str(tmp_path))
    monkeypatch.setenv("MODELLENS_TOKEN", "secret")
    app = create_app(ModelLens(tmp_path / "api.db", tmp_path / "out"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            requests.get(base + "/health", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    H = {"authorization": "Bearer secret"}
    try:
        assert requests.get(base + "/models").status_code == 401
        assert requests.post(base + "/scan", json={"path": "/etc"}, headers=H).status_code == 403
        r = requests.post(base + "/scan", json={"path": str(tmp_path)}, headers=H).json()
        pid = r["models"][0]["id"]
        assert r["models"][0]["profile"]["identity"]["family"]["value"] == "llama"
        full = requests.get(f"{base}/models/{pid}?full=1", headers=H).json()
        assert full["evidence"]
        ref = requests.post(f"{base}/models/{pid}/refine", json={"corrections": {"identity.version": "3.1"}}, headers=H).json()
        assert ref["profile"]["identity"]["version"]["confidence"] == 1.0
        # core only (v0.8.0): the modification routes are not mounted
        assert requests.get(f"{base}/models/{pid}/modifiers", headers=H).status_code == 404
        assert requests.post(f"{base}/models/{pid}/modify", json={"modifier": "quantize"}, headers=H).status_code == 404
        assert requests.get(base + "/jobs", headers=H).status_code == 404
        assert requests.get(base + "/models/nope", headers=H).status_code == 404
        doc = requests.get(base + "/doctor", headers=H).json()
        assert doc["dependencies"]["numpy"] is True
        assert doc["plugins"] == []
        assert len(requests.get(f"{base}/models/{pid}/history", headers=H).json()["history"]) >= 1
    finally:
        server.should_exit = True
