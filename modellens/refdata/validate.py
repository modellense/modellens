# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Validation of reference data (v0.31.0, and the recorded shape).

Two readers turn a source's document into rows: `creators_rows` (mll's own creators.yaml, strict: any problem is an
error) and `modelsdev_rows` (models.dev's `api.json`, untrusted: a wrong structure skips the source whole, a bad row
is dropped with a note). `check_rows` is the core's own validator, run on every source's rows after its loader
(built-in or plugin), so no loader can bypass it: ids, cleaned names, dates, prices and the unit check.

Every regex here runs over text from a third party: each is a bounded character class (linear), covered by
tests/test_regex_sweep.py.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from typing import Any

PRICE_MIN = 0.001             # USD per 1M tokens: a non-zero price below this is a per-token figure (owner-approved)
PRICE_MAX = 1000.0            # USD per 1M tokens (owner-approved)
BAD_SHARE = 0.05              # more than this share of price rows failing: a systematic change, the source is skipped
SYSTEMATIC = (0.5, 2.0)       # median ratio of new prices to accepted ones must fall inside
NAME_CHARS = 128
FAMILY_CHARS = 64
NOTE_CHARS = 200
KEPT_NOTES = 10               # the first notes kept in `source.last_note`
MAX_MODELS = 50_000           # sanity caps on one source (the recorded body has 10,049 models)
MAX_PRICES = 100_000
MAX_ALIASES = 200_000
MAX_SPEEDS = 50_000           # 0.31.1: speed rows and facts of one source (display only)
MAX_FACTS = 200_000
TOKENS_PER_S_MAX = 100_000.0  # 0.31.1: speed ranges
TTFT_MAX = 3600.0
STATISTICS = ("mean", "median")
VERSION_CHARS = 32
FACT_KEY_RE = re.compile(r"[a-z0-9_]{1,64}")
ID_RE = re.compile(r"[A-Za-z0-9._:/@+-]{1,128}")
DATE_RE = re.compile(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?")
_SEP = re.compile(r"[._:\s]+")
UNIT = "USD per 1M tokens"
# 0.54.0: the input/output kinds kept from a source's modalities; any other value is dropped and
# counted (never stored raw)
MODALITY_KINDS = ("text", "image", "audio", "video", "pdf")
MODALITY_SIDES = ("input", "output")
MAX_MODALITIES = 200_000
MODALITY_VALUES = 16          # values read per model and side (more = dropped and counted)


class SourceSkipped(Exception):
    """The source's document is skipped whole (wrong structure, too many bad rows, a systematic change)."""


class CreatorsFileError(Exception):
    """creators.yaml does not validate (mll's own file: a test catches it before a release)."""


@dataclass
class RefRows:
    """v0.31.0 (plugin_api 2 addition): what a reference source's `load(raw)` returns. Plain dicts, validated by the core
    after `load` (unknown keys ignored):
      models:  {ref_id, creator, name, family, release_date, knowledge_cutoff, open_weights}
      aliases: {ref_id, alias, kind}     kind "own" (the creator's own ids), "name" (a display name) or "seller"
                                         (other sellers' ids); matching tries them in that order
      prices:  {ref_id, seller, input, output, cache_read, cache_write, effective, valid_from, valid_to, source_url,
                retrieved_at}            USD per 1M tokens; `seller` = the creator (vendor id) for a creator price
      speeds:  {ref_id, statistic, tokens_per_s, ttft_s, as_of}   core 0.31.1: statistic "mean" or "median",
                                         tokens/s 0-100000, time to first token 0-3600 s (either may be None, not both)
      facts:   {ref_id, key, value, version}   core 0.31.1: key [a-z0-9_]{1,64}, value a finite number, version a
                                         number or short text (kept as text)
      modalities: {ref_id, side, kind}  core 0.54.0: side "input" or "output", kind one of MODALITY_KINDS; any other
                                         row is dropped and counted (`modalities_dropped`, a note), never stored
    `ref_id` is `vendor/model`. Speeds and facts are display only (`refdata show`): never profile evidence, the
    snapshot, an export or a bundle, whatever the source declares."""
    models: list = field(default_factory=list)
    aliases: list = field(default_factory=list)
    prices: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    speeds: list = field(default_factory=list)
    facts: list = field(default_factory=list)
    modalities: list = field(default_factory=list)    # 0.54.0
    modalities_dropped: int = 0                       # 0.54.0: values a reader or check_rows left out


def norm(s: Any) -> str:
    """Plan: lowercase; drop one leading `vendor/` segment; runs of `.`, `_`, `:` and white space become `-`; `-`
    stripped at both ends."""
    if not isinstance(s, str):
        return ""
    t = s.strip().lower()
    if "/" in t:
        t = t.split("/", 1)[1]
    return _SEP.sub("-", t).strip("-")


def vendor_of(ref_id: str) -> str:
    return ref_id.split("/", 1)[0] if "/" in ref_id else ""


def ok_id(v: Any) -> bool:
    return isinstance(v, str) and ID_RE.fullmatch(v) is not None


def ok_ref_id(v: Any) -> bool:
    return ok_id(v) and v.count("/") >= 1 and not v.startswith("/") and not v.endswith("/")


def clean(v: Any, limit: int = NAME_CHARS) -> str | None:
    """Scrub whole, NFC, escape control characters, cut."""
    if not isinstance(v, str):
        return None
    from ..detectors.endpoint import escape_control
    from ..secrets import scrub
    t = escape_control(unicodedata.normalize("NFC", scrub(v)))
    return t[:limit] or None


def ok_date(v: Any) -> str | None:
    """YYYY-MM or YYYY-MM-DD in 1990-2100, else None."""
    if not isinstance(v, str) or len(v) > 10 or DATE_RE.fullmatch(v) is None:
        return None
    y, m = int(v[:4]), int(v[5:7])
    try:
        date(y, m, int(v[8:10]) if len(v) == 10 else 1)
    except ValueError:
        return None
    return v if 1990 <= y <= 2100 else None


def _number(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    return f if math.isfinite(f) else None


def price_problem(v: Any, *, optional: bool = False) -> str | None:
    """None when `v` is a valid price (USD per 1M); else why not. The unit check: a non-zero value below PRICE_MIN is a
    per-token figure, above PRICE_MAX another unit."""
    if v is None and optional:
        return None
    f = _number(v)
    if f is None:
        return "not a finite number"
    if f < 0:
        return "negative"
    if f > PRICE_MAX:
        return f"above {PRICE_MAX:g} USD per 1M tokens (another unit?)"
    if 0 < f < PRICE_MIN:
        return f"below {PRICE_MIN:g} USD per 1M tokens (a per-token figure?)"
    return None


# ---------------------------------------------------------------- the core's validator (every source)
def check_rows(rows: Any, source: str) -> RefRows:
    """The core's validation of a loader's rows. Raises SourceSkipped when the rows are not a RefRows, exceed the caps,
    or more than BAD_SHARE of the price rows fail; otherwise returns the valid rows with notes for what was dropped."""
    if not isinstance(rows, RefRows) or not all(isinstance(x, list) for x in (rows.models, rows.aliases, rows.prices,
                                                                               rows.speeds, rows.facts,
                                                                               rows.modalities)):
        raise SourceSkipped(f"{source}: load() did not return RefRows")
    if len(rows.models) > MAX_MODELS or len(rows.prices) > MAX_PRICES or len(rows.aliases) > MAX_ALIASES \
            or len(rows.speeds) > MAX_SPEEDS or len(rows.facts) > MAX_FACTS or len(rows.modalities) > MAX_MODALITIES:
        raise SourceSkipped(f"{source}: more rows than mll reads from one source")
    notes = [str(n)[:NOTE_CHARS] for n in rows.notes if isinstance(n, str)]
    out = RefRows(notes=notes)
    seen = set()
    for r in rows.models:
        if not isinstance(r, dict) or not ok_ref_id(r.get("ref_id")):
            notes.append("model row dropped: invalid ref_id")
            continue
        if r["ref_id"] in seen:
            continue
        seen.add(r["ref_id"])
        ow = r.get("open_weights")
        out.models.append({"ref_id": r["ref_id"], "creator": clean(r.get("creator"), FAMILY_CHARS)
                           or vendor_of(r["ref_id"]), "name": clean(r.get("name")),
                           "family": clean(r.get("family"), FAMILY_CHARS), "release_date": ok_date(r.get("release_date")),
                           "knowledge_cutoff": ok_date(r.get("knowledge_cutoff")),
                           "open_weights": ow if isinstance(ow, bool) else None})
    akeys = set()
    for a in rows.aliases:
        if not isinstance(a, dict) or a.get("ref_id") not in seen:
            continue
        al = clean(a.get("alias"))
        n = norm(al)
        kind = a.get("kind") if a.get("kind") in ("name", "seller") else "own"
        if not al or not n or (a["ref_id"], n, kind) in akeys:
            continue
        akeys.add((a["ref_id"], n, kind))
        out.aliases.append({"ref_id": a["ref_id"], "alias": al, "norm": n, "kind": kind})
    bad = 0
    pkeys = set()
    for p in rows.prices:
        why = None
        if not isinstance(p, dict) or p.get("ref_id") not in seen:
            why = "unknown ref_id"
        elif not ok_id(p.get("seller")) or "/" in p["seller"]:
            why = "invalid seller"
        else:
            for k, opt in (("input", False), ("output", False), ("cache_read", True), ("cache_write", True)):
                if (w := price_problem(p.get(k), optional=opt)) is not None:
                    why = f"{k} {w}"
                    break
        if why is None:
            vf, vt = p.get("valid_from"), p.get("valid_to")
            if (vf is not None and ok_date(vf) is None) or (vt is not None and ok_date(vt) is None):
                why = "invalid validity date"
            url = p.get("source_url")
            if url is not None and (not isinstance(url, str) or not url.startswith("https://") or len(url) > 300):
                why = "source_url not an https URL"
        if why is not None:
            bad += 1
            rid = p.get("ref_id") if isinstance(p, dict) and ok_id(p.get("ref_id")) else "?"
            notes.append(f"price row {rid} dropped: {why}")
            continue
        key = (p["ref_id"], p["seller"], p.get("valid_from") or "")
        if key in pkeys:
            continue
        pkeys.add(key)
        out.prices.append({"ref_id": p["ref_id"], "seller": p["seller"],
                           **{k: (None if p.get(k) is None else float(p[k]))
                              for k in ("input", "output", "cache_read", "cache_write")},
                           "effective": clean(p.get("effective"), NOTE_CHARS), "valid_from": p.get("valid_from"),
                           "valid_to": p.get("valid_to"), "source_url": p.get("source_url"),
                           "retrieved_at": ok_date(p.get("retrieved_at")) if p.get("retrieved_at") else None})
    out.speeds, out.facts = _check_speeds(rows.speeds, seen, notes), _check_facts(rows.facts, seen, notes)
    out.modalities, out.modalities_dropped = _check_modalities(rows, seen, notes)
    total = len(rows.prices)
    if total and bad / total > BAD_SHARE:
        raise SourceSkipped(f"{source}: {bad} of {total} price rows failed validation (more than {BAD_SHARE:.0%}: "
                            f"a unit or format change?); first: {next((n for n in notes if n.startswith('price row')), '')}")
    return out


def _in_range(v: Any, hi: float) -> tuple[bool, float | None]:
    """(valid, value): None is valid (not stated); otherwise a finite number in [0, hi]."""
    if v is None:
        return True, None
    f = _number(v)
    return (f is not None and 0 <= f <= hi), f


def _check_speeds(speeds: list, seen: set, notes: list) -> list[dict]:
    """0.31.1: speed rows (display only); a bad row is dropped with a note (never counted toward BAD_SHARE)."""
    out, keys = [], set()
    for r in speeds:
        why = None
        if not isinstance(r, dict) or r.get("ref_id") not in seen:
            why = "unknown ref_id"
        elif r.get("statistic") not in STATISTICS:
            why = "statistic must be mean or median"
        else:
            ok_t, tps = _in_range(r.get("tokens_per_s"), TOKENS_PER_S_MAX)
            ok_f, ttft = _in_range(r.get("ttft_s"), TTFT_MAX)
            if not ok_t:
                why = f"tokens_per_s not a number in 0-{TOKENS_PER_S_MAX:g}"
            elif not ok_f:
                why = f"ttft_s not a number in 0-{TTFT_MAX:g} s"
            elif tps is None and ttft is None:
                why = "neither tokens_per_s nor ttft_s"
        if why is not None:
            rid = r.get("ref_id") if isinstance(r, dict) and ok_id(r.get("ref_id")) else "?"
            notes.append(f"speed row {rid} dropped: {why}")
            continue
        key = (r["ref_id"], r["statistic"])
        if key in keys:
            continue
        keys.add(key)
        out.append({"ref_id": r["ref_id"], "statistic": r["statistic"], "tokens_per_s": tps, "ttft_s": ttft,
                    "as_of": ok_date(r.get("as_of"))})
    return out


def _version(v: Any) -> tuple[bool, str | None]:
    if v is None:
        return True, None
    if isinstance(v, bool):
        return False, None
    if isinstance(v, int):
        return True, str(v)
    if isinstance(v, float):
        return (math.isfinite(v), repr(v) if math.isfinite(v) else None)
    t = clean(v, VERSION_CHARS)
    return (t is not None), t


def _check_facts(facts: list, seen: set, notes: list) -> list[dict]:
    """0.31.1: facts (display only): {ref_id, key, value, version}; a bad row is dropped with a note."""
    out, keys = [], set()
    for r in facts:
        why = None
        if not isinstance(r, dict) or r.get("ref_id") not in seen:
            why = "unknown ref_id"
        elif not isinstance(r.get("key"), str) or FACT_KEY_RE.fullmatch(r["key"]) is None:
            why = "key must be [a-z0-9_]{1,64}"
        elif _number(r.get("value")) is None:
            why = "value not a finite number"
        elif not _version(r.get("version"))[0]:
            why = "version not a number or short text"
        if why is not None:
            rid = r.get("ref_id") if isinstance(r, dict) and ok_id(r.get("ref_id")) else "?"
            notes.append(f"fact row {rid} dropped: {why}")
            continue
        key = (r["ref_id"], r["key"])
        if key in keys:
            continue
        keys.add(key)
        out.append({"ref_id": r["ref_id"], "key": r["key"], "value": _number(r["value"]),
                    "version": _version(r.get("version"))[1]})
    return out


def _check_modalities(rows: RefRows, seen: set, notes: list) -> tuple[list[dict], int]:
    """0.54.0: modality rows in the allow-list; every other row is dropped and counted (one note),
    the value itself never kept."""
    dropped = rows.modalities_dropped if type(rows.modalities_dropped) is int and rows.modalities_dropped > 0 else 0
    out, keys = [], set()
    for r in rows.modalities:
        if not isinstance(r, dict) or r.get("ref_id") not in seen or r.get("side") not in MODALITY_SIDES \
                or not isinstance(r.get("kind"), str) or r["kind"] not in MODALITY_KINDS:
            dropped += 1
            continue
        key = (r["ref_id"], r["side"], r["kind"])
        if key in keys:
            continue
        keys.add(key)
        out.append({"ref_id": r["ref_id"], "side": r["side"], "kind": r["kind"]})
    if dropped:
        notes.append(f"{dropped} modality value(s) dropped (only {', '.join(MODALITY_KINDS)} are kept)")
    return out, dropped


def median(xs: list[float]) -> float | None:
    s = sorted(xs)
    if not s:
        return None
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2


def ratios(new: list[dict], old: dict[tuple, dict]) -> list[float]:
    """new/old for input and output of every price whose key (ref_id, seller, valid_from) is in `old` (zeros skipped)."""
    out = []
    for p in new:
        o = old.get((p["ref_id"], p["seller"], p.get("valid_from") or ""))
        if o is None:
            continue
        for k in ("input", "output"):
            a, b = p.get(k), o.get(k)
            if a and b:
                out.append(a / b)
    return out


VANISH_MIN = 10          # 0.43.7 (F1): below this many stored rows a source may shrink freely


def vanish_problem(before: int, kept: int, noun: str, store: str) -> str | None:
    """0.43.7 (F1, backlog 29/33): why a read that would drop most stored rows is skipped, or None. A source holding at
    least VANISH_MIN rows is skipped when the read keeps fewer than half of them."""
    if before >= VANISH_MIN and kept * 2 < before:
        return (f"{before - kept} of {before} stored {noun} would go (fewer than half kept): source skipped (move {store} "
                "aside to start again)")
    return None


def systematic_problem(new: list[dict], previous: dict[tuple, dict], creators: dict[tuple, dict]) -> tuple[str | None,
                                                                                                         str | None]:
    """Revision M5: (why the source is skipped, or None; a note when nothing overlapped)."""
    lo, hi = SYSTEMATIC
    for label, ref in (("its previous accepted prices", previous), ("creators.yaml", creators)):
        m = median(ratios(new, ref))
        if m is not None and not lo <= m <= hi:
            return (f"median ratio {m:.3g} of the new prices to {label} is outside [{lo:g}, {hi:g}] (a unit change?); "
                    "source skipped"), None
    if not ratios(new, previous) and not ratios(new, creators):
        return None, "no price to compare with (first import or no shared models): accepted without the median check"
    return None, None


# ---------------------------------------------------------------- creators.yaml (mll's own file)
CREATOR_PRICE_KEYS = {"input", "output", "cache_read", "cache_write", "from", "to", "note", "url", "read"}


def effective_text(p: dict) -> str | None:
    parts = []
    if p.get("from"):
        parts.append(f"from {p['from']}")
    if p.get("to"):
        parts.append(f"to {p['to']}")
    if p.get("note"):
        parts.append(str(p["note"]))
    return "; ".join(parts) or None


def creators_rows(doc: Any) -> RefRows:
    """creators.yaml as rows; any problem raises CreatorsFileError (never a silent drop: it is mll's own file)."""
    if not isinstance(doc, dict) or not isinstance(doc.get("models"), list):
        raise CreatorsFileError("creators.yaml: a top-level `models` list is required")
    out = RefRows()
    ids = set()
    for i, m in enumerate(doc["models"]):
        where = f"creators.yaml models[{i}]"
        if not isinstance(m, dict) or set(m) - {"ref_id", "aliases", "prices"}:
            raise CreatorsFileError(f"{where}: keys ref_id, aliases, prices only")
        rid = m.get("ref_id")
        if not ok_ref_id(rid) or rid.count("/") != 1:
            raise CreatorsFileError(f"{where}: invalid ref_id {rid!r}")
        if rid in ids:
            raise CreatorsFileError(f"{where}: duplicate ref_id {rid}")
        ids.add(rid)
        aliases = m.get("aliases") or []
        if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
            raise CreatorsFileError(f"{where}: aliases must be a list of names")
        prices = m.get("prices")
        if not isinstance(prices, list) or not prices:
            raise CreatorsFileError(f"{where}: at least one price")
        out.models.append({"ref_id": rid, "creator": vendor_of(rid), "name": aliases[0] if aliases else None,
                           "family": None, "release_date": None, "knowledge_cutoff": None, "open_weights": None})
        out.aliases += [{"ref_id": rid, "alias": a, "kind": "own"} for a in aliases]
        froms = set()
        for j, p in enumerate(prices):
            pw = f"{where}.prices[{j}]"
            if not isinstance(p, dict) or set(p) - CREATOR_PRICE_KEYS:
                raise CreatorsFileError(f"{pw}: keys {', '.join(sorted(CREATOR_PRICE_KEYS))} only")
            for k, opt in (("input", False), ("output", False), ("cache_read", True), ("cache_write", True)):
                if (w := price_problem(p.get(k), optional=opt)) is not None:
                    raise CreatorsFileError(f"{pw}: {k} {w}")
            url = p.get("url")
            if not isinstance(url, str) or not url.startswith("https://"):
                raise CreatorsFileError(f"{pw}: url must be the creator's https pricing page")
            read = p.get("read")
            if not isinstance(read, str) or ok_date(read) is None or len(read) != 10:
                raise CreatorsFileError(f"{pw}: read must be the YYYY-MM-DD the page was read")
            for k in ("from", "to"):
                if p.get(k) is not None and (not isinstance(p[k], str) or ok_date(p[k]) is None or len(p[k]) != 10):
                    raise CreatorsFileError(f"{pw}: {k} must be YYYY-MM-DD")
            if p.get("from") and p.get("to") and p["from"] > p["to"]:
                raise CreatorsFileError(f"{pw}: from after to")
            if (p.get("from") or "") in froms:
                raise CreatorsFileError(f"{pw}: two prices with the same start")
            froms.add(p.get("from") or "")
            if p.get("note") is not None and not isinstance(p["note"], str):
                raise CreatorsFileError(f"{pw}: note must be text")
            out.prices.append({"ref_id": rid, "seller": vendor_of(rid), "input": float(p["input"]),
                               "output": float(p["output"]),
                               "cache_read": None if p.get("cache_read") is None else float(p["cache_read"]),
                               "cache_write": None if p.get("cache_write") is None else float(p["cache_write"]),
                               "effective": effective_text(p), "valid_from": p.get("from"), "valid_to": p.get("to"),
                               "source_url": url, "retrieved_at": read})
    return out


def creator_keys(rows: RefRows) -> dict[tuple[str, str], str]:
    """(vendor, norm(id or alias)) -> ref_id for creators.yaml's rows (the ids models.dev rows are re-homed to)."""
    out: dict[tuple[str, str], str] = {}
    for m in rows.models:
        out[(vendor_of(m["ref_id"]), norm(m["ref_id"]))] = m["ref_id"]
    for a in rows.aliases:
        out.setdefault((vendor_of(a["ref_id"]), norm(a["alias"])), a["ref_id"])
    return out


# ---------------------------------------------------------------- models.dev (untrusted)
def _cost_row(cost: Any, ref_id: str, seller: str, notes: list) -> dict | None:
    """A price dict from a models.dev `cost` (base prices only; tiers, context_over_200k, reasoning and audio ignored),
    or None when there is no cost. A cost that is not an object becomes a row the core validator drops (counted)."""
    if cost is None:
        return None
    if not isinstance(cost, dict):
        return {"ref_id": ref_id, "seller": seller, "input": None, "output": None}
    return {"ref_id": ref_id, "seller": seller, "input": cost.get("input"), "output": cost.get("output"),
            "cache_read": cost.get("cache_read"), "cache_write": cost.get("cache_write"), "effective": None,
            "valid_from": None, "valid_to": None, "source_url": None}


def _modalities_of(mo: Any, rid: str, out: RefRows) -> list[dict]:
    """0.54.0: models.dev's `modalities.input`/`output` as rows; only allow-listed kinds are kept,
    the rest (wrong types and more than MODALITY_VALUES per side included) are counted in `out.modalities_dropped`."""
    rows: list[dict] = []
    if mo is None:
        return rows
    if not isinstance(mo, dict):
        out.modalities_dropped += 1
        return rows
    for side in MODALITY_SIDES:
        vals = mo.get(side)
        if vals is None:
            continue
        if not isinstance(vals, list):
            out.modalities_dropped += 1
            continue
        out.modalities_dropped += max(0, len(vals) - MODALITY_VALUES)
        for k in vals[:MODALITY_VALUES]:
            if isinstance(k, str) and k in MODALITY_KINDS:
                rows.append({"ref_id": rid, "side": side, "kind": k})
            else:
                out.modalities_dropped += 1
    return rows


def modelsdev_rows(body: Any, creators: dict[tuple[str, str], str] | None = None) -> RefRows:
    """models.dev's `api.json` as rows (the recorded shape). `creators` (from `creator_keys`): a creator
    provider's row whose `vendor/id` names a creators.yaml id or alias joins that ref_id (creators.yaml outranks
    models.dev). Raises SourceSkipped when the structure is wrong."""
    if not isinstance(body, dict) or not body or (isinstance(body.get("_text"), str) and len(body) <= 2):
        why = "larger than the size cap" if isinstance(body, dict) and body.get("_truncated") else "not a JSON object"
        raise SourceSkipped(f"models.dev: {why} of provider objects; source skipped")
    for pid, prov in body.items():
        if not isinstance(prov, dict) or not isinstance(prov.get("models"), dict):
            raise SourceSkipped("models.dev: a provider without a `models` object; source skipped")
    creators = creators or {}
    notes: list[str] = []
    vendors = set()
    for prov in body.values():
        for r in prov["models"].values():
            c = r.get("canonical_model_id") if isinstance(r, dict) else None
            if ok_ref_id(c):
                vendors.add(c.split("/", 1)[0])
    groups: dict[str, list[tuple[str, dict]]] = {}
    sellers: list[tuple[str, str, str, dict]] = []      # (seller, model id, ref_id, row)
    for pid in sorted(body):
        if not ok_id(pid) or "/" in pid:
            notes.append("provider dropped: invalid id")
            continue
        for mid in sorted(body[pid]["models"]):
            r = body[pid]["models"][mid]
            if not isinstance(r, dict) or not ok_id(mid):
                notes.append(f"model row dropped under {pid}: invalid id or not an object")
                continue
            canon = r.get("canonical_model_id")
            canon = canon if ok_ref_id(canon) else None
            if pid in vendors:
                rid = canon or f"{pid}/{mid}"
                home = creators.get((pid, norm(mid)))
                if home is not None:
                    rid = home
                if vendor_of(rid) == pid and ok_ref_id(rid):
                    groups.setdefault(rid, []).append((mid, r))
                    continue
            if canon:
                rid = creators.get((vendor_of(canon), norm(canon)), canon)
                sellers.append((pid, mid, rid, r))
    out = RefRows(notes=notes)
    for rid in sorted(groups):
        rows = groups[rid]
        part = rid.split("/", 1)[1]
        mid, r = next(((m, x) for m, x in rows if m == part), min(rows, key=lambda t: t[0]))
        out.models.append({"ref_id": rid, "creator": vendor_of(rid), "name": r.get("name"), "family": r.get("family"),
                           "release_date": r.get("release_date"), "knowledge_cutoff": r.get("knowledge"),
                           "open_weights": r.get("open_weights")})
        out.aliases += [{"ref_id": rid, "alias": m, "kind": "own"} for m, _ in rows]
        if r.get("name"):
            out.aliases.append({"ref_id": rid, "alias": r["name"], "kind": "name"})
        out.modalities += _modalities_of(r.get("modalities"), rid, out)
        if (p := _cost_row(r.get("cost"), rid, vendor_of(rid), notes)) is not None:
            out.prices.append(p)
    taken = set()
    for seller, mid, rid, r in sellers:
        if rid not in groups:
            continue
        out.aliases.append({"ref_id": rid, "alias": mid, "kind": "seller"})
        if (seller, rid) in taken:
            continue
        taken.add((seller, rid))
        if (p := _cost_row(r.get("cost"), rid, seller, notes)) is not None:
            out.prices.append(p)
    return out
