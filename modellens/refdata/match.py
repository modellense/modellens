# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Matching a profile to a reference model, and the reference evidence (v0.31.0).

Order: a user mapping (authoritative; a mapped ref_id that no longer exists gives no match) -> exactly one ref_id
whose normalised alias set contains norm(served id) -> no match, with up to 3 candidates. Ambiguity (two or more
ref_ids) is no match. Aliases of the creator's own ids (creators.yaml, the creator provider's rows, the ref_id itself)
are tried before other sellers' ids, so a reseller's id that points at a dated snapshot cannot hide the creator's own
name, and a display name shared by dated snapshots ("Claude Haiku 4.5") comes after the ids (notes): the
tiers are own ids, then display names, then sellers' ids. Only ref_ids with a row from a redistributable source take part.

The creator price (D2): creators.yaml's row valid on the day, else models.dev's row whose seller is the ref_id's
vendor, else a redistributable plugin source's (by name); other sellers never give a creator price. A disagreement
above FLICT on input or output with models.dev's creator row is noted, never averaged.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from ..schemas import Evidence
from .store import View
from .validate import UNIT, norm, vendor_of

CONFLICT = 0.10
PRECEDENCE = ("creators", "models.dev")
REF_MODEL = "deployment.reference_model"
REF_PRICE = "deployment.reference_price"
PRICE_RATIO = "deployment.price_ratio"
FIELDS = (REF_MODEL, REF_PRICE, PRICE_RATIO)
SOURCE_PREFIX = "refdata:"
USER_SOURCE = "refdata:user"
NAME_SOURCE = "refdata:name-match"
CONFIDENCE = {"user": 1.0, "name-match": 0.6}
CANDIDATES = 3


def _eligible(v: View, display: bool = False) -> set[str]:
    return {rid for (src, rid) in v.models if display or v.redistributable(src)}


TIERS = ("own", "name", "seller")


def index(v: View, display: bool = False) -> dict[str, dict[str, set[str]]]:
    """norm -> {tier: ref_ids} over eligible ref_ids (display: every source)."""
    ok = _eligible(v, display)
    out: dict[str, dict[str, set[str]]] = {}
    for rid in ok:
        out.setdefault(norm(rid), {t: set() for t in TIERS})["own"].add(rid)
    for a in v.aliases:
        if a["ref_id"] in ok and (display or v.redistributable(a["source"])):
            kind = a.get("kind") if a.get("kind") in TIERS else "own"
            out.setdefault(a["norm"], {t: set() for t in TIERS})[kind].add(a["ref_id"])
    return out


def candidates(v: View, n: str, display: bool = False) -> list[str]:
    """Up to 3 ref_ids sharing the most leading `-` tokens with `n` (at least one)."""
    toks = n.split("-") if n else []
    scored = []
    for rid in _eligible(v, display):
        t = norm(rid).split("-")
        k = 0
        while k < min(len(t), len(toks)) and t[k] == toks[k]:
            k += 1
        if k:
            scored.append((-k, rid))
    return [rid for _, rid in sorted(scored)[:CANDIDATES]]


def lookup(v: View, name: str, display: bool = False, idx: dict | None = None) -> tuple[str | None, list[str]]:
    """(ref_id, candidates) for a name: exactly one own-alias hit, else exactly one seller-alias hit. `idx` = the view's
    `index(v, display)`, for callers that look many names up (v0.62.0)."""
    n = norm(name)
    hits = (index(v, display) if idx is None else idx).get(n) if n else None
    if hits:
        for kind in TIERS:
            if len(hits[kind]) == 1:
                return next(iter(hits[kind])), []
            if len(hits[kind]) > 1:
                return None, sorted(hits[kind])[:CANDIDATES]
    return None, candidates(v, n, display)


def served_ids(evidence: list[Evidence], model_hint: str | None = None) -> list[str]:
    """The served id (`endpoint:*` identity.name: the response's model first), else the requested model id."""
    out: list[str] = []
    for pref in ("endpoint:response.model", "endpoint:"):
        for e in evidence:
            if e.field == "identity.name" and e.source.startswith(pref) and isinstance(e.value, str) and e.value:
                out.append(e.value)
    if model_hint:
        out.append(model_hint)
    return list(dict.fromkeys(out))


def match(v: View, evidence: list[Evidence], pid: str | None, model_hint: str | None = None) -> dict:
    """{ref_id, method, candidates}: method user | name-match | none."""
    ok = _eligible(v)
    if pid and pid in v.mappings:
        rid = v.mappings[pid]
        return {"ref_id": rid if rid in ok else None, "method": "user" if rid in ok else "none",
                "candidates": [] if rid in ok else candidates(v, norm(rid)), "mapped": rid}
    cands: list[str] = []
    for sid in served_ids(evidence, model_hint):
        rid, c = lookup(v, sid)
        if rid is not None:
            return {"ref_id": rid, "method": "name-match", "candidates": [], "served": sid}
        cands = cands or c
    return {"ref_id": None, "method": "none", "candidates": cands}


def _valid_on(p: dict, day: str) -> bool:
    return (not p.get("valid_from") or p["valid_from"] <= day) and (not p.get("valid_to") or p["valid_to"] >= day)


def _as_of(v: View, p: dict) -> str | None:
    """Revision M6: creators' rows date from their read date; other sources from the source's last good update."""
    if p["source"] == "creators":
        return (p.get("retrieved_at") or "")[:10] or None
    return (str((v.sources.get(p["source"]) or {}).get("last_ok_at") or ""))[:10] or None


def creator_prices(v: View, rid: str, day: str, display: bool = False) -> list[dict]:
    """Every creator price row of `rid` valid on `day`, in precedence order (one per source)."""
    vendor = vendor_of(rid)
    by_src: dict[str, dict] = {}
    for p in v.prices:
        if p["ref_id"] != rid or p["seller"] != vendor or not _valid_on(p, day):
            continue
        if not display and not v.redistributable(p["source"]):
            continue
        cur = by_src.get(p["source"])
        if cur is None or (p.get("valid_from") or "") > (cur.get("valid_from") or ""):
            by_src[p["source"]] = p
    order = [s for s in PRECEDENCE if s in by_src] + sorted(s for s in by_src if s not in PRECEDENCE)
    return [by_src[s] for s in order]


SOURCE_NAMES = {"creators": "creators.yaml"}       # 0.31.1: a built-in source's name in conflict text


def source_name(src: str) -> str:
    return SOURCE_NAMES.get(src, src)


def conflicts(rows: list[dict]) -> list[str]:
    """The winning creator price vs every lower-precedence source's on input/output above FLICT (relative to the
    winner). 0.31.1: any pair; 0.31.0's wording for creators.yaml vs models.dev is unchanged."""
    if len(rows) < 2:
        return []
    win = rows[0]
    wn = source_name(win["source"])
    out = []
    for other in rows[1:]:
        for k in ("input", "output"):
            a, b = win.get(k), other.get(k)
            if a is None or b is None:
                continue
            if (a == 0 and b != 0) or (a and abs(b - a) / a > CONFLICT):
                out.append(f"{source_name(other['source'])} lists {k} {b:g} vs {wn} {a:g} USD per 1M tokens for "
                           f"{win['ref_id']}; {wn} kept")
    return out


def price_value(v: View, rows: list[dict]) -> dict | None:
    if not rows:
        return None
    p = rows[0]
    out = {k: p.get(k) for k in ("input", "output", "cache_read", "cache_write")}
    out.update(unit=UNIT, creator=vendor_of(p["ref_id"]), ref_id=p["ref_id"], source=p["source"],
               source_url=p.get("source_url"), effective=p.get("effective"), as_of=_as_of(v, p))
    out["open_weights"] = open_weights(v, p["ref_id"])
    if c := conflicts(rows):
        out["conflicts"] = c
    return out


def open_weights(v: View, ref_id: str) -> bool | None:
    """Work review W1: True when any redistributable source marks the model open-weight, False when one says not
    and none says so, None when no source says."""
    vals = [m.get("open_weights") for (src, rid), m in v.models.items() if rid == ref_id and v.redistributable(src)]
    return True if True in vals else (False if False in vals else None)


def today(now: str | None = None) -> str:
    if now:
        return str(now)[:10]
    return datetime.now(timezone.utc).date().isoformat()


def reference_evidence(v: View, evidence: list[Evidence], pid: str | None, model_hint: str | None = None,
                       now: str | None = None) -> list[Evidence]:
    """The `refdata:*` evidence for a profile (none without a match: the caller replaces every earlier
    `refdata:*` item with these)."""
    m = match(v, evidence, pid, model_hint)
    if m["ref_id"] is None:
        return []
    src = USER_SOURCE if m["method"] == "user" else NAME_SOURCE
    conf = CONFIDENCE[m["method"]]
    out = [Evidence(field=REF_MODEL, value={"ref_id": m["ref_id"], "method": m["method"], "candidates": m["candidates"]},
                    confidence=conf, source=src, note="reference data (evidence, not a verdict)")]
    price = price_value(v, creator_prices(v, m["ref_id"], today(now)))
    if price is not None:
        out.append(Evidence(field=REF_PRICE, value=price, confidence=conf, source=src,
                            note="the creator's published price (reference data)"))
    return out


def _dateless(e: Evidence) -> dict:
    d = e.model_dump()
    if isinstance(d.get("value"), dict):
        d["value"] = {k: v for k, v in d["value"].items() if k != "as_of"}
    return d


def _days_between(a: Any, b: Any) -> int | None:
    try:
        return (date.fromisoformat(str(b)[:10]) - date.fromisoformat(str(a)[:10])).days
    except (TypeError, ValueError):
        return None


def same_but_dates(old: list[Evidence], new: list[Evidence]) -> bool:
    """0.43.7 (F2, backlog 31/34; review M1): the new items equal the old ones but for an `as_of` that moved less than
    REFRESH_DAYS (or not at all): then the stored items stay (no rebuild, no save, no history row). A stored `as_of`
    so lags the source's last good update by under REFRESH_DAYS, so `age_days` (taken at save) never reaches
    STALE_DAYS for a source that keeps updating."""
    from . import REFRESH_DAYS
    if len(old) != len(new) or [_dateless(e) for e in old] != [_dateless(e) for e in new]:
        return False
    for o, n in zip(old, new):
        a = o.value.get("as_of") if isinstance(o.value, dict) else None
        b = n.value.get("as_of") if isinstance(n.value, dict) else None
        if a == b:
            continue
        gap = _days_between(a, b)
        if gap is None or gap >= REFRESH_DAYS or gap < 0:
            return False
    return True


def replace(evidence: list[Evidence], new: list[Evidence]) -> tuple[list[Evidence], bool]:
    """(evidence without earlier `refdata:*` items plus `new`, whether that changed anything). 0.43.7 (F2): when only
    a recent `as_of` moved, the evidence is returned as it was (unchanged)."""
    old = [e for e in evidence if e.source.startswith(SOURCE_PREFIX)]
    kept = [e for e in evidence if not e.source.startswith(SOURCE_PREFIX)]
    if same_but_dates(old, list(new)):
        return list(evidence), False
    return kept + list(new), True


def age_days(as_of: Any, now: str | None) -> int | None:
    try:
        return (date.fromisoformat(today(now)) - date.fromisoformat(str(as_of)[:10])).days
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 0.31.1: re-homing a non-redistributable source's rows
def rehome(v: View) -> None:
    """(in memory, at read time: the stored rows keep the source's own ids, so this
    runs again from them after any source's update, without a request). For each source that is not redistributable,
    a model whose ref_id or own/name alias normalises onto exactly one redistributable ref_id (that ref_id's own or
    name aliases) of the same vendor is moved onto it, with every row kind (model, aliases, prices, speeds, facts); its
    own ref_id stays as an alias. Ambiguity, another vendor, or two models onto one target: nothing moves."""
    bad = sorted({src for (src, _) in v.models if not v.redistributable(src)})
    if not bad:
        return
    red = _eligible(v)
    idx = index(v)
    for src in bad:
        mine = {rid for (s_, rid) in v.models if s_ == src}
        moves: dict[str, str] = {}
        for rid in sorted(mine):
            if rid in red:
                continue
            norms = {norm(rid)} | {a["norm"] for a in v.aliases if a["source"] == src and a["ref_id"] == rid
                                   and a.get("kind") in ("own", "name")}
            targets: set[str] = set()
            for n in norms:
                hit = idx.get(n)
                if hit:
                    targets |= hit["own"] | hit["name"]
            if len(targets) == 1:
                t = next(iter(targets))
                if vendor_of(t) == vendor_of(rid):
                    moves[rid] = t
        taken: dict[str, int] = {}
        for t in moves.values():
            taken[t] = taken.get(t, 0) + 1
        moves = {r: t for r, t in moves.items() if taken[t] == 1 and t not in mine}
        if not moves:
            continue
        for rid, t in moves.items():
            m = v.models.pop((src, rid))
            v.models[(src, t)] = {**m, "ref_id": t}
            v.aliases.append({"source": src, "ref_id": t, "norm": norm(rid), "alias": rid, "kind": "own"})
        for rows in (v.aliases[:-len(moves)], v.prices, v.speeds, v.facts, v.modalities):
            for x in rows:
                if x.get("source") == src and x.get("ref_id") in moves:
                    x["ref_id"] = moves[x["ref_id"]]
