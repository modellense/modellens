# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.21.0: listing metadata as evidence (plan v0.21.0 §3 and revisions M5, M7, m1, m4). Every listing here is
synthetic: the keys of the recorded shapes (tests/fixtures/fld/records/keyless-models-2026-11-20/record.json) with invented
values; no catalogue content."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, listings, refine, schemas
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden"
URL = "http://127.0.0.1:1/v1"
M = "acme/widget-7b"


def openrouter(n=3, **over):
    entries = []
    for i in range(n):
        e = {"id": M if i == 0 else f"acme/other-{i}", "canonical_slug": f"acme/widget-7b-2026{i}",
             "hugging_face_id": "acme/Widget-7B" if i == 0 else "", "name": "Widget", "created": 1700000000,
             "description": "invented", "context_length": 65536,
             "architecture": {"modality": "text->text", "input_modalities": ["text", "image"],
                              "output_modalities": ["text"], "tokenizer": "Qwen3", "instruct_type": None},
             "pricing": {"prompt": "0.0000002", "completion": "0.0000008"},
             "top_provider": {"context_length": 65536, "max_completion_tokens": 8192, "is_moderated": False},
             "per_request_limits": None, "supported_parameters": ["tools", "reasoning", "temperature",
                                                                   "structured_outputs"],
             "default_parameters": {}, "knowledge_cutoff": "2025-06-30", "expiration_date": None,
             "alias_target": None, "links": {"details": "/x"}}
        entries.append(e)
    entries[0].update(over)
    return {"data": entries, "total_count": n, "links": {}}


def hf_router(providers=None):
    providers = providers if providers is not None else [
        {"provider": "zeta", "status": "live", "context_length": 32768, "supports_tools": True,
         "supports_structured_output": False, "pricing": {"input": 1}, "throughput": 50, "first_token_latency_ms": 9,
         "uptime_last_day_percent": 99, "is_free": False, "is_model_author": False, "provider_name": "Zeta",
         "quantization": "fp8"},
        {"provider": "alpha", "status": "staging", "context_length": 131072, "supports_tools": False,
         "supports_structured_output": True}]
    return {"object": "list", "data": [
        {"id": M, "object": "model", "created": 1, "owned_by": "acme",
         "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]}, "providers": providers},
        {"id": "acme/b", "object": "model", "created": 1, "owned_by": "acme",
         "architecture": {"input_modalities": ["text"], "output_modalities": ["text"]},
         "providers": [{"provider": "zeta", "status": "live"}]}]}


def deepinfra():
    return {"object": "list", "data": [
        {"id": M, "object": "model", "created": 1, "owned_by": "acme", "root": M, "parent": None,
         "metadata": {"description": "x", "context_length": 32768, "max_tokens": 4096,
                      "pricing": {"input_tokens": 0.1, "output_tokens": 0.3}, "tags": []}},
        {"id": "acme/b", "object": "model", "created": 1, "owned_by": "acme", "root": "acme/b", "parent": None,
         "metadata": None}]}


def nvidia():
    return {"object": "list", "data": [
        {"id": M, "object": "model", "created": 1, "owned_by": "acme", "context_window": 128000, "model_type": "chat",
         "supports_tools": True, "supports_thinking": True, "supports_structured_output": False},
        {"id": "acme/b", "object": "model", "created": 1, "owned_by": "acme", "context_window": 8192,
         "model_type": "embedding", "supports_tools": False, "supports_thinking": False,
         "supports_structured_output": False}]}


def sambanova():
    return {"object": "list", "data": [
        {"id": M, "object": "model", "owned_by": "acme", "context_length": 16384, "max_completion_tokens": 4096,
         "pricing": {"prompt": "0.0000006", "completion": "0.0000012", "input_cache_read": "0",
                     "input_cache_write": "0"}, "sn_metadata": {}}]}


def anthropic():
    return {"data": [{"type": "model", "id": M, "display_name": "Widget", "created_at": "2026-01-01T00:00:00Z",
                      "max_input_tokens": 200000, "max_tokens": 64000}],
            "has_more": False, "first_id": M, "last_id": M}


def plain():
    return {"object": "list", "data": [{"id": M, "object": "model", "created": 1, "owned_by": "acme"},
                                       {"id": "b", "object": "model"}]}


def fields(ev):
    return {e.field: e.value for e in ev}


# ================================================================ T3: shapes

@pytest.mark.parametrize("make,shape", [(openrouter, "openrouter"), (hf_router, "hf-router"), (deepinfra, "deepinfra"),
                                        (nvidia, "nvidia"), (sambanova, "sambanova"), (anthropic, "anthropic"),
                                        (plain, "openai")])
def test_t3_shape_detected(make, shape):
    assert listings.detect_shape(make())[0] == shape


def test_t3_openrouter_fields():
    ev = listings.evidence(openrouter(), M, None, None)
    f = fields(ev)
    assert f["deployment.listing_shape"] == "openrouter"
    assert f["deployment.context_length"] == 65536 and f["deployment.max_output_tokens"] == 8192
    assert f["deployment.listed_tokenizer"] == "Qwen3"
    assert f["training.knowledge_cutoff"] == "2025-06-30"
    assert f["identity.hf_repo"] == "acme/Widget-7B"
    assert f["deployment.listed_price"] == {"prompt": "0.0000002", "completion": "0.0000008", "unit": "USD per token"}
    assert f["deployment.capabilities"] == ["input:image", "input:text", "output:text", "structured_output", "thinking",
                                            "tools"]
    assert "identity.name" not in f
    by = {e.field: e for e in ev}
    assert by["deployment.listing_shape"].confidence == 0.9 and by["training.knowledge_cutoff"].confidence == 0.5
    assert all(e.confidence <= 0.6 for e in ev if e.field not in ("deployment.listing_shape",))
    assert all(e.source == "listing:openrouter" for e in ev)


def test_t3_hf_router_fields_have_no_pricing_or_latency():
    f = fields(listings.evidence(hf_router(), M, None, None))
    ups = f["deployment.upstream_providers"]
    assert [u["provider"] for u in ups] == ["alpha", "zeta"]
    assert ups[1] == {"provider": "zeta", "status": "live", "context_length": 32768, "supports_tools": True,
                      "supports_structured_output": False}
    assert "pricing" not in json.dumps(ups) and "latency" not in json.dumps(ups) and "throughput" not in json.dumps(ups)
    assert f["deployment.capabilities"] == ["input:text", "output:text"]
    assert "deployment.listed_price" not in f


def test_t3_deepinfra_nvidia_sambanova_anthropic_fields():
    f = fields(listings.evidence(deepinfra(), M, None, None))
    assert (f["deployment.context_length"], f["deployment.max_output_tokens"]) == (32768, 4096)
    assert f["deployment.listed_price"] == {"prompt": "0.1", "completion": "0.3", "unit": "not stated"}
    f = fields(listings.evidence(nvidia(), M, None, None))
    assert f["deployment.context_length"] == 128000 and f["deployment.capabilities"] == ["thinking", "tools"]
    f = fields(listings.evidence(sambanova(), M, None, None))
    assert (f["deployment.context_length"], f["deployment.max_output_tokens"]) == (16384, 4096)
    assert f["deployment.listed_price"]["prompt"] == "0.0000006"
    f = fields(listings.evidence(anthropic(), M, None, None))
    assert (f["deployment.context_length"], f["deployment.max_output_tokens"]) == (200000, 64000)


def test_t3_plain_and_unknown_listings_add_nothing():
    assert listings.evidence(plain(), M, None, None) == []
    assert listings.evidence({"data": [{"id": M, "foo": 1}]}, M, None, None) == []
    assert listings.evidence(nvidia(), None, None, None) == [
        e for e in listings.evidence(nvidia(), None, None, None) if e.field == "deployment.listing_shape"]


def test_t3_mixed_and_two_shape_bodies_are_unknown():
    mixed = {"data": nvidia()["data"] + sambanova()["data"] + plain()["data"]}
    assert listings.detect_shape(mixed)[0] == "unknown"
    both = {"data": [{**nvidia()["data"][0], "sn_metadata": {}}]}
    shape, note = listings.detect_shape(both)
    assert shape == "unknown" and "two" in note
    f = fields(listings.evidence(both, M, None, None))
    assert "deployment.listing_shape" not in f and any("two" in x for x in f["deployment.listing_findings"])
    m4 = {"data": [{"id": M, "context_window": 8192, "object": "model"}]}       # nvidia needs all three (m4)
    assert listings.detect_shape(m4)[0] != "nvidia"


def test_t3_served_id_and_canonical_slug():
    body = openrouter()
    assert fields(listings.evidence(body, "nope", M, None))["deployment.context_length"] == 65536
    assert fields(listings.evidence(body, "acme/widget-7b-20260", None, None))["deployment.context_length"] == 65536
    assert listings.evidence(body, "acme/widget", None, None) == [e for e in listings.evidence(body, "acme/widget",
                                                                                             None, None)
                                                                 if e.field == "deployment.listing_shape"]


# ================================================================ T4: hostile listings

def test_t4_hostile_values_are_dropped_and_noted():
    body = openrouter(context_length=2 ** 40, top_provider={"max_completion_tokens": -5},
                      pricing={"prompt": "NaN", "completion": "1e400"}, knowledge_cutoff="9999-01-01",
                      hugging_face_id="../etc/passwd", architecture={"tokenizer": "Qw\x1b[31men",
                                                                     "input_modalities": ["text", "smell"]},
                      expiration_date="June 2025", alias_target={"slug": M})
    ev = listings.evidence(body, M, None, None)
    f = fields(ev)
    for gone in ("deployment.context_length", "deployment.max_output_tokens", "deployment.listed_price",
                 "training.knowledge_cutoff", "identity.hf_repo", "deployment.expiration_date",
                 "deployment.alias_target"):
        assert gone not in f, gone
    assert f["deployment.listed_tokenizer"] == "Qw\\x1b[31men"
    assert f["deployment.capabilities"] == ["input:text", "structured_output", "thinking", "tools"]
    long = fields(listings.evidence(openrouter(architecture={"tokenizer": "Q" * 41}), M, None, None))
    assert "deployment.listed_tokenizer" not in long and any("tokenizer" in n for n in long["deployment.listing_findings"])
    notes = f["deployment.listing_findings"]
    for word in ("context_length", "max_completion_tokens", "price", "knowledge_cutoff", "hugging_face_id",
                 "expiration_date"):
        assert any(word in n for n in notes), word
    assert all("\x1b" not in n for n in notes)


@pytest.mark.parametrize("price", [{"prompt": "-1", "completion": "1"}, {"prompt": "inf", "completion": "1"},
                                   {"prompt": True, "completion": "1"}, {"prompt": "1e7", "completion": "1"},
                                   {"prompt": "abc", "completion": "1"}, {"prompt": None, "completion": None}])
def test_t4_bad_prices(price):
    assert "deployment.listed_price" not in fields(listings.evidence(openrouter(pricing=price), M, None, None))


def test_t4_good_price_forms():
    f = fields(listings.evidence(openrouter(pricing={"prompt": 0, "completion": "1E-6"}), M, None, None))
    assert f["deployment.listed_price"] == {"prompt": "0", "completion": "1E-6", "unit": "USD per token"}


@pytest.mark.parametrize("cutoff,ok", [("2025-06", True), ("2025-06-30", True), ("9999-01-01", False),
                                       ("June 2025", False), ("2025", False), ("", False), ("1989-12", False),
                                       ("2025-13", False), (20250601, False)])
def test_t4_cutoff_forms(cutoff, ok):
    f = fields(listings.evidence(openrouter(knowledge_cutoff=cutoff), M, None, None))
    assert ("training.knowledge_cutoff" in f) is ok


def test_t4_duplicate_ids_with_different_metadata():
    body = openrouter(2)
    body["data"].append({**body["data"][0], "context_length": 1024})
    f = fields(listings.evidence(body, M, None, None))
    assert "deployment.context_length" not in f
    assert any("listed twice with different metadata" in x for x in f["deployment.listing_findings"])
    same = openrouter(2)
    same["data"].append(dict(same["data"][0]))
    assert fields(listings.evidence(same, M, None, None))["deployment.context_length"] == 65536


def test_t4_alias_loop_and_self_alias():
    assert "deployment.alias_target" not in fields(listings.evidence(openrouter(alias_target={"slug": M}), M, None,
                                                                     None))
    f = fields(listings.evidence(openrouter(alias_target={"slug": "acme/other-1", "name": "x"}), M, None, None))
    assert f["deployment.alias_target"] == "acme/other-1"          # one hop, never followed


def test_t4_33_providers_and_odd_data():
    many = [{"provider": f"p{i:02d}", "status": "live", "context_length": 1000 + i} for i in range(33)]
    f = fields(listings.evidence(hf_router(many), M, None, None))
    assert len(f["deployment.upstream_providers"]) == 32
    assert any("33 providers" in x for x in f["deployment.listing_findings"])
    for body in ({"data": "x"}, {"data": ["a", "b"]}, {"data": None}, [], "text", {"data": [None, 1]},
                 {"_text": "<html>", "_truncated": True}):
        assert listings.detect_shape(body)[0] == "unknown"
        assert listings.evidence(body, M, None, None) == []


def test_t4_strings_are_scrubbed_escaped_and_cut():
    key = "sk-live-0123456789abcdefghijklmn"
    body = openrouter(architecture={"tokenizer": key[:30]}, alias_target={"slug": "a‮b/" + key + "x" * 300})
    f = fields(listings.evidence(body, M, None, key))
    assert key not in json.dumps(f) and "‮" not in json.dumps(f, ensure_ascii=False)
    assert len(f.get("deployment.alias_target", "")) <= 200


@pytest.mark.quiet
def test_t4_shape_detection_is_linear():
    big = openrouter(5000)
    raw = json.dumps(big)
    assert len(raw) > 1_000_000
    t0 = time.perf_counter()
    body = json.loads(raw)
    listings.evidence(body, "acme/other-4999", None, None)
    assert time.perf_counter() - t0 < 1.0


# ================================================================ T10: contradictions are findings (revision M5)

def ev(field, value, source, conf=0.9):
    return Evidence(field=field, value=value, confidence=conf, source=source)


def test_t10_cutoff_alias_and_expiry():
    out = listings.contradictions([ev("training.knowledge_cutoff", "2025-06", "listing:openrouter", 0.5),
                                   ev("training.knowledge_cutoff", "October 2023", "probe:cutoff", 0.4)])
    assert out == ["listed cutoff 2025-06; self-reported October 2023"]
    assert listings.contradictions([ev("training.knowledge_cutoff", "2025-06-30", "listing:openrouter", 0.5),
                                    ev("training.knowledge_cutoff", "June 2025", "probe:cutoff", 0.4)]) == []
    out = listings.contradictions([ev("deployment.alias_target", "acme/w-2", "listing:openrouter", 0.6),
                                   ev("identity.name", "acme/w-3", "endpoint:response.model")])
    assert out == ["listing aliases the id to acme/w-2; the API served acme/w-3"]
    assert listings.contradictions([ev("deployment.alias_target", "acme/w-2", "listing:openrouter", 0.6),
                                    ev("identity.name", "acme/w-2", "endpoint:response.model")]) == []
    out = listings.contradictions([ev("deployment.expiration_date", "2020-01-31", "listing:openrouter", 0.6)])
    assert out == ["listing says expired on 2020-01-31"]
    assert listings.contradictions([ev("deployment.expiration_date", "2099-01-31", "listing:openrouter", 0.6)]) == []


class ListingAPI(FakeAPI):
    def __init__(self, listing, **kw):
        super().__init__(**kw)
        self.listing = listing

    def __call__(self, method, url, headers, body):
        if url.endswith("/models"):
            self.log.append((method, url, body))
            return 200, {}, self.listing
        return super().__call__(method, url, headers, body)


# ================================================================ M7: field lists

def test_m7_new_fields_are_known_and_latest_wins():
    new = ("deployment.auth", "deployment.recon", "deployment.listing_shape", "deployment.listing_findings",
           "deployment.context_length", "deployment.max_output_tokens", "deployment.listed_price",
           "deployment.listed_tokenizer", "deployment.alias_target", "deployment.expiration_date",
           "deployment.upstream_providers", "deployment.capabilities", "deployment.auth_header_used",
           "identity.hf_repo")
    for f in new:
        assert f in schemas.PROFILE_FIELDS, f
    for f in new[:-1]:
        assert f.startswith(refine.LATEST_WINS), f
    assert {"listing", "keyless"} <= refine.CORE_SOURCE_PREFIXES
    assert refine.method_group("listing:openrouter") == "listing"
    assert refine.method_group("keyless:nokey-anthropic") == "claim"
