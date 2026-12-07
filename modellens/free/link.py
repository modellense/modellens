# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The profile link (v0.33.0, /O-R, m): `deployment.free_offer` on an endpoint profile whose base
URL equals a free source's effective base URL (compared through `endpoint.request_base`) and whose requested model id
equals a current row's model exactly (a `tiers` row with `models: all` links any model on its endpoint). Only rows of
a redistributable source link. Source `free:<source>`, confidence 0.6, replaced whole on each apply and dropped when no
row matches; never an identity field, drift signal, indicator or triage input (refine.DERIVED_ONLY: no user
correction)."""
from __future__ import annotations

from typing import Any

from ..schemas import Evidence
from . import CONFIDENCE, FIELD, SOURCE_PREFIX
from .tiers import is_free


def _same_base(a: str | None, b: str | None) -> bool:
    from ..detectors.endpoint import request_base
    return bool(a) and bool(b) and request_base(a, "openai") == request_base(b, "openai")


def offer_base(o: dict, bases: dict) -> str | None:
    """The effective base URL of an offer's endpoint (cached per endpoint in `bases`); None when it has none or its
    override is off loopback (fix round R1: such a row links nothing, a save never fails)."""
    from .sources import base_url
    ep_ = o.get("endpoint")
    if ep_ not in bases:
        try:
            bases[ep_] = base_url(ep_)
        except ValueError:
            bases[ep_] = None
    return bases[ep_]


def offer_links(o: dict, location: str | None, model: str | None, bases: dict) -> bool:
    """The link rule for one row whatever its status (v0.38.0 C3, shared by `matching` and the watchlist): the same
    effective base URL (`endpoint.request_base`) and the exact model id, or a `tiers` row with `models: all`."""
    if not location or not model:
        return False
    if not (o.get("model") == model or (o.get("source") == "tiers" and o.get("model") == "all")):
        return False
    return _same_base(offer_base(o, bases), location)


def link_key(location: str | None) -> str | None:
    """The base a profile location is compared by (`_same_base`'s normal form), for indexing many profiles at once."""
    from ..detectors.endpoint import request_base
    return request_base(location, "openai") if location else None


def matching(offers: list[dict], sources: dict, location: str | None, model: str | None,
             redistributable_only: bool = True) -> list[dict]:
    """The current rows that link to (location, model)."""
    if not location or not model:
        return []
    out = []
    bases: dict = {}
    for o in offers:
        if o.get("status") != "current":
            continue
        if redistributable_only and not (sources.get(o["source"]) or {}).get("redistributable"):
            continue
        if not is_free(o):                 # v0.54.0: a `free: false` tiers row (unauth only) never links as free
            continue
        if offer_links(o, location, model, bases):
            out.append(o)
    return out


def value(rows: list[dict]) -> dict | None:
    """{source, providers, basis, as_of, status} of the first source among the rows (sources in their shipped order)."""
    if not rows:
        return None
    from .sources import all_sources
    order = [s.name for s in all_sources()]
    src = min({r["source"] for r in rows}, key=lambda n: (order.index(n) if n in order else len(order), n))
    mine = [r for r in rows if r["source"] == src]
    providers = sorted({r["provider"] for r in mine if r.get("provider")})
    bases = sorted({r["basis"] for r in mine})
    return {"source": src, "providers": providers, "basis": bases[0] if len(bases) == 1 else bases,
            "as_of": max(str(r.get("last_checked") or "")[:10] for r in mine), "status": "current"}


def evidence(offers: list[dict], sources: dict, location: str | None, model: str | None) -> list[Evidence]:
    v = value(matching(offers, sources, location, model))
    if v is None:
        return []
    return [Evidence(field=FIELD, value=v, confidence=CONFIDENCE, source=f"{SOURCE_PREFIX}{v['source']}",
                     note="free per the listing (evidence only; free tiers change)")]


def replace(ev: list[Evidence], new: list[Evidence]) -> tuple[list[Evidence], bool]:
    """0.43.7 (F2): unchanged when only a recent `as_of` moved (refdata's rule, `match.same_but_dates`)."""
    from ..refdata.match import same_but_dates
    old = [e for e in ev if e.source.startswith(SOURCE_PREFIX)]
    kept = [e for e in ev if not e.source.startswith(SOURCE_PREFIX)]
    if same_but_dates(old, list(new)):
        return list(ev), False
    return kept + list(new), True


def line(v: Any) -> str | None:
    """`show`'s line: "free on openrouter via Nvidia (as of 2026-11-27; listing, evidence only)"."""
    from ..detectors.endpoint import escape_control as esc
    if not isinstance(v, dict):
        return None
    provs = [str(p) for p in v.get("providers") or [] if p]
    via = f" via {esc(', '.join(provs))}" if provs else ""
    kind = "documented tier" if v.get("basis") == "documented" else "listing"
    return f"  free on {esc(str(v.get('source')))}{via} (as of {esc(str(v.get('as_of')))}; {kind}, evidence only)"


class PinContext:
    """A first probe's `--route-pref pin:` resolves against the providers mll has listed for the model (routing.
    listed_for_model). Without a stored listing, the free rows of the same endpoint and model stand in for it, so the
    command `free show` prints works on a first probe (notes). Every other field comes from the stored profile.
    Field trial F1: `slugs` maps each name and slug to the row's `/providers` slug; `to_slug` puts it in the resolved
    preference, so the probe sends and stores what `free check` sends."""

    def __init__(self, profile: Any, providers: list[str], slugs: dict | None = None):
        self.profile, self.providers, self.slugs = profile, providers, dict(slugs or {})

    def to_slug(self, resolved: Any) -> Any:
        """The resolved `pin:` preference with the pinned name replaced by its slug (unchanged without one)."""
        from ..routing import NAME_RE, PIN
        prov = resolved.get("provider") if isinstance(resolved, dict) else None
        only = prov.get("only") if isinstance(prov, dict) else None
        if not (isinstance(only, list) and len(only) == 1 and only[0] in self.slugs):
            return resolved
        slug = self.slugs[only[0]]
        if not isinstance(slug, str) or not NAME_RE.fullmatch(slug):    # a slug mll may not send keeps the name
            return resolved
        return {**resolved, "provider": {**prov, "only": [slug]}, "preset": f"{PIN}{slug}"}

    def get(self, name: str, default: Any = None) -> Any:
        from ..routing import POLICY_FIELD
        if name == POLICY_FIELD:
            return {"endpoints": [{"provider": p} for p in self.providers]}
        return self.profile.get(name, default) if self.profile is not None else default


def pin_context(profile: Any, location: str | None, model: str | None) -> Any:
    """`profile` itself when it lists providers for its model, else a PinContext from the free rows (or `profile`)."""
    from ..routing import listed_for_model
    if listed_for_model(profile)[0]:
        return profile
    try:
        from .store import read
        srcs, offers, _ = read()
    except Exception:  # noqa: BLE001 — a damaged file never breaks a probe
        return profile
    provs, slugs = [], {}
    for o in matching(offers, srcs, location, model, redistributable_only=False):
        if o.get("provider") and o.get("basis") == "free_id" and not o["provider"].startswith("not checked"):
            provs += [o["provider"]] + ([o["pin"]] if o.get("pin") else [])      # the name and its `/providers` slug
            if o.get("pin"):
                slugs.setdefault(o["provider"], o["pin"])
                slugs.setdefault(o["pin"], o["pin"])
    return PinContext(profile, list(dict.fromkeys(provs)), slugs) if provs else profile
