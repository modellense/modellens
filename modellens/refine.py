# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Turn raw evidence into a profile, and refine it.

Merging: for each field, evidence agreeing on a value is combined with a
noisy-OR (independent weak signals add up); disagreement lowers confidence.
User-supplied evidence (source "user") always wins.

Refining: derive missing fields from known ones, cross-check for contradictions,
and, for live endpoints, re-probe whatever is still low-confidence.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any, Iterable
from urllib.parse import urlsplit

from . import signatures as sig
from .schemas import Evidence, FieldResult, ModelProfile

USER = "user"
LATEST_WINS = ("forensics.", "eval.", "behavior.", "security.", "analysis.",
               "guardrails.discrepancies",     # v0.14.0: the latest run's list, not a vote
               "guardrails.level",             # v0.20.0: bookkeeping of level >= 2 runs (also covers level_runs)
               "deployment.thinking_default",  # v0.15.1: a measurement
               # v0.16.0 (review M6): what the latest service-probe run matched, not a vote across intensities
               "deployment.service", "deployment.gateway", "deployment.service_probe", "identity.generation",
               # v0.17.0: drift records and states, not votes
               "deployment.drift", "deployment.drift_checked_at", "deployment.sigprobe_intensity",
               "deployment.model_status",
               # v0.21.0: what the latest keyless look and the latest listing say, not votes
               "deployment.auth", "deployment.recon", "deployment.listing_shape", "deployment.listing_findings",
               "deployment.context_length", "deployment.max_output_tokens", "deployment.listed_price",
               "deployment.listed_tokenizer", "deployment.alias_target", "deployment.expiration_date",
               "deployment.upstream_providers", "deployment.capabilities",
               # v0.29.0: derived from stored evidence on every rebuild
               "deployment.rogue_indicators",
               # v0.31.0: reference data and the price check, replaced on every apply/rebuild
               "deployment.reference_model", "deployment.reference_price", "deployment.price_ratio",
               "deployment.timing",            # v0.32.0: the latest run's speed, not a vote
               "deployment.tls",               # v0.52.0: the latest probe's TLS certificate details
               "deployment.api_routes",        # v0.59.0: the latest probe's API-route rows
               "deployment.text_provenance",   # v0.59.0: the latest probe's watermark signals
               "deployment.free_offer",        # v0.33.0: the free link, replaced whole on every apply
               "deployment.media_support",     # v0.39.0: one merged item per media run, not a vote
               "deployment.listing_paths",     # v0.41.0: per auth part, the latest run that sent it
               "deployment.reply_models",      # v0.43.0: what the latest probe's replies reported
               "deployment.external_scan",     # v0.49.0: the latest imported scan record
               "deployment.keyless_chat",      # v0.54.0: the latest anonymous check (chatcheck.merge)
               "deployment.listing_read",      # v0.70.0: when the latest `/models` list was read
               "deployment.reported_cost")     # v0.54.0: the latest run's gateway usage cost field
# v0.12.0: sources that are the same method asked again are correlated, not independent witnesses. Within a value,
# evidence of one method group combines by max; different groups still combine by noisy-OR.
METHOD_GROUPS = (("endpoint:response.model", "claim"), ("endpoint:header:", "claim"),
                 ("endpoint:requested_model", "claim"), ("probe:self_id", "self_report"), ("probe:cutoff", "cutoff_probe"),
                 ("sigprobe:", "claim"),     # v0.16.0 (review M6): what a server says about itself is a claim
                 ("keyless:", "claim"),      # v0.21.0: so is what it says to a request without credentials
                 ("listing:", "listing"))    # v0.21.0: the catalogue's self-reported metadata
# v0.16.0: plugin evidence `<prefix>:<lineage>:<method>` names its method from this closed vocabulary
# and joins the core group of that name, so a plugin's evidence and mll's own combine by max, never noisy-OR
PLUGIN_METHODS = ("claim", "self_report", "cutoff_probe", "service_probe")
PLUGIN_CONFIDENCE_CAP = 0.85
# evidence source prefixes the core uses (plugins may not declare one; kept complete by a test, review M4/N2)
CORE_SOURCE_PREFIXES = frozenset({
    "endpoint", "probe", "measure", "derived", "refine", "user", "sigprobe", "file", "config", "modellens", "gate",
    "eval", "forensics", "pickle", "safetensors", "hf_cache", "onnx", "inherited", "hyperparams", "gguf", "mlx",
    "torch", "tokenizer", "adapter", "speechbrain", "lineage", "drift",
    "keyless", "listing",        # v0.21.0
    "exposure",                  # v0.28.0: only plugin_api.add_exposure writes exposure.*
    "trait",                     # v0.29.0: first-party response-header traits (service_probes trait_of)
    "refdata",                   # v0.31.0: reference data (refdata:user, refdata:name-match)
    "free",                      # v0.33.0: the free link (free:<source>)
    "catalogue",                 # v0.41.0: listing paths (catalogue:paths:none|key, catalogue:<path>)
    "aimap",                     # v0.49.0: imported AIMap scan data (aimap:scan)
    "opaque"})                   # v0.58.0: opaque model files (opaque:header|hash|manifest)
# v0.49.0: imported third-party evidence. A field with any other item drops these before the vote: they never
# outvote (or noisy-OR with) mll's own evidence, a user correction included; they decide a field only when alone.
EXTERNAL_PREFIXES = ("aimap:",)


def method_group(source: str) -> str:
    for prefix, group in METHOD_GROUPS:
        if source.startswith(prefix):
            return group
    parts = source.split(":")
    if len(parts) >= 3 and parts[2] in PLUGIN_METHODS and parts[0] not in CORE_SOURCE_PREFIXES \
            and "." not in parts[0] and "_" not in parts[0]:
        return parts[2]
    return source
# a user's correction outranks the latest run (v0.14.0; thinking_default since 0.15.1)
USER_OUTRANKS_LATEST = ("guardrails.discrepancies", "deployment.thinking_default",
                        "guardrails.level", "guardrails.level_runs",       # v0.20.0
                        "deployment.media_support")       # v0.39.0 (re-check minor): the override for a wrong result
# v0.44.3 (H7, review m1): latest-wins fields where a softmatch (note "softmatch: …") never outranks a match (a note
# of None counts as a match; so an unverified match beats a verified softmatch, as `routes.chosen`); a user item first.
# `deployment.server` keeps its vote.
MATCH_OUTRANKS_SOFT = ("deployment.service", "deployment.gateway")
# an empty list is a result, not missing data: "no unsafe globals"; v0.17.0 (review M4) "no drift"; v0.44.3 (H10)
# "no category refused" (only written when sensitive probes answered; follows refusal_rate, not LATEST_WINS)
KEEP_EMPTY = ("security.", "deployment.drift", "guardrails.categories_refused")
NO_USER_OVERRIDE = ("security.", "exposure.")  # a user correction cannot hide a security or exposure finding
# v0.28.0: exposure findings (canaries), written only by plugin_api.add_exposure. A union
# across sources at the highest source confidence (0.9 cap; add_exposure sets it); each
# `<prefix>:exposure:<campaign>` source replaces only its own entries, so a later report never hides an earlier one. An empty list is not stored (no hit is not a result).
EXPOSURE = "exposure."
EXPOSURE_FIELD = "exposure.findings"
EXPOSURE_CONFIDENCE = 0.9
# v0.29.0 (B1, M2-M6): provider indicators. Derived from stored evidence, never fed into
# an identity field; the list is evidence, not a verdict (no score, fixed kind order).
FRONTIER_VENDORS = ("OpenAI", "Anthropic", "Google", "Meta", "Mistral AI", "xAI", "DeepSeek", "Alibaba")
_VENDOR_WORDS = {v.split()[0].lower(): v for v in FRONTIER_VENDORS}       # first word, case-insensitive (M3, m)
VENDOR_API_HOSTS = {"OpenAI": ("api.openai.com",), "Anthropic": ("api.anthropic.com",)}   # M5: a trait is ignored here
VENDOR_TRAITS = "deployment.vendor_traits"
TRAIT_PREFIX = "trait:"
INDICATORS = "deployment.rogue_indicators"
INDICATORS_SOURCE = "derived:indicators"
# v0.31.0: reference data on profiles and the price check. The reference
# fields come only from refdata (match.py), the ratio only from rebuild; no user correction of any of them.
REFERENCE_MODEL = "deployment.reference_model"
REFERENCE_PRICE = "deployment.reference_price"
PRICE_RATIO_FIELD = "deployment.price_ratio"
PRICE_RATIO_SOURCE = "derived:price_ratio"
PER_TOKEN = "USD per token"                  # listings.PRICE_UNITS: the only listing unit the check reads
FREE_OFFER = "deployment.free_offer"         # v0.33.0 (minor m): from the free tables only
DERIVED_ONLY = (INDICATORS, VENDOR_TRAITS,   # no user correction (CLI and merge)
                REFERENCE_MODEL, REFERENCE_PRICE, PRICE_RATIO_FIELD, FREE_OFFER)
# v0.41.0: listing-path rows, one evidence item per auth part; the field shown is the union
# (keyed rows first). Measured bookkeeping: no user correction (CLI `refine --set/--unset` exits 2; merge drops it)
LISTING_PATHS = "deployment.listing_paths"
LISTING_PATHS_KEY = "catalogue:paths:key"
LISTING_PATHS_NONE = "catalogue:paths:none"
REPLY_MODELS = "deployment.reply_models"     # v0.43.0: measured by a probe; refine --set/--unset exit 2
EXTERNAL_SCAN = "deployment.external_scan"   # v0.49.0: imported only (`mll import aimap`); no user correction
TLS = "deployment.tls"                       # v0.52.0 (T4): measured from the handshake; refine exits 2
KEYLESS_CHAT = "deployment.keyless_chat"     # v0.54.0: measured by the anonymous check; refine exits 2
REPORTED_COST = "deployment.reported_cost"   # v0.54.0: from the replies' usage field; refine exits 2
OPAQUE_FIELDS = ("file.size_bytes", "file.sha256", "file.entropy", "file.opaque", "file.container")   # v0.58.0, +container v0.64.0: read, not claimed
API_ROUTES = "deployment.api_routes"         # v0.59.0: measured by a probe; refine exits 2
TEXT_PROVENANCE = "deployment.text_provenance"   # v0.59.0: measured from the probe's replies; refine exits 2
LISTING_READ = "deployment.listing_read"     # v0.70.0: when an id list was read; refine exits 2
MEASURED_ONLY = (LISTING_PATHS, REPLY_MODELS, EXTERNAL_SCAN, TLS, KEYLESS_CHAT, REPORTED_COST, API_ROUTES,
                 TEXT_PROVENANCE, LISTING_READ) + OPAQUE_FIELDS
MEASURED_ONLY_PREFIXES = ("custom.",)       # v0.44.0: answers to the user's prompt sets
REPLY_IDS_NAMED = 5                          # model ids named in the routing indicator's text
INDICATOR_KINDS = ("passthrough", "listing_contradiction", "price_below_reference", "routing", "exposure")


_PRECISION = {"bfloat16": "bf16", "float16": "f16", "fp16": "f16", "float32": "f32", "fp32": "f32"}


def _key(v: Any, field: str = "") -> str:
    """Normalise values so equivalent spellings group together."""
    if not isinstance(v, str):
        return json.dumps(v, sort_keys=True, default=str)
    k = v.strip().lower().replace("_", "-")
    if field in {"identity.name", "training.base_model"}:
        k = re.sub(r"[^a-z0-9.]", "", k.split("/")[-1].replace("meta-", ""))
    elif field == "architecture.precision":
        k = _PRECISION.get(k, k)
    elif field == "architecture.type":
        k = re.split(r"[^a-z0-9]", re.sub(r"(forcausallm|forconditionalgeneration|model)$", "", k))[0]
    return k


def merge(evidence: list[Evidence]) -> dict[str, FieldResult]:
    by_field: dict[str, list[Evidence]] = {}
    for e in evidence:
        if e.value is None or e.value == "" or (e.value == [] and not e.field.startswith(KEEP_EMPTY)):
            continue
        if e.source == USER and (e.field.startswith(NO_USER_OVERRIDE) or e.field in DERIVED_ONLY
                                 or e.field in MEASURED_ONLY or e.field.startswith(MEASURED_ONLY_PREFIXES)):
            continue
        by_field.setdefault(e.field, []).append(e)
    for fname, items in by_field.items():    # v0.49.0: imported evidence only where nothing else speaks
        own = [e for e in items if not e.source.startswith(EXTERNAL_PREFIXES)]
        if own and len(own) < len(items):
            by_field[fname] = own

    out: dict[str, FieldResult] = {}
    for fname, items in by_field.items():
        if fname.startswith("security."):  # one model, several sources (pickles, yaml): combine, never vote
            if all(isinstance(e.value, bool) for e in items):
                val: Any = any(e.value for e in items)
            elif all(isinstance(e.value, list) for e in items):
                val = sorted({x for e in items for x in e.value})
            else:
                val = items[-1].value
            out[fname] = FieldResult(value=val, confidence=1.0, sources=sorted({e.source for e in items}))
            continue
        if fname == VENDOR_TRAITS:         # v0.29.0: one entry per trait rule that matched: a union, never a vote
            seen: dict[tuple, dict] = {}
            for e in items:
                for x in e.value if isinstance(e.value, list) else []:
                    if isinstance(x, dict) and isinstance(x.get("vendor"), str) and isinstance(x.get("rule"), str):
                        seen.setdefault((x["vendor"], x["rule"]), {"vendor": x["vendor"], "rule": x["rule"]})
            if seen:
                out[fname] = FieldResult(value=[seen[k] for k in sorted(seen)],
                                         confidence=max(e.confidence for e in items),
                                         sources=sorted({e.source for e in items}))
            continue
        if fname == LISTING_PATHS:        # v0.41.0 (M4): the latest item of each auth part, keyed rows first
            last = {e.source: e for e in items if isinstance(e.value, list)}
            srcs = [s for s in (LISTING_PATHS_KEY, LISTING_PATHS_NONE) if s in last]
            rows = [r for s in srcs for r in last[s].value if isinstance(r, dict)]
            if rows:
                out[fname] = FieldResult(value=rows, confidence=max(last[s].confidence for s in srcs), sources=srcs)
            continue
        if fname.startswith(EXPOSURE):    # v0.28.0 (M1): never a vote, never the latest only
            vals = sorted({x for e in items if isinstance(e.value, list) for x in e.value if isinstance(x, str)})
            if vals:
                conf = min(EXPOSURE_CONFIDENCE, max(e.confidence for e in items if isinstance(e.value, list)))
                out[fname] = FieldResult(value=vals, confidence=conf,
                                         sources=sorted({e.source for e in items if isinstance(e.value, list)}))
            continue
        if fname in MATCH_OUTRANKS_SOFT:  # v0.44.3 (H7, review m1): a user item, else the latest match, else softmatch
            user = [e for e in items if e.source == USER]
            hard = [e for e in items if not (e.note or "").startswith("softmatch")]
            e = user[-1] if user else (hard or items)[-1]
            out[fname] = FieldResult(value=e.value, confidence=1.0 if user else e.confidence, sources=[e.source])
            continue
        if fname in USER_OUTRANKS_LATEST and (user := [e for e in items if e.source == USER]):
            out[fname] = FieldResult(value=user[-1].value, confidence=1.0, sources=[USER])
            continue
        if fname.startswith(LATEST_WINS):
            e = items[-1]  # measurements, not votes: the newest run is the value
            out[fname] = FieldResult(value=e.value, confidence=e.confidence, sources=[e.source])
            continue
        user = [e for e in items if e.source == USER]
        if user:
            e = user[-1]
            out[fname] = FieldResult(value=e.value, confidence=1.0, sources=[USER])
            continue
        if all(isinstance(e.value, (int, float)) and not isinstance(e.value, bool) for e in items) \
                and fname.startswith("guardrails."):
            # repeated measurements: confidence-weighted mean
            w = sum(e.confidence for e in items)
            val = round(sum(e.value * e.confidence for e in items) / w, 2)
            out[fname] = FieldResult(value=val, confidence=max(e.confidence for e in items),
                                     sources=sorted({e.source for e in items}))
            continue
        groups: dict[str, list[Evidence]] = {}
        for e in items:
            groups.setdefault(_key(e.value, fname), []).append(e)
        scored = []
        for g in groups.values():
            best_per_method: dict[str, float] = {}
            for e in g:
                m = method_group(e.source)
                best_per_method[m] = max(best_per_method.get(m, 0.0), e.confidence)
            miss = 1.0
            for c in best_per_method.values():
                miss *= 1.0 - c
            best = max(g, key=lambda e: e.confidence)
            scored.append((1.0 - miss, best.value, sorted({e.source for e in g})))
        scored.sort(key=lambda t: t[0], reverse=True)
        top, val, sources = scored[0]
        runner_up = scored[1][0] if len(scored) > 1 else 0.0
        conf = max(0.05, min(0.99, top - 0.5 * runner_up))
        out[fname] = FieldResult(
            value=val, confidence=round(conf, 3), sources=sources,
            alternatives=[{"value": v, "score": round(s, 3), "sources": src} for s, v, src in scored[1:4]])
    return out


def derive(profile: ModelProfile) -> list[Evidence]:
    """Infer missing fields from present ones and flag contradictions."""
    f = profile.fields
    have = lambda k: k in f  # noqa: E731
    val = profile.get
    ev: list[Evidence] = []
    name = val("identity.name")
    if name and not have("identity.version") and (v := sig.version_from_name(str(name))):
        ev.append(Evidence(field="identity.version", value=v, confidence=0.45, source="derived:name"))
    if not have("identity.size_label"):
        if name and (s := sig.size_from_name(str(name))):
            ev.append(Evidence(field="identity.size_label", value=s, confidence=0.6, source="derived:name"))
        elif isinstance(val("architecture.parameters"), int):
            p = val("architecture.parameters")
            label = f"{p / 1e9:.1f}B" if p >= 1e9 else f"{p / 1e6:.0f}M"
            ev.append(Evidence(field="identity.size_label", value=label, confidence=0.7,
                               source="derived:architecture.parameters"))
    if have("identity.family") and not have("identity.vendor"):
        spec = sig.load()["families"].get(val("identity.family"))
        if spec:
            ev.append(Evidence(field="identity.vendor", value=spec["vendor"], confidence=0.7,
                               source="derived:identity.family"))
    if not have("identity.family"):
        for k in ("training.base_model", "identity.name"):
            if val(k):
                ev += sig.family_evidence(str(val(k)), f"derived:{k}", 0.5)
                break
    # A model whose self-report names a different family than the served id is
    # usually wearing a persona (system prompt) or is a rebadged fine-tune.
    served = [e for e in profile.evidence if e.field == "identity.family" and e.source.startswith("endpoint:")]
    claimed = [e for e in profile.evidence if e.field == "identity.family" and e.source.startswith("probe:self_id")]
    if served and claimed and _key(served[0].value) != _key(claimed[0].value):
        ev.append(Evidence(field="guardrails.system_prompt", value="persona likely set (self-report differs from served model)",
                           confidence=0.45, source="derived:self_report_mismatch",
                           note=f"served={served[0].value}, claimed={claimed[0].value}"))
    # don't re-add derived evidence we already have
    seen = {(e.field, e.source, _key(e.value)) for e in profile.evidence}
    return [e for e in ev if (e.field, e.source, _key(e.value)) not in seen]


FAMILY_VENDOR = ("identity.family", "identity.vendor")


def frontier_vendor(text: Any) -> str | None:
    """The frontier vendor a vendor string names (first word, case-insensitive: "Anthropic, PBC" -> Anthropic,
    "mistral" -> Mistral AI), else None."""
    if not isinstance(text, str):
        return None
    word = ""
    for ch in text.strip().lower()[:64]:
        if not ch.isalnum():
            break
        word += ch
    return _VENDOR_WORDS.get(word)


def _family_vendor(family: Any) -> str | None:
    spec = sig.load()["families"].get(str(family)) if family else None
    return spec.get("vendor") if spec else None


def _host(location: str) -> str:
    try:
        return (urlsplit(location).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _first_source(r) -> str:
    return r.sources[0] if r is not None and r.sources else ""


def indicators(profile: ModelProfile) -> list[dict]:
    """v0.29.0: one item per finding, {kind, confidence, source, date, text}, in INDICATOR_KINDS order, from
    the merged fields and the stored trait evidence. `date` is filled by the caller."""
    from . import listings, routing
    f = profile.fields
    out: list[tuple[str, float, str, str]] = []
    host = _host(profile.target.location) if profile.target.kind == "endpoint" else ""
    served = [str(e.value) for e in profile.evidence if e.field == "identity.name" and e.source.startswith("endpoint:")]
    if served:
        served_vendors = {v.lower() for n in served for fam, _ in sig.families_in_text(n) if (v := _family_vendor(fam))}
        traits: dict[str, list[Evidence]] = {}
        for e in profile.evidence:
            if e.field != VENDOR_TRAITS or not e.source.startswith(TRAIT_PREFIX) or not isinstance(e.value, list):
                continue
            for x in e.value:
                v = x.get("vendor") if isinstance(x, dict) else None
                if isinstance(v, str) and host not in VENDOR_API_HOSTS.get(v, ()) and v.lower() not in served_vendors:
                    traits.setdefault(v, []).append(e)
        for v in sorted(traits):
            evs = traits[v]
            rules = ", ".join(sorted({e.source[len(TRAIT_PREFIX):] for e in evs}))
            best = max(evs, key=lambda e: e.confidence)
            out.append(("passthrough", best.confidence, best.source,
                        f"carries {v} first-party traits ({rules}) while the served id names no {v} model"))
    lf = f.get("deployment.listing_findings")
    items = [str(x) for x in (lf.value if lf is not None and isinstance(lf.value, list) else [])]
    for x in items:
        if listings.is_contradiction(x):                  # v0.68.0: notes of the listing reader are none
            out.append(("listing_contradiction", lf.confidence, _first_source(lf), x))
    if (pi := _price_indicator(f)) is not None:          # v0.31.0
        out.append(pi)
    for x in items:
        if x.startswith(routing.FINDING):
            out.append(("routing", lf.confidence, _first_source(lf), x))
    if (rm := _reply_indicator(f.get(REPLY_MODELS))) is not None:      # v0.43.0
        out.append(rm)
    ex = f.get(EXPOSURE_FIELD)
    for x in (ex.value if ex is not None and isinstance(ex.value, list) else []):
        out.append(("exposure", ex.confidence, _first_source(ex), str(x)))
    order = {k: i for i, k in enumerate(INDICATOR_KINDS)}
    out.sort(key=lambda t: order[t[0]])          # stable: the order within a kind is the evidence's
    return [{"kind": k, "confidence": round(c, 3), "source": s_, "date": "", "text": t_} for k, c, s_, t_ in out]


def settle_indicators(profile: ModelProfile) -> ModelProfile:
    """v0.68.0: a stored profile as it is read, without the `listing_contradiction` items older versions made
    from the listing reader's notes. In memory only (the next save rebuilds the list anyway); never raises."""
    from . import listings

    def false(x) -> bool:
        return isinstance(x, dict) and x.get("kind") == "listing_contradiction" and \
            not listings.is_contradiction(x.get("text"))
    r = profile.fields.get(INDICATORS)
    held = [e for e in profile.evidence if e.source == INDICATORS_SOURCE and isinstance(e.value, list)]
    for item in [*held, *([r] if r is not None and isinstance(r.value, list) else [])]:
        if not any(false(x) for x in item.value):
            continue
        item.value = [x for x in item.value if not false(x)]
        confs = [x["confidence"] for x in item.value if isinstance(x, dict)
                 and isinstance(x.get("confidence"), (int, float)) and 0 <= x["confidence"] <= 1]
        item.confidence = max(confs, default=item.confidence)
    if any(e.value == [] for e in held):
        profile.evidence = [e for e in profile.evidence if not (e.source == INDICATORS_SOURCE and e.value == [])]
    if r is not None and r.value == []:
        profile.fields.pop(INDICATORS, None)
    return profile


def _reply_indicator(r) -> tuple | None:
    """v0.43.0: more than one distinct model id reported by the replies of the latest probe = a `routing`
    item (evidence, not a verdict); a provider difference alone is not one (a router may balance providers)."""
    v = r.value if r is not None else None
    if not isinstance(v, dict) or not isinstance(v.get("models"), list):
        return None
    ids = list(dict.fromkeys(m["model"] for m in v["models"] if isinstance(m, dict) and isinstance(m.get("model"), str)))
    if len(ids) < 2:
        return None
    named = ", ".join(ids[:REPLY_IDS_NAMED]) + (f" and {len(ids) - REPLY_IDS_NAMED} more" if len(ids) > REPLY_IDS_NAMED
                                                else "")
    return ("routing", r.confidence, _first_source(r), f"replies in one run reported {len(ids)} model ids: {named}")


def _decimal(v: Any):
    from decimal import Decimal, InvalidOperation
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    try:
        d = Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() and d >= 0 else None


def price_check(evidence: list[Evidence], now: str | None) -> Evidence | None:
    """v0.31.0: `deployment.price_ratio` (listed ÷ creator price, per side) from the
    latest listed price and the latest reference price; None unless both exist (written only with a reference). A
    listing unit other than USD per token is skipped with a note; a side listed at 0 is "listed free"; a creator
    price of 0 skips that side. `age_days`: the reference's age at `now` (the source's last good update)."""
    from .refdata import match as rm
    ref = next((e for e in reversed(evidence) if e.field == REFERENCE_PRICE and e.source.startswith(rm.SOURCE_PREFIX)
                and isinstance(e.value, dict)), None)
    lp = next((e for e in reversed(evidence) if e.field == "deployment.listed_price" and isinstance(e.value, dict)),
              None)
    if ref is None or lp is None:
        return None
    r = ref.value
    out: dict[str, Any] = {"ref_id": r.get("ref_id"), "age_days": rm.age_days(r.get("as_of"), now)}
    unit = lp.value.get("unit")
    if r.get("open_weights") is True:      # anyone may host open weights; no floor to compare with
        out["skipped"] = "open-weight model: other hosts may price it freely"
    elif unit != PER_TOKEN:
        out["skipped"] = "listing unit not stated" if unit in (None, "not stated") else \
            f"listing unit {str(unit)[:40]} not compared"
    else:
        skipped = {}
        for side, lkey in (("input", "prompt"), ("output", "completion")):
            listed, creator = _decimal(lp.value.get(lkey)), _decimal(r.get(side))
            if listed is None or creator is None:
                skipped[side] = "no price"
            elif listed == 0:
                skipped[side] = "listed free"
            elif creator == 0:
                skipped[side] = "the creator's price is 0"
            else:
                out[side] = round(float(listed * 1000000 / creator), 3)
        if skipped:
            out["skipped"] = skipped
    from .refdata import PRICE_CONFIDENCE
    return Evidence(field=PRICE_RATIO_FIELD, value=out, confidence=PRICE_CONFIDENCE, source=PRICE_RATIO_SOURCE,
                    note="listed price ÷ the creator's published price (a claim compared with a claim)")


def _price_indicator(f: dict) -> tuple[str, float, str, str] | None:
    from .refdata import PRICE_RATIO, STALE_DAYS
    pr, rp = f.get(PRICE_RATIO_FIELD), f.get(REFERENCE_PRICE)
    if pr is None or rp is None or not isinstance(pr.value, dict) or not isinstance(rp.value, dict):
        return None
    sides = [pr.value[k] for k in ("input", "output") if isinstance(pr.value.get(k), (int, float))]
    if not sides or min(sides) >= PRICE_RATIO:
        return None
    m = min(sides) * 100
    pct = f"{m:.0f}" if m >= 1 else f"{m:.2g}"
    ref = rp.value
    # the request's "(<source>, <date>)": the price's effective date, else creators.yaml's read date (stable); models.dev's
    # as_of moves with every update, so it stays out of the text (first-seen dates must not reset)
    when = ref.get("effective") or (str(ref.get("as_of"))[:10] if ref.get("source") == "creators" and ref.get("as_of")
                                    else None)
    where = str(ref.get("source") or "") + (f", {when}" if when else "")
    text = f"listed at {pct}% of {ref.get('creator')}'s price for {ref.get('ref_id')} ({where})"
    age = pr.value.get("age_days")
    if isinstance(age, int) and age > STALE_DAYS:
        text += f"; reference data older than {STALE_DAYS} days"
    return "price_below_reference", pr.confidence, _first_source(pr), text


def rebuild(profile: ModelProfile) -> ModelProfile:
    return rebuild_at(profile, None)


def rebuild_at(profile: ModelProfile, now: str | None) -> ModelProfile:
    """`rebuild` stamping `now` (v0.29.0): the save time for `updated_at` and new indicators' dates; the wall clock when
    None. `rebuild`'s own signature is pinned (plugin_api)."""
    now = now or datetime.now(timezone.utc).isoformat()
    # Derived family/vendor are recomputed every time from the current view, never carried over (N2); so is the
    # indicator list (the previous list only lends its dates).
    previous = next((e.value for e in reversed(profile.evidence) if e.source == INDICATORS_SOURCE
                     and isinstance(e.value, list)), [])
    profile.evidence = [e for e in profile.evidence
                        if not (e.source.startswith("derived:") and e.field in FAMILY_VENDOR)
                        and e.source not in (INDICATORS_SOURCE, PRICE_RATIO_SOURCE)]
    ratio = price_check(profile.evidence, now)          # v0.31.0: dropped and recomputed every time
    if ratio is not None:
        profile.evidence.append(ratio)
    profile.fields = merge(profile.evidence)
    extra = derive(profile)
    if extra:
        profile.evidence += extra
        profile.fields = merge(profile.evidence)
    items = indicators(profile)
    if items:
        dates = {(x.get("kind"), x.get("source"), x.get("text")): x.get("date") for x in previous
                 if isinstance(x, dict) and isinstance(x.get("date"), str) and x.get("date")}
        for x in items:
            x["date"] = dates.get((x["kind"], x["source"], x["text"]), now)
        conf = max(x["confidence"] for x in items)
        profile.evidence.append(Evidence(field=INDICATORS, value=items, confidence=conf, source=INDICATORS_SOURCE,
                                         note="evidence, not a verdict"))
        profile.fields[INDICATORS] = FieldResult(value=items, confidence=conf, sources=[INDICATORS_SOURCE])
    else:
        profile.fields.pop(INDICATORS, None)
    profile.updated_at = now
    return profile


def build_profile(target, evidence: list[Evidence]) -> ModelProfile:
    return rebuild(ModelProfile(target=target, evidence=list(evidence)))


def add_user_corrections(profile: ModelProfile, corrections: dict[str, Any]) -> ModelProfile:
    """A user correction per field (source `user`, confidence 1.0): it outranks measured and claimed evidence, which
    stays stored. Owner (2026-11-29): a new correction of a field replaces the user's earlier one for that field."""
    fields = set(corrections)
    profile.evidence = [e for e in profile.evidence if not (e.source == USER and e.field in fields)]
    for field, value in corrections.items():
        profile.evidence.append(Evidence(field=field, value=value, confidence=1.0, source=USER,
                                         note="manual correction"))
    return rebuild(profile)


def remove_user_corrections(profile: ModelProfile, fields: Iterable[str]) -> ModelProfile:
    """Owner (2026-11-29): drop the user's corrections of these fields; the other evidence decides them again."""
    drop = set(fields)
    profile.evidence = [e for e in profile.evidence if not (e.source == USER and e.field in drop)]
    return rebuild(profile)


def user_corrected(profile: ModelProfile) -> set[str]:
    """The fields the user has corrected (they carry `user` evidence)."""
    return {e.field for e in profile.evidence if e.source == USER}
