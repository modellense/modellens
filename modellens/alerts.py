# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.53.0: the alert a drift sweep records in the catalogue's `alerts`
table, and the document that is stored and (optionally) delivered byte for byte.

The document is an allow-list: counts, the command, the schedule, and per row the profile ID, its name (scrubbed →
escaped → cut 80), the endpoint's host name only, the row's result, severity, signal names and up to 8 changes (each value
scrubbed → escaped → cut 120). Never the key, a key alias, a URL path or query, a header, a prompt, a reply, an evidence
note, provider error text, a route preference, the DB or home path. Every value is scrubbed with the key in use and each
webhook header value; the encoded bytes then pass a leftover check (`leftover`) or nothing is stored or sent."""
from __future__ import annotations

import json

from . import secrets

NOTIFY_ON = ("major", "change", "any")
MAX_ROWS, MAX_CHANGES = 50, 8
NAME_CHARS, VALUE_CHARS = 80, 120
MAX_BYTES = 64 * 1024
DOC_FIELDS = ("mll_alert", "id", "kind", "at", "mll", "command", "schedule", "counts", "exit", "result", "error_kind",
              "rows", "truncated", "text")
ROW_FIELDS = ("id", "name", "host", "result", "severity", "signals", "changes")
COUNT_KEYS = ("profiles", "changed", "major", "minor", "not_served", "failed", "stopped", "not_run")
ERROR_KINDS = ("lock", "store", "refused", "cost", "failed")
ROW_RESULT = {"drift": "changed", "not served": "not served", "error": "failed", "stopped": "stopped"}


class AlertRefused(Exception):
    """The document could not be made safe (a secret shape survived): nothing stored, nothing sent."""


def clean(value, n: int, keys=()) -> str:
    """One value for the document: scrubbed (with the key and header values), escaped, cut."""
    from .detectors.endpoint import escape_control
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    text = escape_control(secrets.scrub(text, keys))
    return text[:n]


def leftover(data: bytes, keys=()) -> bool:
    """True when a secret shape, a header form, a registered secret or one of `keys` is still in the bytes."""
    text = data.decode("utf-8", errors="replace")
    if secrets.scrub(text, keys) != text:
        return True
    return any(k and len(k) >= secrets.MIN_KEY and k in text for k in keys)


def counts(rows) -> dict:
    c = dict.fromkeys(COUNT_KEYS, 0)
    c["profiles"] = len(rows)
    for r in rows:
        if r.status == "drift":
            c["changed"] += 1
        elif r.status == "not served":
            c["not_served"] += 1
        elif r.status == "error":
            c["failed"] += 1
        elif r.status == "stopped":
            c["stopped"] += 1
        elif r.status == "not run":
            c["not_run"] += 1
        sev = _severity(r)
        if sev == "major":
            c["major"] += 1
        elif sev == "minor":
            c["minor"] += 1
    return c


def _severity(row) -> str | None:
    if row.status != "drift" or row.result is None:
        return None
    return row.result.severity


def meets(notify_on: str, c: dict, error_kind: str | None) -> bool:
    """S8: `major` = a major change, a not-served row, a failed row or an error run; `change` = also any change row;
    `any` = every run."""
    if notify_on == "any" or error_kind is not None:
        return True
    hit = c["major"] or c["not_served"] or c["failed"]
    if notify_on == "change":
        hit = hit or c["changed"]
    return bool(hit)


def result_of(c: dict, error_kind: str | None) -> str:
    if error_kind is not None:
        return "error"
    if c["changed"] or c["not_served"]:
        return "changed"
    return "error" if c["failed"] else "ok"


def worst_severity(c: dict, error_kind: str | None) -> str | None:
    if error_kind is None and (c["major"] or c["not_served"] or c["failed"]):
        return "major"
    if error_kind is None and c["minor"]:
        return "minor"
    return None


def text_of(kind: str, command: str, c: dict, error_kind: str | None) -> str:
    """Counts and the command only."""
    if kind == "test":
        return f"ModelLens test alert — {command}"
    if error_kind is not None:
        return f"ModelLens drift: error ({error_kind}) — {command}"
    return (f"ModelLens drift: {c['changed']} of {c['profiles']} changed ({c['major']} major), {c['not_served']} not "
            f"served, {c['failed']} failed — {command}")


def _row(r, hosts: dict, keys) -> dict:
    res = r.result
    changes = [ch for ch in (res.changes if res is not None else []) if isinstance(ch, dict)]
    return {"id": clean(r.pid, 12, keys), "name": clean(r.name or "", NAME_CHARS, keys),
            "host": clean(hosts.get(r.pid) or "", 253, keys) or None, "result": ROW_RESULT.get(r.status, r.status),
            "severity": _severity(r),
            "signals": [clean(s, VALUE_CHARS, keys) for s in dict.fromkeys(str(ch.get("signal")) for ch in changes)],
            "changes": [{"signal": clean(str(ch.get("signal")), VALUE_CHARS, keys),
                         "from": clean(ch.get("from"), VALUE_CHARS, keys),
                         "to": clean(ch.get("to"), VALUE_CHARS, keys)} for ch in changes[:MAX_CHANGES]]}


def document(aid: int, *, kind: str, at: str, command: str, schedule: str | None, rows, hosts: dict, exit_: int,
             error_kind: str | None, keys=()) -> dict:
    """The alert document (allow-list, S7). Rows: changed, not served, failed and stopped ones, ≤ MAX_ROWS, then cut by
    whole rows until the encoding fits MAX_BYTES (`truncated`)."""
    from . import __version__
    keys = tuple(k for k in keys if k)
    c = counts(rows)
    listed = [r for r in rows if r.status in ROW_RESULT]
    shown = [_row(r, hosts, keys) for r in listed[:MAX_ROWS]]
    doc = {"mll_alert": 1, "id": aid, "kind": kind, "at": at, "mll": __version__, "command": clean(command, 200, keys),
           "schedule": schedule, "counts": c, "exit": exit_, "result": result_of(c, error_kind),
           "error_kind": error_kind, "rows": shown, "truncated": len(listed) > len(shown),
           "text": clean(text_of(kind, command, c, error_kind), 400, keys)}
    while len(encode(doc)) > MAX_BYTES and doc["rows"]:
        doc["rows"].pop()
        doc["truncated"] = True
    return doc


def encode(doc: dict) -> bytes:
    return json.dumps(doc, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def build(doc: dict, keys=()) -> bytes:
    """The bytes to store and send, or AlertRefused when the leftover check finds a secret shape."""
    data = encode(doc)
    if leftover(data, tuple(k for k in keys if k)):
        raise AlertRefused("the alert document still held a secret-shaped value after scrubbing")
    return data
