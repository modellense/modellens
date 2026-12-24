# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`mll triage` (v0.30.0): rank stored endpoint profiles by written rules. No request is sent and
nothing is written; the ranking says where to look first, never what a provider is or does.

RULES is the one table (printed by `mll triage --rules`): tier 1 exposures, tier 2 measured contradictions, tier 3
claims and minor drift (v0.51.0). Within a tier: highest confidence, then newest date, then ID. Profiles with nothing
to rank are counted only.
"""
from __future__ import annotations

from typing import Any

from .schemas import ModelProfile

INTERMITTENT = "deployment.drift_intermittent"
# (tier, kind, what puts a profile there); a kind's items come from the stored indicators (`show`'s Indicators block)
# or, for "drift", from the latest drift check's stored record
RULES: tuple[tuple[int, str, str], ...] = (
    (1, "exposure", "a plugin reported an exposure of this endpoint (exposure.findings)"),
    (2, "passthrough", "first-party traits of a vendor the served id does not name"),
    (2, "routing", "the router served or listed something the route preference did not ask for"),
    (2, "drift", "the latest drift check found a major change from the baseline (deployment.drift; a record stored "
                 "before 0.51.0 counts as major), or an intermittent one (deployment.drift_intermittent)"),
    (3, "listing_contradiction", "the listing contradicts a measurement or itself (a claim)"),
    (3, "price_below_reference", "the listed price is below half the creator's published price (reference data; a "
                                 "claim compared with a claim)"),                                     # v0.31.0
    (3, "drift (minor)", "the latest drift check found minor changes only (system fingerprint, host, server, sampling "
                         "control, service probes, or the listed context size "
                         "or expiry date)"),                                                   # v0.51.0, v0.70.0
)
TIER = {kind: tier for tier, kind, _ in RULES}


def items_of(p: ModelProfile) -> list[dict]:
    """(kind, tier, confidence, source, date) per item of a profile that a rule names."""
    out: list[dict] = []
    for x in p.get("deployment.rogue_indicators") or []:
        if not isinstance(x, dict):
            continue
        kind = str(x.get("kind"))
        conf = x.get("confidence") if isinstance(x.get("confidence"), (int, float)) else 0.0
        if kind in TIER:
            out.append({"kind": kind, "tier": TIER[kind], "confidence": float(conf), "source": str(x.get("source")),
                        "date": str(x.get("date") or "")})
    d = p.fields.get("deployment.drift")
    if d is not None and isinstance(d.value, list) and d.value:
        dates = [str(c.get("measured_at") or "") for c in d.value if isinstance(c, dict)]
        minor = all(isinstance(c, dict) and c.get("severity") == "minor" for c in d.value)   # v0.51.0 (D4)
        kind = "drift (minor)" if minor else "drift"
        out.append({"kind": kind, "tier": TIER[kind], "confidence": float(d.confidence),
                    "source": d.sources[0] if d.sources else "", "date": max(dates, default="")})
    i = p.fields.get(INTERMITTENT)
    if i is not None and isinstance(i.value, dict) and i.value:
        out.append({"kind": "drift", "tier": TIER["drift"], "confidence": float(i.confidence),
                    "source": i.sources[0] if i.sources else "", "date": str(p.get("deployment.drift_checked_at") or "")})
    return out


def rank(profiles: list[ModelProfile]) -> tuple[list[dict], int]:
    """(ranked rows, the number of profiles with nothing to rank)."""
    rows, quiet = [], 0
    for p in profiles:
        items = items_of(p)
        if not items:
            quiet += 1
            continue
        tier = min(x["tier"] for x in items)
        top = [x for x in items if x["tier"] == tier]
        why = list(dict.fromkeys(f"{x['kind']} [{x['source']}]" for x in top))
        rows.append({"id": p.id, "name": str(p.get("identity.name") or ""), "tier": tier,
                     "confidence": round(max(x["confidence"] for x in top), 3),
                     "date": max(x["date"] for x in top), "why": why,
                     "kinds": sorted({x["kind"] for x in items}, key=lambda k: (TIER[k], k))})
    rows.sort(key=lambda r: r["id"])
    rows.sort(key=lambda r: r["date"], reverse=True)          # stable: ties keep the ID order
    rows.sort(key=lambda r: (r["tier"], -r["confidence"]))
    for n, r in enumerate(rows, 1):
        r["rank"] = n
    return rows, quiet


def rules_doc() -> list[dict[str, Any]]:
    return [{"tier": t, "kind": k, "rule": d} for t, k, d in RULES]
