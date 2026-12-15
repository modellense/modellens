# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The documents `free list/show/status` print (v0.33.0): one function each, shared by the CLI (`--json`)
and REST (`GET /free`, `/free/offer`, `/free/status`), so the two are equal (A9). Reads only."""
from __future__ import annotations

import shlex
from datetime import date

from . import ROUTER_PROVIDER, STALE_DAYS, WARNING
from . import store as fs
from .sources import all_sources, base_url, by_name, overridden

PUBLIC = ("source", "model", "provider", "endpoint", "basis", "price_in", "price_out", "context", "limits",
          "data_policy", "pin", "facts", "note", "status", "first_seen", "last_seen", "last_checked", "gone_at", "usable",
          "nokey")         # v0.54.0: the anonymous check of the offer's base and model


class FreeUsage(ValueError):
    """A usage error of `mll free` (exit 2)."""


def check_source(source: str | None) -> None:
    if source is not None and by_name(source) is None:
        raise FreeUsage(f"unknown free source {source!r} (known: {', '.join(s.name for s in all_sources())})")


def _stale(o: dict, today: date | None = None) -> bool | None:
    if o["source"] != "tiers":
        return None
    try:
        return ((today or date.today()) - date.fromisoformat(str((o.get("facts") or {}).get("read")))).days > STALE_DAYS
    except ValueError:
        return None


def public(o: dict, sources: dict) -> dict:
    d = {k: o.get(k) for k in PUBLIC}
    d["redistributable"] = bool((sources.get(o["source"]) or {}).get("redistributable"))
    ep_ = o.get("endpoint")
    d["target"] = (base_url(ep_) if overridden(ep_) else ep_) if ep_ else None    # what `free show`'s probe names
    if o["source"] == "tiers":
        d["stale"] = _stale(o)
    return d


def _when(srcs: dict, offers: list, name: str) -> str:
    if name == "tiers":
        days = sorted({str((o.get("facts") or {}).get("read") or "") for o in offers if o["source"] == "tiers"} - {""})
        return f"read {days[-1]}" if days else "read date unknown"
    return f"fetched {str((srcs.get(name) or {}).get('last_ok_at') or '')[:10] or 'never'}"


def attribution(srcs: dict, offers: list, names) -> list[str]:
    from ..detectors.endpoint import escape_control as esc
    out = []
    for n in dict.fromkeys(names):
        s = srcs.get(n) or {}
        decl = by_name(n)
        att = s.get("attribution") or (decl.attribution if decl else n)
        lic = s.get("licence") or (decl.licence if decl else "?")
        out.append(f"Source: {esc(str(att))} ({esc(str(lic))}), {_when(srcs, offers, n)}")
    return out


def _norm(name) -> str:
    from ..routing import norm
    return norm(name)


def anonymous_kind(o: dict) -> str | None:
    """v0.54.0: "measured" when the offer's anonymous check answered, "documented" for a tiers
    row with `access: anonymous`, else None."""
    from .tiers import is_anonymous
    nk = o.get("nokey")
    if isinstance(nk, dict) and nk.get("outcome") == "answered":
        return "measured"
    return "documented" if is_anonymous(o) else None


def last_update(srcs: dict) -> str | None:
    """The newest successful `free update` of any source (ISO time), or None when none ever succeeded."""
    ts = [str(r.get("last_ok_at")) for r in (srcs or {}).values() if isinstance(r, dict) and r.get("last_ok_at")]
    return max(ts) if ts else None


def list_doc(provider: str | None = None, source: str | None = None, all_: bool = False, profiles=None) -> dict:
    """v0.54.0: with `profiles` (the catalogue's stored profiles), `saved` = the saved models in the free
    category (`special.free_saved`) that no listed offer links to; a linked one is named under its offer (`saved` on
    that offer row, only when there is one), never twice. v0.54.0 (free vs anonymous): `offers` holds
    only free (no cost) rows, each with `anonymous` (None | "documented" | "measured"); `anonymous` holds the rows usable
    without a key that are not free (a tiers row with `free: false`), each with `anonymous` and, with `profiles`, `saved`
    = [{id, name}] of the saved profiles it covers. v0.62.0: every row has `inputs` ([{kind, state, source}] the
    reference data lists for its model id; [] = unknown)."""
    from ..inputs import offer_inputs, offer_view
    from .tiers import is_free
    check_source(source)
    srcs, offers, _ = fs.read()
    rows = [o for o in offers if (all_ or o["status"] == "current") and (source is None or o["source"] == source)
            and (provider is None or _norm(o["provider"]) == _norm(provider))]
    rows.sort(key=lambda o: (o["source"], o["model"], o["provider"]))
    free_rows = [o for o in rows if is_free(o)]
    un_rows = [o for o in rows if not is_free(o) and anonymous_kind(o)]
    shown = list(dict.fromkeys(o["source"] for o in rows))
    as_of = max((str(o.get("last_checked") or "")[:10] for o in free_rows), default="")
    view, idx = offer_view() if free_rows or un_rows else (None, None)
    row = lambda o: {**public(o, srcs), "anonymous": anonymous_kind(o),  # noqa: E731
                     "inputs": [] if o["model"] == "all" else offer_inputs(o["model"], view, idx)}
    pub = [row(o) for o in free_rows]
    un = [row(o) for o in un_rows]
    doc = {"offers": pub, "anonymous": un, "attribution": attribution(srcs, offers, shown),
           "note": f"free per the listing on {as_of or 'no date'}; {WARNING}",
           "last_update": last_update(srcs)}           # v0.60.0: the GUI's "over a day old" notice
    if profiles is not None:
        from ..special import _clean, free_saved
        from . import link
        saved, under = free_saved(profiles, free_rows, srcs)
        for i, ids in under.items():
            pub[i]["saved"] = ids
        doc["saved"] = saved
        bases: dict = {}
        for i, o in enumerate(un_rows):
            un[i]["saved"] = [{"id": p.id, "name": _clean(p.get("identity.name") or p.target.model_hint or "")}
                              for p in profiles if getattr(p.target, "kind", None) == "endpoint"
                              and link.offer_links(o, p.target.location, p.target.model_hint, bases)]
    return doc


def probe_command(o: dict, bases: dict | None = None) -> tuple[str | None, str | None]:
    """(the exact `mll probe` command for one current offer, a note); printed, never run. `pin:` only for
    openrouter's own provider rows (a router), with the provider's slug from `/providers`. v0.38.0: `bases` caches the
    effective base URL per endpoint for callers that print many rows (the watchlist); the command is the same."""
    ep_ = o.get("endpoint")
    if bases is None:
        base = base_url(ep_)
    else:
        if ep_ not in bases:
            bases[ep_] = base_url(ep_)
        base = bases[ep_]
    if base is None:
        return None, f"{ep_}: no shipped endpoint; no command"
    target = base if overridden(ep_) else ep_
    model = o["model"]
    if model == "all":
        model = "MODEL"
    cmd = ["mll", "probe", target, "--model", model]
    note = None
    if o["source"] == "openrouter" and o["basis"] == "free_id" and o.get("provider") and \
            o["provider"] != ROUTER_PROVIDER and not o["provider"].startswith("not checked"):
        if o.get("pin"):
            cmd += ["--route-pref", f"pin:{o['pin']}"]
        else:
            note = f"{o['provider']}: not in the providers list, so no pin (the router picks a provider)"
    elif o["source"] == "hf-router":
        note = "hf-router picks the provider itself; no pin is sent"
    return " ".join(shlex.quote(x) for x in cmd), note


def show_doc(model: str, source: str | None = None) -> dict:
    check_source(source)
    srcs, offers, _ = fs.read()
    rows = [o for o in offers if o["model"] == model and (source is None or o["source"] == source)]
    rows.sort(key=lambda o: (o["status"] != "current", o["source"], o["provider"]))
    cmds, notes = [], []
    for o in rows:
        if o["status"] != "current":
            continue
        c, n = probe_command(o)
        if c and c not in cmds:
            cmds.append(c)
        if n and n not in notes:
            notes.append(n)
    shown = list(dict.fromkeys(o["source"] for o in rows))
    return {"model": model, "offers": [public(o, srcs) for o in rows], "commands": cmds, "notes": notes,
            "attribution": attribution(srcs, offers, shown), "warning": WARNING}


def status_doc() -> dict:
    srcs, offers, checks = fs.read()
    last = {c["source"]: c for c in checks}
    out = []
    for s in all_sources():
        r = srcs.get(s.name) or {}
        mine = [o for o in offers if o["source"] == s.name]
        out.append({"name": s.name, "licence": r.get("licence") or s.licence,
                    "attribution": r.get("attribution") or s.attribution,
                    "redistributable": bool(r["redistributable"]) if "redistributable" in r else s.redistributable,
                    "endpoint": s.endpoint, "last_ok_at": r.get("last_ok_at"), "last_try_at": r.get("last_try_at"),
                    "note": r.get("last_note"), "offers": sum(1 for o in mine if o["status"] == "current"),
                    "gone": sum(1 for o in mine if o["status"] == "gone"),
                    "requests": (last.get(s.name) or {}).get("requests"),
                    "ok": None if s.name not in last else bool(last[s.name]["ok"])})
    for name in sorted(set(srcs) - {s.name for s in all_sources()}):          # a source no longer shipped
        r = srcs[name]
        out.append({"name": name, "licence": r.get("licence"), "attribution": r.get("attribution"),
                    "redistributable": bool(r.get("redistributable")), "endpoint": None,
                    "last_ok_at": r.get("last_ok_at"), "last_try_at": r.get("last_try_at"), "note": r.get("last_note"),
                    "offers": sum(1 for o in offers if o["source"] == name and o["status"] == "current"),
                    "gone": sum(1 for o in offers if o["source"] == name and o["status"] == "gone"),
                    "requests": (last.get(name) or {}).get("requests"),
                    "ok": None if name not in last else bool(last[name]["ok"])})
    return {"sources": out}
