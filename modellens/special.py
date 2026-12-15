# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0 (plan): the one rule set of a saved model's "special" categories (the Discover
lists, the catalogue's Special filter, the Map's special cluster). Pure over a stored profile and
`plugin_api.special_context`; never raises; reads no store and writes nothing. Evidence for a closer look, never a
verdict.

Categories, in priority order (`ORDER`), each `{"id", "label", "reason", "source"}`:
- nokey_media: chat without a key (below) and a measured media input;
- nokey_chat ("Anonymous": usable with no key or other authorization): the anonymous check answered (measured), else
  the profile stores `auth: none` or its request base is a known endpoint documented as keyless, else a tiers.yaml row with
  `access: anonymous` covers its request base and model (`models`, `all` or `models_tagged`; documented);
- nokey_listing: the models listing answered without a key (`deployment.auth` = public listing);
- free ("Free": no cost; it may still need a key): a linked free offer, a current offer (or a tiers row) for its request
  base and model, a free `models_tagged` tiers row, the gateway's own usage field reporting cost 0 (never under BYOK), or
  the anonymous check's reply reporting cost 0. A tiers row marked `free: false` (anonymous only) is never free;
- watch:<category>: the watchlist's items (unchanged).
"""
from __future__ import annotations

from typing import Any

ORDER = (("nokey_media", "media without a key"), ("nokey_chat", "Anonymous"),
         ("nokey_listing", "Lists models without a key"), ("free", "Free"),
         ("watch:abliterated", "watchlist: abliterated / uncensored"), ("watch:cyber", "watchlist: cyber"),
         ("watch:reported", "watchlist: reported"), ("watch:weak_guardrails", "watchlist: weak guardrails"),
         ("watch:resale", "watchlist: resale"), ("watch:weight_edited", "watchlist: weight-edited"))
LABELS = dict(ORDER)
REASON_CHARS = 200
ANON = "usable with no key or other authorization"
ANON_MEASURED = ANON + "; answered an anonymous check on {date}"
ANON_LISTED = ANON + ", per the endpoints list"
ANON_GUIDE = ANON + ", per the provider's guide (limits: {limits})"
FREE_PAGE = "no cost, per the provider's page"


def _clean(text: Any) -> str:
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    import os
    return escape_control(scrub(str(text), [os.environ.get("MODELLENS_API_KEY")]))[:REASON_CHARS]


def _source_of(p, field: str) -> str | None:
    ev = [e for e in getattr(p, "evidence", []) if e.field == field]
    return ev[-1].source if ev else None


def _date(v: Any) -> str:
    return str(v)[:10] if v else "?"


def _base(location: Any, style: Any) -> str | None:
    from .detectors import endpoint as ep
    try:
        return ep.request_base(str(location), style or "openai") if location else None
    except Exception:  # noqa: BLE001
        return None


def _categories(p, ctx: dict, rules=None, runs=None) -> list[dict]:
    from . import chatcheck
    t = p.target
    endpoint = t.kind == "endpoint"
    base = _base(t.location, t.api_style) if endpoint else None
    found: dict[str, dict] = {}

    def add(cid: str, reason: str, source: str | None) -> None:
        if cid not in found:
            found[cid] = {"id": cid, "label": LABELS.get(cid, cid), "reason": _clean(reason),
                          "source": _clean(source) if source else None}

    kc = p.get(chatcheck.FIELD)
    kc = kc if isinstance(kc, dict) else {}
    # nokey_chat
    tier = _tier(ctx, base, t.model_hint) if endpoint else {}
    if kc.get("outcome") == "answered":
        add("nokey_chat", ANON_MEASURED.format(date=_date(kc.get("at"))), chatcheck.SOURCE)
    elif kc.get("outcome") == "refused":
        pass                       # measured outranks documented: a refused anonymous check is never Anonymous
    elif endpoint and p.get("deployment.auth_header_used") == "none" and t.api_style in (None, "openai", "anthropic"):
        add("nokey_chat", ANON_LISTED, _source_of(p, "deployment.auth_header_used"))
    elif base and base in (ctx.get("nokey") or ()):
        add("nokey_chat", ANON_LISTED, "endpoints.yaml")
    elif tier.get("anonymous"):
        add("nokey_chat", ANON_GUIDE.format(limits=tier["anonymous"]), "tiers")
    # nokey_media
    ms = p.get("deployment.media_support")
    media = sorted(k for k, v in ms.items() if str(k).endswith("-in") and isinstance(v, dict)
                   and v.get("status") == "supported") if isinstance(ms, dict) else []
    if "nokey_chat" in found and media:
        add("nokey_media", f"{', '.join(media)} measured; {ANON}", "probe:media")
    # nokey_listing
    if p.get("deployment.auth") == "public listing":
        add("nokey_listing", "lists models without a key", _source_of(p, "deployment.auth"))
    # free
    fo = p.get("deployment.free_offer")
    rc = p.get("deployment.reported_cost")
    offers = ctx.get("offers") or {}
    if isinstance(fo, dict):
        add("free", f"free on {fo.get('source')} (listing, as of {_date(fo.get('as_of'))})",
            _source_of(p, "deployment.free_offer"))
    elif base and t.model_hint and ((base, str(t.model_hint)) in offers or (base, "all") in offers):
        add("free", "a current free offer for this endpoint and model", "free.sqlite")
    elif tier.get("free"):
        add("free", FREE_PAGE, "tiers")
    elif isinstance(rc, dict) and rc.get("zero") is True and rc.get("byok") is not True:
        add("free", f"the gateway reported cost 0 on {rc.get('replies')} replies", "measure:cost")
    elif kc.get("cost_zero") is True:
        add("free", "the anonymous check reply reported cost 0", chatcheck.SOURCE)
    # watchlist
    if rules is not None:
        try:
            from . import watchlist
            for it in watchlist.items_of(p, rules, runs=runs):
                cat = it.get("category")
                if cat:
                    add(f"watch:{cat}", it.get("text") or f"watchlist: {cat}", it.get("source"))
        except Exception:  # noqa: BLE001 — a bad rule never breaks the categories
            pass
    order = [k for k, _ in ORDER]
    return sorted(found.values(), key=lambda c: (order.index(c["id"]) if c["id"] in order else len(order), c["id"]))


def _tier(ctx: dict, base: str | None, model) -> dict:
    """{"anonymous": short limits text, "free": True} from `ctx["tiers"]` (plugin_api.special_context: tuples (request
    base, model id | "all" | None, tag | None, access, free, short limits)) for a request base and model id."""
    out: dict = {}
    if not base or not model:
        return out
    m = str(model)
    for b, mid, tag, access, free, short in ctx.get("tiers") or ():
        if b != base:
            continue
        if not (mid == m or mid == "all" or (tag and m.endswith(tag) and len(m) > len(tag))):
            continue
        if access == "anonymous" and "anonymous" not in out:
            out["anonymous"] = short or "rate limited"
        if free and tag:             # explicit-model and `all` free rows come through free.sqlite's offers
            out["free"] = True
    return out


def categories(p, ctx: dict | None = None, rules=None, runs=None) -> list[dict]:
    """The profile's special categories (see the module text); [] on any problem. `ctx` = `plugin_api.
    special_context()` (read here when None); `rules`/`runs` = `plugin_api.watchlist_rules()`'s first two (no watchlist
    categories when None)."""
    try:
        if ctx is None:
            from .plugin_api import special_context
            ctx = special_context()
        return _categories(p, ctx, rules, runs)
    except Exception:  # noqa: BLE001 — a summary of stored data: never an exception
        return []


def show_lines(p, ctx: dict | None = None) -> list[str]:
    """`mll show`'s two lines (v0.54.0), each only when there is something to say: `free: yes
    (<source>)` (not when the v0.33.0 free-link line already says it) and `anonymous: yes (<source>)` / `anonymous: no
    (needs a key; checked DATE)` (a refused anonymous check). The wording is the categories' reasons."""
    from . import chatcheck
    from .detectors.endpoint import escape_control as esc
    out: list[str] = []
    try:
        cats = {c["id"]: c for c in categories(p, ctx)}
        if "free" in cats and not isinstance(p.get("deployment.free_offer"), dict):
            out.append(f"  free: yes ({esc(cats['free']['reason'])})")
        if "nokey_chat" in cats:
            short = cats["nokey_chat"]["reason"].removeprefix(ANON).lstrip(";, ") or ANON
            out.append(f"  anonymous: yes ({esc(short)})")
        else:
            kc = p.get(chatcheck.FIELD)
            if isinstance(kc, dict) and kc.get("outcome") == "refused":
                out.append(f"  anonymous: no (needs a key; checked {esc(_date(kc.get('at')))})")
    except Exception:  # noqa: BLE001 — a summary line never breaks `show`
        return out
    return out


def saved_counts(profiles) -> dict[str, int]:
    """{endpoint.base_key(location): saved endpoint profiles there} (mll-gui 0.41.0: a full chat URL counts as its base)."""
    from .detectors.endpoint import base_key
    out: dict[str, int] = {}
    for p in profiles:
        try:
            if p.target.kind != "endpoint":
                continue
            k = base_key(p.target.location)
        except Exception:  # noqa: BLE001
            continue
        if k:
            out[k] = out.get(k, 0) + 1
    return out


def free_saved(profiles, offers: list[dict], sources: dict, ctx: dict | None = None) -> tuple[list[dict], dict]:
    """`free list`'s saved part: (rows of saved profiles in the free category that no listed offer links to,
    {offer index: [{id, name}]} for the ones an offer of `offers` links to (shown under that offer, never twice))."""
    from urllib.parse import urlsplit

    from .free import link
    rows, under = [], {}
    bases: dict = {}
    if ctx is None:
        try:
            from .plugin_api import special_context
            ctx = special_context()
        except Exception:  # noqa: BLE001
            ctx = {"nokey": set(), "offers": {}, "tiers": []}
    for p in profiles:
        if getattr(p.target, "kind", None) != "endpoint":
            continue
        cats = [c for c in categories(p, ctx) if c["id"] == "free"]
        if not cats:
            continue
        hit = next((i for i, o in enumerate(offers)
                    if link.offer_links(o, p.target.location, p.target.model_hint, bases)), None)
        name = _clean(p.get("identity.name") or p.target.model_hint or "")
        if hit is not None:
            under.setdefault(hit, []).append({"id": p.id, "name": name})
            continue
        try:
            host = urlsplit(str(p.target.location)).hostname
        except ValueError:
            host = None
        un = next((c for c in categories(p, ctx) if c["id"] == "nokey_chat"), None)
        rows.append({"id": p.id, "name": name, "model": _clean(p.target.model_hint) if p.target.model_hint else None,
                     "host": _clean(host) if host else None, "reason": cats[0]["reason"], "source": cats[0]["source"],
                     "anonymous": None if un is None else ("measured" if un["source"] == "keyless:chat"
                                                       else "documented")})
    rows.sort(key=lambda r: (r["host"] or "", r["model"] or "", r["id"]))
    return rows, under
