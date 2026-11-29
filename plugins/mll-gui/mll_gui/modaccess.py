# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-modify through its extension, in-process and read-only (plan mll-gui 0.2.0 §4, revisions M3, m6; owner D1).
Capability, not version: `getattr(lens.ext.get("modify"), "read_api", None)` returning an object with
`READ_API >= 1`. The version string is shown in messages only. Nothing here raises: a missing or broken accessor is
`(None, reason)`."""
from __future__ import annotations

MIN_MODIFY = "0.1.5"
NEEDED = "mll-modify 0.1.5 or later is needed for the Modify tab (loaded: {v})"


def ext_of(lens):
    exts = getattr(lens, "ext", None)
    return exts.get("modify") if isinstance(exts, dict) else None


def version_from_tree(tree) -> str | None:
    for g in tree or []:
        if any(c.get("plugin") == "modify" for c in g.get("commands", [])):
            parts = str(g.get("group", "")).split()
            return parts[-1] if len(parts) > 1 else None
    return None


def accessor(lens, tree=None):
    """(read_api object, None) or (None, reason)."""
    ext = ext_of(lens)
    if ext is None:
        return None, "mll-modify is not loaded"
    f = getattr(ext, "read_api", None)
    if f is None:
        return None, NEEDED.format(v=version_from_tree(tree) or "unknown")
    try:
        ra = f()
        level = getattr(ra, "READ_API", 0)
        ok = isinstance(level, int) and not isinstance(level, bool) and level >= 1
    except Exception:  # noqa: BLE001 — a broken accessor degrades the tab, never the server
        return None, "mll-modify's read accessor failed"
    if not ok:
        return None, NEEDED.format(v=version_from_tree(tree) or "unknown")
    return ra, None


def status(lens, tree=None) -> dict:
    ra, why = accessor(lens, tree)
    loaded = ext_of(lens) is not None
    version = None
    if ra is not None:
        version = str(getattr(ra, "version", "") or "") or None
    elif loaded:
        version = version_from_tree(tree)
    return {"loaded": loaded, "version": version, "min_version": MIN_MODIFY, "ok": ra is not None,
            "read_api": getattr(ra, "READ_API", None) if ra is not None else None, "reason": why}
