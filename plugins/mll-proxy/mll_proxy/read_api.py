# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""0.1.4 (mll-gui 0.20.0, review M6/m6): the read-only accessor other plugins use (`lens.ext["proxy"].read_api`).

Every call opens the store read-only (`store.open_ro`, nothing created) and closes it; nothing raises: a missing store
reads as empty, an unreadable one as `{"error": "<Type>"}`. Request rows are allow-listed: never a chain or argument
hash (`chain`, `args_hash`)."""
from __future__ import annotations

from . import SESSION_RE, __version__, report as _report, store as _store

READ_API = 1
version = __version__
SESSION_PATTERN = SESSION_RE.pattern
REQUEST_FIELDS = ("id", "ts", "ms", "first_byte_ms", "method", "status", "outcome", "reason", "path", "stream",
                  "include_usage", "model", "reply_model", "reply_provider", "input_tokens", "output_tokens",
                  "cache_read_tokens", "cache_write_tokens", "usage_reported", "tool_calls", "notes")
LIMIT_MAX = 200


def _con():
    return _store.open_ro()


def sessions() -> dict:
    try:
        con = _con()
        if con is None:
            return {"sessions": []}
        try:
            return {"sessions": _store.sessions(con)}
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}


def report(sid: str, lens=None) -> dict:
    """{"report": the `mll proxy report --json` document, or None for an unknown session}."""
    if not isinstance(sid, str) or not SESSION_RE.fullmatch(sid):
        return {"report": None}
    try:
        con = _con()
        if con is None:
            return {"report": None}
        try:
            return {"report": _report.build(con, sid, _report.cost_api(lens) if lens is not None else None)}
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}


def requests(sid: str, after: int = 0, limit: int = LIMIT_MAX) -> dict:
    """Request rows of `sid` with id > `after`, oldest first, at most `limit` (≤ 200), each with `tools` [{name,
    repeat}]; `last` = the newest id returned (else `after`)."""
    after = after if isinstance(after, int) and not isinstance(after, bool) and after >= 0 else 0
    limit = max(1, min(LIMIT_MAX, limit if isinstance(limit, int) and not isinstance(limit, bool) else LIMIT_MAX))
    if not isinstance(sid, str) or not SESSION_RE.fullmatch(sid):
        return {"rows": [], "last": after}
    try:
        con = _con()
        if con is None:
            return {"rows": [], "last": after}
        try:
            rows = [{k: r[k] for k in REQUEST_FIELDS} for r in con.execute(
                f"SELECT {', '.join(REQUEST_FIELDS)} FROM proxy_request WHERE session=? AND id>? ORDER BY id LIMIT ?",
                (sid, after, limit))]
            if rows:
                ids = [r["id"] for r in rows]
                tools: dict[int, list] = {}
                for t in con.execute(f"SELECT request_id, name, repeat FROM proxy_tool_call WHERE session=? AND "
                                     f"request_id BETWEEN ? AND ? ORDER BY rowid", (sid, ids[0], ids[-1])):
                    tools.setdefault(t["request_id"], []).append({"name": t["name"], "repeat": bool(t["repeat"])})
                for r in rows:
                    r["tools"] = tools.get(r["id"], [])
            return {"rows": rows, "last": rows[-1]["id"] if rows else after}
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return {"error": type(exc).__name__}
