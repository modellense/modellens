# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-proxy through its extension, in-process and read-only (as `modaccess`).
Capability, not version: `getattr(lens.ext.get("proxy"), "read_api", None)` returning an object with `READ_API >= 1`.
The version string is shown in messages only. Nothing here raises: a missing or broken accessor is `(None, reason)`.
mll-gui never imports `mll_proxy`: the session-name rule comes from `read_api.SESSION_PATTERN`, else the copy below
(pinned equal to mll-proxy's `SESSION_RE` by a test)."""
from __future__ import annotations

import re

MIN_PROXY = "0.1.4"
NOT_LOADED = "mll-proxy is not loaded (install it with the `proxy` extra) — the Proxy view needs it"
NEEDED = "the Proxy view needs mll-proxy 0.1.4 or later (loaded: {v})"
FAILED = "mll-proxy's read accessor failed"
SESSION_PATTERN = r"[a-z0-9][a-z0-9_-]{0,39}"           # = mll_proxy.SESSION_RE.pattern (test-pinned fallback)


def ext_of(lens):
    exts = getattr(lens, "ext", None)
    return exts.get("proxy") if isinstance(exts, dict) else None


def version_from_tree(tree) -> str | None:
    for g in tree or []:
        if any((c.get("path") or [None])[0] == "proxy" for c in g.get("commands", [])):
            parts = str(g.get("group", "")).split()
            return parts[-1] if len(parts) > 1 else None
    return None


def accessor(lens, tree=None):
    """(read_api object, None) or (None, reason)."""
    ext = ext_of(lens)
    if ext is None:
        return None, NOT_LOADED
    f = getattr(ext, "read_api", None)
    if not callable(f):
        return None, NEEDED.format(v=version_from_tree(tree) or "unknown")
    try:
        ra = f()
        level = getattr(ra, "READ_API", 0)
        ok = isinstance(level, int) and not isinstance(level, bool) and level >= 1
    except Exception:  # noqa: BLE001 — a broken accessor degrades the view, never the server
        return None, FAILED
    if not ok:
        return None, NEEDED.format(v=version_from_tree(tree) or "unknown")
    return ra, None


def session_re(ra) -> re.Pattern:
    """The session-name rule: mll-proxy's own pattern when its accessor gives a usable one, else the copy."""
    pat = getattr(ra, "SESSION_PATTERN", None) if ra is not None else None
    if isinstance(pat, str) and 0 < len(pat) <= 200:
        try:
            return re.compile(pat)
        except re.error:
            pass
    return re.compile(SESSION_PATTERN)


def status(lens, tree=None) -> dict:
    ra, why = accessor(lens, tree)
    loaded = ext_of(lens) is not None
    version = None
    if ra is not None:
        version = str(getattr(ra, "version", "") or "") or None
    elif loaded:
        version = version_from_tree(tree)
    return {"loaded": loaded, "version": version, "min_version": MIN_PROXY, "ok": ra is not None, "reason": why}
