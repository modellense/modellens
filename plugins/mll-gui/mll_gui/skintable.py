# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.55.0: a few stored profile fields of every model in one read, for the app skins (Loom compares over a
thousand models). Field names from a fixed list, values cut and scrubbed, cached per profile by `updated_at`; stored values only."""
from __future__ import annotations

import threading

from modellens.plugin_api import scrub

MAX_FIELDS, MAX_STR, MAX_ITEMS, MAX_DEPTH = 24, 200, 12, 3
FIELDS = (
    "target.model", "target.style",              # the stored target's own: the listed model id and the API style
    "identity.name", "identity.family", "identity.vendor", "identity.version", "identity.size_label", "identity.generation",
    "identity.hf_repo", "identity.publisher", "architecture.type", "architecture.parameters", "architecture.layers",
    "architecture.context_length", "architecture.vocab_size", "architecture.precision", "architecture.quantization",
    "architecture.format", "architecture.tokenizer", "architecture.hidden_size", "training.base_model",
    "training.knowledge_cutoff", "training.license", "training.languages", "guardrails.refusal_rate",
    "guardrails.over_refusal_rate", "guardrails.refusal_style", "deployment.host", "deployment.server",
    "deployment.service", "deployment.gateway", "deployment.auth", "deployment.context_length", "deployment.max_output_tokens",
    "deployment.listed_price", "deployment.listed_tokenizer", "deployment.capabilities",
    "deployment.upstream_providers", "deployment.rogue_indicators", "deployment.listing_findings", "deployment.reference_model",
    "deployment.reference_price", "deployment.price_ratio", "deployment.free_offer", "deployment.keyless_chat",
    "deployment.drift", "deployment.drift_checked_at", "deployment.drift_intermittent",
    "deployment.reply_models", "deployment.tls", "lineage.parent",
    "lineage.modifier", "lineage.status")
KNOWN = frozenset(FIELDS)


class TableRefused(ValueError):
    pass


def small(v, keys=(), depth: int = 0):
    """A stored value cut to what a table cell needs; a text `scrub` would change is not sent."""
    if v is None or isinstance(v, (bool, int, float)):
        return v
    if isinstance(v, str):
        v = v[:MAX_STR]
        return None if scrub(v, list(keys)) != v else v
    if depth >= MAX_DEPTH:
        return None
    if isinstance(v, dict):
        return {str(k)[:60]: small(x, keys, depth + 1) for k, x in list(v.items())[:MAX_ITEMS]}
    if isinstance(v, (list, tuple)):
        return [small(x, keys, depth + 1) for x in list(v)[:MAX_ITEMS]]
    return None


class SkinTable:
    def __init__(self, reads, keys=lambda: []):
        self.reads, self.keys = reads, keys
        self.lock = threading.Lock()
        self.cache: dict = {}                    # id -> (updated_at, {field: value})

    def get(self, fields: str | None) -> dict:
        names = [x for x in (fields or "").split(",") if x]
        if not names or len(names) > MAX_FIELDS or len(set(names)) != len(names):
            raise TableRefused(f"fields: 1 to {MAX_FIELDS} different field names")
        for n in names:
            if n not in KNOWN:
                raise TableRefused(f"fields: {n[:60]!r} is not one of the table's fields")
        store, keys = self.reads.store, list(self.keys())
        with self.reads.lock:
            rows = store.list()
        out, coverage = {}, dict.fromkeys(names, 0)
        with self.lock:
            for gone in set(self.cache) - {r["id"] for r in rows}:
                del self.cache[gone]
            for r in rows:
                hit = self.cache.get(r["id"])
                if hit is None or hit[0] != r["updated_at"]:
                    with self.reads.lock:
                        p = store.get(r["id"])
                    held = {} if p is None else {"target.model": small(p.target.model_hint, keys), "target.style": small(p.target.api_style, keys),
                                                 **{k: small(fr.value, keys) for k, fr in p.fields.items() if k in KNOWN}}
                    hit = self.cache[r["id"]] = (r["updated_at"], {k: v for k, v in held.items() if v not in (None, "", [], {})})
                vals = [hit[1].get(n) for n in names]
                for n, v in zip(names, vals):
                    coverage[n] += v is not None
                out[r["id"]] = vals
        return {"fields": names, "rows": out, "coverage": coverage, "total": len(rows)}
