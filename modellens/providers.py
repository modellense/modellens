# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Providers and their links to profiles (v0.27.0, Part B).

A provider is a name (unique, case-insensitive) with a kind: storefront, router, host or upstream. A link ties a
provider to a profile at a hop (0 = the profile as a whole, N >= 1 = position N on the way to the model) from one
source:
- `endpoints`: the profile's base URL is a known endpoint's (`endpoints.yaml`, its `kind:`);
- `listing`: `deployment.upstream_providers` (a claim of the listing);
- `served_by`: `deployment.served_by` (a claim of the router);
- `user`: `mll provider link` (the only authoritative source).

Non-user links mirror the saved profile (M4): `links_for` derives them from its merged fields on every save, so a source
keeps its links exactly as long as the profile keeps that evidence. Names are found by exact case-insensitive match;
nothing is merged automatically. Every read joins `profiles`, so links a 0.26.x `remove` left behind are ignored (M5).
"""
from __future__ import annotations

import contextlib
import contextvars

from functools import lru_cache
from typing import Any

from .routing import MAX_LINKS, NAME_CHARS, norm

KINDS = ("storefront", "router", "host", "upstream")
SOURCES = ("user", "endpoints", "listing", "served_by")
AUTO_SOURCES = SOURCES[1:]
MARKS = {"user": "user (authoritative)", "endpoints": "known endpoint (configured)", "listing": "listing (claim)",
         "served_by": "router (claim)"}


def ok_name(name: Any) -> str | None:
    """A stored provider name: a string of 1-64 characters without control or format characters (values in stored
    evidence were cleaned when read; this is the last check before a row)."""
    from .detectors.endpoint import escape_control
    if not isinstance(name, str):
        return None
    s = name.strip()
    if not s or len(s) > NAME_CHARS or escape_control(s) != s:
        return None
    return s


# v0.49.0: within `endpoints_once` the known endpoints are read once (a bulk import saves thousands of
# profiles; each save re-read and re-validated endpoints.yaml, ~0.2 s). Outside it every save reads them as before.
_ENDPOINTS_ONCE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mll_endpoints_once", default=None)


@contextlib.contextmanager
def endpoints_once():
    tok = _ENDPOINTS_ONCE.set({})
    try:
        yield
    finally:
        _ENDPOINTS_ONCE.reset(tok)


def _endpoints():
    from . import endpoints
    memo = _ENDPOINTS_ONCE.get()
    if memo is not None and "eps" in memo:
        return memo["eps"]
    try:
        eps = endpoints.load()[0]
    except Exception:  # noqa: BLE001 — a broken user file never breaks a save (the endpoints source is skipped)
        eps = None
    if memo is not None:
        memo["eps"] = eps
    return eps


def _known_endpoint(location: str | None) -> tuple[str, str] | None:
    if not location:
        return None
    eps = _endpoints()
    if eps is None:
        return None
    loc = location.rstrip("/")
    hit = next((e for e in eps if e.base_url.rstrip("/") == loc), None)
    return (hit.name, hit.kind) if hit else None


def links_for(profile: Any) -> list[tuple[str, str, int, str, str]]:
    """(name, kind, hop, source, detail) of the profile's non-user links, from its merged fields; at most MAX_LINKS per
    source."""
    out: dict[str, list] = {s: [] for s in AUTO_SOURCES}

    def add(src: str, name: Any, kind: str, hop: int, detail: str) -> None:
        n = ok_name(name)
        if n is None or len(out[src]) >= MAX_LINKS:
            return
        if any(norm(x[0]) == norm(n) and x[2] == hop for x in out[src]) or not norm(n):
            return
        out[src].append((n, kind, hop, src, detail))
    if profile.target.kind == "endpoint":
        known = _known_endpoint(profile.target.location)
        if known:
            add("endpoints", known[0], known[1], 0, "the profile's base URL is this known endpoint")
    for row in profile.get("deployment.upstream_providers") or []:
        if isinstance(row, dict):
            add("listing", row.get("provider"), "upstream", 0, f"listed as upstream ({row.get('status') or '?'})")
    sb = profile.get("deployment.served_by")
    if sb:
        add("served_by", sb, "upstream", 0, "the router says it served the sampling check")
    return [x for s in AUTO_SOURCES for x in out[s]]


# ---------------------------------------------------------------- summaries (read side)

def _host(url: str | None) -> str:
    from urllib.parse import urlsplit
    try:
        return urlsplit(url or "").hostname or str(url)
    except ValueError:
        return str(url)


def summary(name: str, kind: str, rows: list[dict], get) -> dict:
    """`provider show`: per linked profile its location, links (source, hop, mark), hop positions, findings and drift
    state."""
    profiles: dict[str, dict] = {}
    for r in rows:
        p = profiles.setdefault(r["profile_id"], {"id": r["profile_id"], "links": []})
        p["links"].append({"source": r["source"], "hop": r["hop"], "mark": MARKS.get(r["source"], r["source"]),
                           "detail": r["detail"]})
    for pid, d in profiles.items():
        p = get(pid)
        if p is None:
            continue
        d["location"] = p.target.location
        d["model"] = p.target.model_hint
        d["route_positions"] = sorted({x["hop"] for x in d["links"] if x["hop"] >= 1})
        d["findings"] = [str(f) for f in (p.get("deployment.listing_findings") or [])]
        if p.get("deployment.rogue_indicators"):         # v0.29.0: only when there is one (earlier keys unchanged)
            d["indicators"] = list(p.get("deployment.rogue_indicators"))
        drift = p.get("deployment.drift")
        st = p.get("deployment.model_status")
        d["drift"] = ("not served" if isinstance(st, dict) and st.get("status") == "not served"
                      else "changed" if drift else "no change recorded")
    return {"name": name, "kind": kind, "profiles": sorted(profiles.values(), key=lambda x: x["id"])}
