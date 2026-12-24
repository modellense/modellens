# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core data shapes: evidence in, a merged profile out."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field

# v0.29.0: indicator fields are evidence about the provider, not something refine can raise
INDICATOR_FIELDS = ("deployment.vendor_traits", "deployment.rogue_indicators",
                    # v0.31.0: reference data and the price check (refdata and rebuild only; refine cannot raise them)
                    "deployment.reference_model", "deployment.reference_price", "deployment.price_ratio",
                    "deployment.free_offer")    # v0.33.0: the free link (free update/probe saves only)
# Every field a detector may report. Dotted names group into profile sections.
PROFILE_FIELDS = (
    "identity.name", "identity.family", "identity.vendor", "identity.version",
    "identity.size_label",
    "architecture.type", "architecture.parameters", "architecture.layers",
    "architecture.context_length", "architecture.vocab_size",
    "architecture.precision", "architecture.quantization", "architecture.format",
    "architecture.tokenizer", "architecture.hidden_size", "architecture.intermediate_size",
    "training.base_model", "training.datasets", "training.knowledge_cutoff",
    "training.license", "training.languages", "training.method",
    "guardrails.refusal_rate", "guardrails.categories_refused",
    "guardrails.system_prompt", "guardrails.default_system_prompt",
    "guardrails.moderation_layer", "guardrails.refusal_style",
    "guardrails.over_refusal_rate",
    "deployment.host", "deployment.server", "deployment.available_models",
    "deployment.token_fingerprint", "deployment.system_fingerprint",
    "deployment.service", "deployment.gateway", "deployment.service_probe", "identity.generation",   # v0.16.0
    # v0.21.0: keyless reconnaissance, listing metadata, the auth header choice
    "deployment.auth", "deployment.recon", "deployment.auth_header_used", "deployment.listing_shape",
    "deployment.listing_findings", "deployment.context_length", "deployment.max_output_tokens",
    "deployment.listed_price", "deployment.listed_tokenizer", "deployment.alias_target", "deployment.expiration_date",
    "deployment.upstream_providers", "deployment.capabilities", "identity.hf_repo",
    # v0.29.0: provider indicators (derived from stored evidence; never identity fields)
    "deployment.vendor_traits", "deployment.rogue_indicators",
    "deployment.reference_model", "deployment.reference_price", "deployment.price_ratio",              # v0.31.0
    "deployment.free_offer",                                                                        # v0.33.0
    "deployment.reply_models",                        # v0.43.0: what each chat reply of a probe reported
    "deployment.external_scan",                       # v0.49.0: the latest imported scan record (mll import aimap)
    "deployment.tls",                                 # v0.52.0: TLS certificate details from the probe's handshake
    "deployment.keyless_chat",                        # v0.54.0: the anonymous check (one unkeyed chat)
    "deployment.reported_cost",                       # v0.54.0: the replies' `usage.cost` (gateway; evidence only)
    "deployment.api_routes",                          # v0.59.0: which OpenAI-style API routes the host serves
    "deployment.listing_read",                        # v0.70.0: when the stored `/models` id list was read
    "deployment.text_provenance",                     # v0.59.0: watermark signals in the probe's own chat replies
    "identity.card_tags",                             # v0.37.0: a model card's `tags` list (strings only; watchlist)
    "lineage.parent", "lineage.modifier", "lineage.job", "lineage.base_profile",
    "lineage.status", "lineage.warning",
    "identity.publisher", "identity.revision",
    "architecture.runtime", "architecture.output_classes", "architecture.sample_rate",
    "architecture.input_features", "architecture.embedding_dim",
    "security.pickle_unsafe", "security.pickle_globals", "security.dangerous_globals", "security.findings",
    "exposure.findings",                                                                            # v0.28.0
    "file.size_bytes", "file.sha256", "file.entropy", "file.opaque",   # v0.58.0: opaque model files (inventory only)
    "file.container",                                                 # v0.64.0: v3 container section listing
)


class Evidence(BaseModel):
    """One observation about a model, from one source."""
    field: str
    value: Any
    confidence: float = Field(ge=0.0, le=1.0)
    source: str  # e.g. "gguf:general.name", "endpoint:response.model", "user"
    note: str | None = None


class Target(BaseModel):
    kind: Literal["file", "endpoint"]
    location: str  # path, or base URL
    model_hint: str | None = None  # model id passed to an endpoint
    # v0.48.0: = families.STYLES (a test pins them equal)
    api_style: Literal["openai", "anthropic", "responses", "gemini", "ollama", "tgi", "llamacpp"] | None = None


class FieldResult(BaseModel):
    value: Any
    confidence: float
    sources: list[str]
    alternatives: list[dict[str, Any]] = []


class ModelProfile(BaseModel):
    id: str = Field(default_factory=lambda: uuid4().hex[:12])
    target: Target
    fields: dict[str, FieldResult] = {}
    evidence: list[Evidence] = []
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    refinement_rounds: int = 0

    def get(self, field: str, default: Any = None) -> Any:
        r = self.fields.get(field)
        return r.value if r else default

    def low_confidence_fields(self, threshold: float = 0.6) -> list[str]:
        return [f for f, r in self.fields.items() if r.confidence < threshold and f not in INDICATOR_FIELDS]

    def summary(self) -> dict[str, Any]:
        """Nested, human-friendly view: {section: {key: {value, confidence}}}."""
        out: dict[str, dict[str, Any]] = {}
        for name, r in sorted(self.fields.items()):
            section, key = name.split(".", 1)
            out.setdefault(section, {})[key] = {"value": r.value, "confidence": round(r.confidence, 2)}
        return out
