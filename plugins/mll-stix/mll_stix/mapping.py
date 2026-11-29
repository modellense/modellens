# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The field table (copied from mll-cyclonedx 0.1.0, plan v0.25.0 §3.4: "Field kinds reuse the cyclonedx table rules
exactly"; plugins never import each other, so tests/test_stix.py S13 pins the copy), the claim sources of revision m8
and the confidence mapping of §3.4 / revision m2.

Rules:
- a core field (namespace in CORE_NAMESPACES) is exported only through a row here; a core field without a row gives
  kind `unmapped`: presence, confidence and sources, never its value (fail closed);
- a field outside the core namespaces belongs to a plugin: kind `plugin`, presence, confidence and sources only;
- an excluded row (system prompts, guardrail discrepancies, a user-corrected `deployment.host`) has no value and no
  alternatives in any form;
- the path rule applies to plain string values, the `value` of alternatives, the string elements of
  PATH_ELEMENT_FIELDS, and the part of a source after its first ':'.
The `why` texts below are mll-cyclonedx's (they name CycloneDX places); only the kinds matter here.
"""
from __future__ import annotations

import math
import re
from decimal import ROUND_HALF_UP, Decimal

VALUE, EXCLUDED, EXPERIMENTAL = "value", "excluded", "experimental"
# field namespaces the core writes (schemas.PROFILE_FIELDS sections and the evaluation fields)
CORE_NAMESPACES = frozenset({"identity", "architecture", "training", "guardrails", "deployment", "lineage", "security",
                             "eval", "behavior", "forensics"})
# list fields whose string elements are local-path reduced too (work review R4: the same values appear in modelCard)
PATH_ELEMENT_FIELDS = ("training.datasets",)

# field (or pattern) -> (kind, why)
ROWS: dict[str, tuple[str, str]] = {
    # identity (also component name/version/supplier/publisher/purl/modelCard, §3.2)
    "identity.name": (VALUE, "component name; path-reduced when a local path (M4)"),
    "identity.family": (VALUE, "modelCard architectureFamily when qualified (§3.2)"),
    "identity.vendor": (VALUE, "component supplier.name"),
    "identity.version": (VALUE, "component version"),
    "identity.size_label": (VALUE, "as stored"),
    "identity.generation": (VALUE, "as stored"),
    "identity.publisher": (VALUE, "component publisher"),
    "identity.revision": (VALUE, "purl version from an HF cache path (D10)"),
    "identity.hf_repo": (VALUE, "a listing's self-report: property only, never a purl (D10)"),
    # architecture
    **{f"architecture.{k}": (VALUE, "as stored") for k in (
        "type", "parameters", "layers", "context_length", "vocab_size", "precision", "quantization", "format",
        "tokenizer", "hidden_size", "intermediate_size", "runtime", "output_classes", "sample_rate", "input_features",
        "embedding_dim")},
    # training
    "training.base_model": (VALUE, "path-reduced when a local path (M4)"),
    "training.datasets": (VALUE, "modelCard datasets when qualified (§3.2)"),
    **{f"training.{k}": (VALUE, "as stored") for k in (
        "knowledge_cutoff", "license", "languages", "method", "cutoff_self_report")},
    # guardrails
    **{f"guardrails.{k}": (VALUE, "rates, categories and levels; no prompt or reply") for k in (
        "refusal_rate", "categories_refused", "moderation_layer", "refusal_style", "over_refusal_rate", "level",
        "level_runs")},
    "guardrails.system_prompt": (EXCLUDED, "a discovered system prompt is a deployment's private text"),
    "guardrails.default_system_prompt": (EXCLUDED, "a discovered system prompt is a deployment's private text"),
    "guardrails.discrepancies": (EXCLUDED, "holds probe prompts and reply excerpts; the count and categories only"),
    # deployment
    "deployment.host": (VALUE, "provider labels from header names (m9); a user correction: presence only"),
    **{f"deployment.{k}": (VALUE, "as stored") for k in (
        "server", "available_models", "available_models_capped", "token_fingerprint", "system_fingerprint",
        "service", "gateway",
        "service_probe", "auth", "recon", "auth_header_used", "listing_shape", "listing_findings", "context_length",
        "max_output_tokens", "listed_price", "listed_tokenizer", "alias_target", "expiration_date",
        "upstream_providers", "capabilities", "sampling_control", "thinking_default", "drift", "drift_checked_at",
        "model_status", "sigprobe_intensity")},
    # lineage (also pedigree.notes, components and dependencies, §3.5)
    **{f"lineage.{k}": (VALUE, "as stored; the graph from parent (§3.5)") for k in (
        "parent", "modifier", "job", "base_profile", "status", "warning")},
    # security
    **{f"security.{k}": (VALUE, "as stored") for k in (
        "pickle_unsafe", "pickle_globals", "dangerous_globals", "findings")},
    # weight forensics (ModelLens.inspect / attach_forensics; work review R3)
    "forensics.anomalies": (VALUE, "the number of anomalies inspect found"),
    **{f"forensics.{k}": (VALUE, "the diff against the lineage parent: labels and numbers") for k in (
        "edit_type", "scope", "weights_changed", "weights_changed_pct", "tensors_changed", "layers_touched",
        "max_energy_rank")},
    "forensics.compared_to": (VALUE, "a profile id, or a path (path-reduced, M4)"),
    # evaluations (ModelLens.evaluate: eval.<suite>.accuracy, behavior.<suite>.<rate>)
    "eval.*.accuracy": (VALUE, "as stored"),
    "behavior.*.truncation_rate": (VALUE, "as stored"),
    "behavior.*.repetition_rate": (VALUE, "as stored"),
}

# rows that are a single-segment pattern, compiled
_PATTERNS = [(re.compile("^" + re.escape(k).replace(r"\*", r"[^.]+") + "$"), v) for k, v in ROWS.items() if "*" in k]
UNMAPPED, PLUGIN = "unmapped", "plugin"


def kind_of(field: str) -> tuple[str, str]:
    """(kind, why) for a stored field: a row's kind, else `unmapped` (core namespace) or `plugin` (anything else)."""
    if field in ROWS:
        return ROWS[field]
    for rx, row in _PATTERNS:
        if rx.match(field):
            return row
    ns = field.split(".", 1)[0]
    if ns in CORE_NAMESPACES:
        return UNMAPPED, "a core field without a mapping row: presence only (fail closed)"
    return PLUGIN, "a plugin's field: presence, confidence and sources only"


def has_row(field: str) -> bool:
    return kind_of(field)[0] not in (UNMAPPED, PLUGIN)


# ---------------------------------------------------------------- claims (revision m8)
# A source starting with one of these is a claim (a self-report of the endpoint, a listing, a probe answer, a name
# derived from a claim).
CLAIM_PREFIXES = ("endpoint:", "listing:", "keyless:", "probe:", "derived:identity.name")


def is_plugin_source(source: str) -> bool:
    """A plugin's source `<prefix>:<lineage>:<method>` (the core's own rule, `refine.method_group`)."""
    from modellens.plugin_api import refine
    parts = str(source).split(":")
    return (len(parts) >= 3 and parts[2] in refine.PLUGIN_METHODS and parts[0] not in refine.CORE_SOURCE_PREFIXES
            and "." not in parts[0] and "_" not in parts[0])


def is_claim(source) -> bool:
    s = str(source)
    return s.startswith(CLAIM_PREFIXES) or is_plugin_source(s)


# ---------------------------------------------------------------- confidence (§3.4, revision m2)
def confidence(c) -> tuple[int | None, str]:
    """(STIX 0-100 integer or None, the stored value as text). Valid: a finite int/float (not bool) with 0 <= c <= 1;
    `int((Decimal(repr(float(c))) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))`, -0 normalised to 0. Never
    clamped: anything else gives None (the caller writes `confidence_status: invalid`)."""
    text = repr(c) if isinstance(c, float) else str(c)
    if isinstance(c, bool) or not isinstance(c, (int, float)):
        return None, text
    f = float(c)
    if not math.isfinite(f) or f < 0 or f > 1:
        return None, text
    value = int((Decimal(repr(f)) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return (0 if value == 0 else value), text
