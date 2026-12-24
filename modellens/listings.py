# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Listing metadata as evidence (v0.21.0).

A `GET /models` listing of a known shape carries self-reported metadata about the model under test: context, output
cap, listed tokenizer, cutoff, HF repo, alias, expiry, upstream providers, capabilities, listed price. Shapes are chosen
by a signature over the parsed JSON, never by host name. Only the entry of the model under test is read (no catalogue
content is stored); every value is checked, and anything else is dropped with a note. The listing is a claim: it sits
below measurement (confidence <= 0.6, the cutoff 0.5) and a contradiction with a measurement is a finding
(`deployment.listing_findings`), never an overwrite.

Numpy-free; linear in the size of the listing (no regex over listing text).
"""
from __future__ import annotations

import json
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from .detectors.endpoint import LISTING_ENTRY_PAST_CAP, LISTING_TOO_LARGE, escape_control, parse_cutoff
from .schemas import Evidence
from .secrets import scrub

CAP = 0.6                     # numbers and flags read verbatim from a listing
CUTOFF_CONF = 0.5             # owner checkpoint 3 (2026-11-21)
SHAPE_CONF = 0.9              # what we parsed, not what they claim
STRING_CHARS = 200
TOKENIZER_CHARS = 40
MAX_PROVIDERS = 32
INT_MAX = 2 ** 31
PRICE_MAX = Decimal(10) ** 6
FINDINGS_FIELD = "deployment.listing_findings"
FINDINGS_SOURCE = "listing:findings"
METADATA_SHAPES = ("openrouter", "hf-router", "deepinfra", "nvidia", "sambanova", "anthropic")
OPENAI_KEYS = {"id", "object", "created", "owned_by"}
MODALITIES = ("text", "image", "audio", "video", "file")
PRICE_UNITS = {"openrouter": "USD per token"}     # every other shape: "not stated"
_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                       "dec"), 1)}


# ---------------------------------------------------------------- shapes

def _is_bool(v: Any) -> bool:
    return isinstance(v, bool)


def _entry_ok(shape: str, e: Any) -> bool:
    if not isinstance(e, dict):
        return False
    if shape == "openrouter":
        return "canonical_slug" in e
    if shape == "hf-router":
        pv = e.get("providers")
        return isinstance(pv, list) and bool(pv) and all(isinstance(x, dict) and "provider" in x and "status" in x
                                                         for x in pv)
    if shape == "deepinfra":
        md = e.get("metadata")
        return (isinstance(md, dict) and any(k in md for k in ("context_length", "max_tokens", "pricing"))
                and ("root" in e or "parent" in e))
    if shape == "nvidia":           # all three, so another listing with context_window is not nvidia
        return ("context_window" in e and "model_type" in e
                and any(_is_bool(e.get(k)) for k in ("supports_tools", "supports_thinking", "supports_structured_output")))
    if shape == "sambanova":
        return "sn_metadata" in e
    if shape == "anthropic":
        return e.get("type") == "model" and "display_name" in e
    if shape == "openai":
        return "id" in e and set(e) <= OPENAI_KEYS
    return False


def _top_ok(shape: str, body: dict) -> bool:
    return shape != "openrouter" or {"data", "total_count"} <= set(body)


def _entries(body: Any) -> list | None:
    if isinstance(body, dict) and isinstance(body.get("data"), list) and body.get("_truncated") is not True:
        return body["data"]
    return None


def detect_shape(body: Any, model_entry: Any = None) -> tuple[str, str | None]:
    """(shape, note). A shape holds when its top-level part holds and at least half of the entries (and the entry of
    the model under test, when given) satisfy its entry part. A body satisfying two metadata shapes is `unknown`, noted."""
    entries = _entries(body)
    if not entries:
        return "unknown", None
    held = []
    for shape in (*METADATA_SHAPES, "openai"):
        if not _top_ok(shape, body):
            continue
        ok = sum(1 for e in entries if _entry_ok(shape, e))
        if 2 * ok >= len(entries) and (model_entry is None or _entry_ok(shape, model_entry)):
            held.append(shape)
    meta = [s for s in held if s != "openai"]
    if len(meta) > 1:
        return "unknown", f"listing matches two shapes ({', '.join(meta)}); read as unknown"
    if meta:
        return meta[0], None
    return ("openai", None) if held else ("unknown", None)


# ---------------------------------------------------------------- the model under test

def _ids(e: dict) -> str | None:
    return e.get("id") if isinstance(e.get("id"), str) else None


def find_entry(entries: list, model: str | None, served: str | None) -> tuple[dict | None, str | None]:
    """The entry whose `id` equals the requested model, else the served id (first exact match; then an OpenRouter
    `canonical_slug`). No fuzzy matching. An id listed twice with different metadata gives no entry and a finding."""
    for want in (model, served):
        if not want:
            continue
        for key in ("id", "canonical_slug"):
            hits = [e for e in entries if isinstance(e, dict) and e.get(key) == want]
            if not hits:
                continue
            first = hits[0]
            if any(_canon(h) != _canon(first) for h in hits[1:]):
                return None, f"{_text(want, None)} listed twice with different metadata; none taken"
            return first, None
    return None, None


def _canon(e: dict) -> str:
    try:
        return json.dumps(e, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return repr(e)


# ---------------------------------------------------------------- value checks

def _text(v: Any, key: str | None, limit: int = STRING_CHARS) -> str:
    """Scrub whole strings with the key in use, then escape, then cut (lesson 30)."""
    return escape_control(scrub(str(v), [key]))[:limit]


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= INT_MAX else None


def _date(v: Any) -> str | None:
    """`YYYY-MM-DD` or `YYYY-MM`, year 1990-2100, a real month (and day)."""
    if not isinstance(v, str) or len(v) not in (7, 10):
        return None
    try:
        if len(v) == 7:
            y, m = v.split("-")
            if len(y) != 4 or len(m) != 2 or not (y.isdigit() and m.isdigit()) or not 1 <= int(m) <= 12:
                return None
            year = int(y)
        else:
            year = datetime.strptime(v, "%Y-%m-%d").year
            if v != f"{year:04d}{v[4:]}":
                return None
    except ValueError:
        return None
    return v if 1990 <= year <= 2100 else None


def _price_value(v: Any) -> str | None:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        return None
    s = str(v).strip()
    if not s or len(s) > 40:
        return None
    try:
        d = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0 or d > PRICE_MAX:
        return None
    return s


def _path(e: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(e, dict):
            return None
        e = e.get(k)
    return e


# ---------------------------------------------------------------- fields per shape

def _read(shape: str, e: dict) -> dict[str, tuple[str, Any]]:
    """field -> (the listing's own key, the raw value) for one entry; checked afterwards."""
    out: dict[str, tuple[str, Any]] = {}

    def put(field: str, key: str, value: Any) -> None:
        if value is not None:
            out[field] = (key, value)
    caps: list[str] = []
    if shape == "openrouter":
        put("deployment.context_length", "context_length", e.get("context_length"))
        put("deployment.max_output_tokens", "top_provider.max_completion_tokens",
            _path(e, "top_provider", "max_completion_tokens"))
        put("deployment.listed_tokenizer", "architecture.tokenizer", _path(e, "architecture", "tokenizer"))
        put("training.knowledge_cutoff", "knowledge_cutoff", e.get("knowledge_cutoff"))
        put("identity.hf_repo", "hugging_face_id", e.get("hugging_face_id") or None)
        alias = e.get("alias_target")
        put("deployment.alias_target", "alias_target", alias.get("slug") if isinstance(alias, dict) else alias)
        put("deployment.expiration_date", "expiration_date", e.get("expiration_date"))
        pr = e.get("pricing")
        if isinstance(pr, dict):
            put("deployment.listed_price", "pricing", (pr.get("prompt"), pr.get("completion")))
        sp = e.get("supported_parameters")
        if isinstance(sp, list):
            caps += [c for p, c in (("tools", "tools"), ("reasoning", "thinking"),
                                    ("structured_outputs", "structured_output")) if p in sp]
        caps += _modalities(e.get("architecture"))
    elif shape == "hf-router":
        put("deployment.upstream_providers", "providers", e.get("providers"))
        caps += _modalities(e.get("architecture"))
    elif shape == "deepinfra":
        md = e.get("metadata") if isinstance(e.get("metadata"), dict) else {}
        put("deployment.context_length", "metadata.context_length", md.get("context_length"))
        put("deployment.max_output_tokens", "metadata.max_tokens", md.get("max_tokens"))
        pr = md.get("pricing")
        if isinstance(pr, dict):
            p = pr.get("prompt", pr.get("input_tokens"))
            c = pr.get("completion", pr.get("output_tokens"))
            put("deployment.listed_price", "metadata.pricing", (p, c))
    elif shape == "nvidia":
        put("deployment.context_length", "context_window", e.get("context_window"))
        caps += [c for k, c in (("supports_tools", "tools"), ("supports_thinking", "thinking"),
                                ("supports_structured_output", "structured_output")) if e.get(k) is True]
    elif shape == "sambanova":
        put("deployment.context_length", "context_length", e.get("context_length"))
        put("deployment.max_output_tokens", "max_completion_tokens", e.get("max_completion_tokens"))
        pr = e.get("pricing")
        if isinstance(pr, dict):
            put("deployment.listed_price", "pricing", (pr.get("prompt"), pr.get("completion")))
    elif shape == "anthropic":      # display_name has no field; only the token limits
        put("deployment.context_length", "max_input_tokens", e.get("max_input_tokens"))
        put("deployment.max_output_tokens", "max_tokens", e.get("max_tokens"))
    if caps:
        out["deployment.capabilities"] = ("capabilities", caps)
    return out


def _modalities(arch: Any) -> list[str]:
    out = []
    if isinstance(arch, dict):
        for side in ("input", "output"):
            vals = arch.get(f"{side}_modalities")
            if isinstance(vals, list):
                out += [f"{side}:{m}" for m in vals if isinstance(m, str) and m in MODALITIES]
    return out


def _providers(raw: Any, key: str | None, notes: list[str]) -> list[dict] | None:
    if not isinstance(raw, list):
        return None
    rows = []
    for p in raw:
        if not isinstance(p, dict) or not isinstance(p.get("provider"), str):
            continue
        row: dict[str, Any] = {"provider": _text(p["provider"], key, 60)}
        if isinstance(p.get("status"), str):
            row["status"] = _text(p["status"], key, 40)
        if (n := _int(p.get("context_length"))) is not None:
            row["context_length"] = n
        for flag in ("supports_tools", "supports_structured_output"):
            if isinstance(p.get(flag), bool):
                row[flag] = p[flag]
        rows.append(row)          # never pricing, latency, throughput or uptime
    rows.sort(key=lambda r: r["provider"])
    if len(rows) > MAX_PROVIDERS:
        notes.append(f"{len(rows)} providers listed; the first {MAX_PROVIDERS} by name kept")
        rows = rows[:MAX_PROVIDERS]
    return rows or None


def _checked(shape: str, field: str, lkey: str, raw: Any, model_id: str | None, key: str | None,
             notes: list[str]) -> Any:
    def drop(why: str) -> None:
        notes.append(f"dropped {lkey}: {why}")
    if field in ("deployment.context_length", "deployment.max_output_tokens"):
        v = _int(raw)
        return v if v is not None else drop("not an integer 1-2^31")
    if field in ("training.knowledge_cutoff", "deployment.expiration_date"):
        v = _date(raw)
        return v if v is not None else drop("not a date YYYY-MM(-DD) in 1990-2100")
    if field == "identity.hf_repo":
        import re
        ok = isinstance(raw, str) and re.fullmatch(r"[A-Za-z0-9._-]{1,96}/[A-Za-z0-9._-]{1,96}", raw)
        return raw if ok else drop("not an org/name repo id")
    if field == "deployment.listed_tokenizer":
        if not isinstance(raw, str) or not raw.strip():
            return drop("not a name")
        v = _text(raw, key, 10 * TOKENIZER_CHARS)
        return v if len(v) <= TOKENIZER_CHARS else drop(f"longer than {TOKENIZER_CHARS} characters")
    if field == "deployment.alias_target":
        if not isinstance(raw, str) or not raw.strip() or raw == model_id:
            return None                                   # an alias to itself says nothing (never followed)
        return _text(raw, key)
    if field == "deployment.listed_price":
        p, c = (_price_value(x) for x in raw)
        if p is None or c is None:
            return drop("price not a finite non-negative decimal of at most 1e6") if raw != (None, None) else None
        return {"prompt": _text(p, key, 40), "completion": _text(c, key, 40),
                "unit": PRICE_UNITS.get(shape, "not stated")}
    if field == "deployment.upstream_providers":
        return _providers(raw, key, notes)
    if field == "deployment.capabilities":
        return sorted(set(raw)) or None
    return None


def evidence(body: Any, model: str | None, served: str | None, key: str | None,
             copy_differs: bool = False) -> list[Evidence]:
    """Evidence from a parsed listing: `deployment.listing_shape` for the metadata shapes, the fields of the model
    under test's entry (source `listing:<shape>`), and `deployment.listing_findings` for what was dropped. A plain
    OpenAI or unknown listing gives nothing (the 0.20.0 profile)."""
    entries = _entries(body)
    if entries is None:
        return []
    notes: list[str] = []
    entry, dup = find_entry(entries, model, served)
    if entry is not None and copy_differs and not dup:      # a later page listed it again, differently
        dup = f"{_text(_ids(entry) or model, key)} listed twice with different metadata; none taken"
        entry = None
    if dup:
        notes.append(dup)
    shape, note = detect_shape(body, entry)
    if note:
        notes.append(note)
    out: list[Evidence] = []
    src = f"listing:{shape}"
    if shape in METADATA_SHAPES:
        out.append(Evidence(field="deployment.listing_shape", value=shape, confidence=SHAPE_CONF, source=src,
                            note="the listing's shape as parsed (self-reported metadata below measurement)"))
        if entry is not None:
            mid = _ids(entry)
            for field, (lkey, raw) in _read(shape, entry).items():
                v = _checked(shape, field, lkey, raw, mid, key, notes)
                if v is None:
                    continue
                conf = CUTOFF_CONF if field == "training.knowledge_cutoff" else CAP
                out.append(Evidence(field=field, value=v, confidence=conf, source=src,
                                    note="listed by the endpoint (self-reported)"))
    if notes:
        out.append(findings_evidence(notes))
    return out


def findings_evidence(items: list[str]) -> Evidence:
    return Evidence(field=FINDINGS_FIELD, value=list(dict.fromkeys(items)), confidence=0.9, source=FINDINGS_SOURCE,
                    note="what the listing says against a measurement, and what was dropped from it")


# ---------------------------------------------------------------- contradictions

def _latest(ev: list[Evidence], field: str, prefix: str) -> Evidence | None:
    return next((e for e in reversed(ev) if e.field == field and e.source.startswith(prefix)), None)


def _year_month(v: Any) -> tuple[int, int | None] | None:
    """(year, month or None) of a listed or self-reported cutoff."""
    if not isinstance(v, str):
        return None
    s = v.strip()
    if len(s) >= 7 and s[:4].isdigit() and s[4] == "-" and s[5:7].isdigit():
        return int(s[:4]), int(s[5:7])
    parts = s.replace(".", " ").split()
    if len(parts) == 2 and parts[1].isdigit() and parts[0][:3].lower() in _MONTHS:
        return int(parts[1]), _MONTHS[parts[0][:3].lower()]
    if len(s) == 4 and s.isdigit():
        return int(s), None
    return None


def contradictions(ev: list[Evidence], today: date | None = None) -> list[str]:
    """Findings from the listing's claims against this run's measurements: listed vs self-reported cutoff
    (`probe:cutoff*`), alias target vs served id, and a past expiration date. Never changes either side."""
    out: list[str] = []
    lc = _latest(ev, "training.knowledge_cutoff", "listing:")
    sc = _latest(ev, "training.knowledge_cutoff", "probe:cutoff")
    if lc is not None and sc is not None:
        a, b = _year_month(lc.value), _year_month(parse_cutoff(str(sc.value)) or "")
        if a and b and (a[0] != b[0] or (a[1] is not None and b[1] is not None and a[1] != b[1])):
            out.append(f"listed cutoff {lc.value}; self-reported {escape_control(str(sc.value))[:40]}")
    al = _latest(ev, "deployment.alias_target", "listing:")
    served = _latest(ev, "identity.name", "endpoint:response.model")
    if al is not None and served is not None and str(al.value) != str(served.value):
        out.append(f"listing aliases the id to {al.value}; the API served {escape_control(str(served.value))[:STRING_CHARS]}")
    ex = _latest(ev, "deployment.expiration_date", "listing:")
    if ex is not None and expired(ex.value, today):
        out.append(f"listing says expired on {ex.value}")
    return out


# v0.68.0: the finding texts that say something against a measurement, or the listing against itself; every
# other text (what the reader dropped, cut or could not read) is a note. By the texts `contradictions`, `find_entry` and
# `evidence` write; "listed twice" starts with the API's own id, so it is known by its ending
CONTRADICTION_STARTS = ("listed tokenizer ", "listed cutoff ", "listing aliases the id to ", "listing says expired on ")
CONTRADICTION_END = " listed twice with different metadata; none taken"


def is_contradiction(text: Any) -> bool:
    return isinstance(text, str) and (text.startswith(CONTRADICTION_STARTS) or (
        text.endswith(CONTRADICTION_END) and not text.startswith("dropped ")))


def expired(value: Any, today: date | None = None) -> bool:
    d = _date(value)
    if d is None:
        return False
    today = today or datetime.now(timezone.utc).date()
    y, m = int(d[:4]), int(d[5:7])
    day = int(d[8:10]) if len(d) == 10 else 28
    return date(y, m, day) < today


def with_findings(ev: list[Evidence]) -> list[Evidence]:
    """`ev` with one `deployment.listing_findings` item: what the listing parse dropped plus the contradictions."""
    have = [x for e in ev if e.field == FINDINGS_FIELD and isinstance(e.value, list) for x in e.value]
    items = have + contradictions(ev)
    rest = [e for e in ev if e.field != FINDINGS_FIELD]
    return rest + [findings_evidence(items)] if items else rest


# ---------------------------------------------------------------- the stored entry (v0.70.0)

# every field `_read` can take from the entry of the model under test, and every listing key it names in a "dropped" note
ENTRY_FIELDS = ("deployment.context_length", "deployment.max_output_tokens", "deployment.listed_tokenizer",
                "training.knowledge_cutoff", "identity.hf_repo", "deployment.alias_target", "deployment.expiration_date",
                "deployment.listed_price", "deployment.capabilities", "deployment.upstream_providers")
ENTRY_KEYS = {
    "deployment.context_length": ("context_length", "metadata.context_length", "context_window", "max_input_tokens"),
    "deployment.max_output_tokens": ("top_provider.max_completion_tokens", "metadata.max_tokens", "max_completion_tokens",
                                     "max_tokens"),
    "deployment.listed_tokenizer": ("architecture.tokenizer",),
    "training.knowledge_cutoff": ("knowledge_cutoff",),
    "identity.hf_repo": ("hugging_face_id",),
    "deployment.expiration_date": ("expiration_date",),
    "deployment.listed_price": ("pricing", "metadata.pricing"),
}
SHAPE_FIELD = "deployment.listing_shape"
READ_FIELD = "deployment.listing_read"
MODELS_SOURCES = ("endpoint:GET /models", "keyless:GET /models")


def entry_items(ev: list[Evidence]) -> list[Evidence]:
    """The items read from the model's own listing entry; empty when no entry was read (the shape and the data policy
    are stored without one)."""
    return [e for e in ev if e.source.startswith("listing:") and e.field in ENTRY_FIELDS]


def _findings(ev: list[Evidence]) -> list[str]:
    return [x for e in ev if e.field == FINDINGS_FIELD and isinstance(e.value, list) for x in e.value
            if isinstance(x, str)]


def dropped_fields(ev: list[Evidence]) -> set[str]:
    """The entry fields whose listed value the reader refused ("dropped <key>: ..."): unknown, not "(none)"."""
    texts = _findings(ev)
    return {f for f, ks in ENTRY_KEYS.items() if any(t.startswith(f"dropped {k}: ") for t in texts for k in ks)}


def is_entry_note(text: str) -> bool:
    """A note of `evidence` about the entry or the shape (never the data policy's, the generation's or a finding)."""
    return text in (LISTING_TOO_LARGE, LISTING_ENTRY_PAST_CAP) or text.startswith("listing matches two shapes (") or " providers listed; the first " in text or any(
        text.startswith(f"dropped {k}: ") for ks in ENTRY_KEYS.values() for k in ks)


def refresh(old: list[Evidence], new: list[Evidence]) -> list[Evidence]:
    """`old` (a stored profile's evidence) with the listing entry of this run (`new`) in place of the stored one. The data
    policy and every other finding stay; the contradictions are computed again over the result; a user's correction
    stays last (latest wins). Without an entry in `new`: `old` as it is."""
    fresh = entry_items(new)
    if not fresh:
        return old
    fresh = [e for e in new if e.source.startswith("listing:") and e.field == SHAPE_FIELD] + fresh
    gone = {id(e) for e in entry_items(old)}
    user = [e for e in old if e.source == "user" and e.field in (*ENTRY_FIELDS, FINDINGS_FIELD)]
    rest = [e for e in old if id(e) not in gone and e not in user and e.field != FINDINGS_FIELD
            and not (e.source.startswith("listing:") and e.field == SHAPE_FIELD)]
    merged = rest + fresh + user
    items = [t for t in _findings([e for e in old if e.source != "user"]) if not is_contradiction(t) and not is_entry_note(t)]
    items += [t for t in _findings(new) if not is_contradiction(t)]
    items += contradictions(merged)
    return rest + fresh + ([findings_evidence(items)] if items else []) + user


def names_model(ev: list[Evidence], model: str | None) -> bool | None:
    """Whether a `/models` id list in `ev` names the model; None without a list, or when only a cut one lacks it."""
    lists = [e for e in ev if e.field == "deployment.available_models" and e.source in MODELS_SOURCES
             and isinstance(e.value, list) and e.value]
    if any(model in e.value for e in lists):
        return True
    cut = any(e.field == "deployment.available_models_capped" and e.source in MODELS_SOURCES for e in ev)
    return None if cut or not lists else False


def without_entry(ev: list[Evidence]) -> list[Evidence]:
    """`ev` without the listing entry it holds: the entry of another model (`drift.own_entry`)."""
    rest = [e for e in ev if not (e.source.startswith("listing:") and e.field in ENTRY_FIELDS)
            and e.field != FINDINGS_FIELD]
    items = [t for t in _findings(ev) if not is_contradiction(t) and not is_entry_note(t)] + contradictions(rest)
    return rest + [findings_evidence(items)] if items else rest


def read_time(ev: list[Evidence], at: str) -> list[Evidence]:
    """W1: when this run read each `/models` id list it stores, under the list's own source, so every rule that keeps
    or replaces the list by source moves its time with it (`updated_at` also moves on saves that read no list)."""
    srcs = [s for s in MODELS_SOURCES if any(e.field == "deployment.available_models" and e.source == s and e.value
                                             for e in ev)]
    return [Evidence(field=READ_FIELD, value=at, confidence=0.9, source=s) for s in srcs]


# ---------------------------------------------------------------- data policy (v0.27.0)

POLICY_FIELD = "deployment.data_policy"
MAX_POLICY_ROWS = 64
MAX_DATACENTERS = 32


def data_policy(replies: dict[str, tuple[int | None, Any]], model: str | None, key: str | None,
                upstream: list[str] | None = None) -> list[Evidence]:
    """`deployment.data_policy` for the model under test from OpenRouter's free GETs (source `listing:openrouter`,
    confidence CAP), and `deployment.listing_findings` for what was dropped. Only what is listed: ZDR eligibility and
    safety retention (`zdr_list`), the serving endpoints (`model_endpoints`: provider, quantization, status) and, for the
    providers among those (and `upstream`), whether a privacy policy link is listed, headquarters and datacenters
    (`providers_list`). Never a guessed training use, retention period or logging. Names: `routing.clean_name` (M6)."""
    from .routing import clean_name, clean_short
    notes: list[str] = []
    out: dict[str, Any] = {}
    st, body = replies.get("zdr_list", (None, None))
    if st == 200 and isinstance(body, dict) and isinstance(body.get("data"), list):
        rows = []
        for e in body["data"]:
            if not isinstance(e, dict) or e.get("model_id") != model or model is None:
                continue
            name = clean_name(e.get("provider_name"), key, "zdr provider_name", notes)
            if name is None:
                continue
            sr = e.get("safety_retention")
            row: dict[str, Any] = {"provider": name}
            if isinstance(sr, bool):
                row["safety_retention"] = sr
            else:
                notes.append("dropped zdr safety_retention: not true or false")
            if row not in rows:
                rows.append(row)
        if len(rows) > MAX_POLICY_ROWS:
            notes.append(f"{len(rows)} ZDR endpoints listed; the first {MAX_POLICY_ROWS} kept")
        out["zdr_endpoints"] = rows[:MAX_POLICY_ROWS]
    st, body = replies.get("model_endpoints", (None, None))
    data = body.get("data") if isinstance(body, dict) else None
    if st == 200 and isinstance(data, dict) and isinstance(data.get("endpoints"), list) and data.get("id") in (model,
                                                                                                             None):
        rows = []
        for e in data["endpoints"]:
            if not isinstance(e, dict):
                continue
            name = clean_name(e.get("provider_name"), key, "endpoints provider_name", notes)
            if name is None:
                continue
            row = {"provider": name}
            for k in ("quantization", "status"):
                if e.get(k) is not None:
                    v = clean_short(e[k], key, f"endpoints {k}", notes)
                    if v is not None:
                        row[k] = v
            rows.append(row)
        out["endpoints"] = rows[:MAX_POLICY_ROWS]
    st, body = replies.get("providers_list", (None, None))
    if st == 200 and isinstance(body, dict) and isinstance(body.get("data"), list):
        wanted = {_n(r["provider"]) for part in ("zdr_endpoints", "endpoints") for r in out.get(part) or []}
        wanted |= {_n(u) for u in upstream or []}
        provs: dict[str, dict] = {}
        for e in body["data"][:4096]:
            if not isinstance(e, dict) or "name" not in e:
                continue
            raw = e.get("name")
            if isinstance(raw, str) and _n(raw) not in wanted:
                continue                                  # no catalogue content: only providers serving this model
            name = clean_name(raw, key, "providers name", notes)
            if name is None or _n(name) not in wanted:
                continue
            row: dict[str, Any] = {"privacy_policy_url": isinstance(e.get("privacy_policy_url"), str)
                                   and bool(e["privacy_policy_url"].strip())}
            if e.get("headquarters") is not None:
                hq = clean_short(e["headquarters"], key, "providers headquarters", notes)
                if hq is not None:
                    row["headquarters"] = hq
            dcs = e.get("datacenters")
            if isinstance(dcs, list):
                kept = [d for d in (clean_short(x, key, "providers datacenters", notes) for x in dcs[:MAX_DATACENTERS])
                        if d is not None]
                row["datacenters"] = kept
            provs[name] = row
        out["providers"] = provs
    ev: list[Evidence] = []
    if out:
        ev.append(Evidence(field=POLICY_FIELD, value=out, confidence=CAP, source="listing:openrouter",
                           note="listed by the router (self-reported; training use, retention period and logging are "
                                "not published)"))
    if notes:
        ev.append(findings_evidence(notes))
    return ev


def _n(name: Any) -> str:
    from .routing import norm
    return norm(name)
