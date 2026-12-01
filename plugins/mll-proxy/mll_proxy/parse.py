# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Pure parsers of what passes through the proxy (core): OpenAI Chat and Anthropic Messages, plain
JSON and SSE. Never raise (a failure is a fixed parse note), never keep text: tool arguments leave as a canonical
string for the caller to hash in memory, reply model/provider are scrubbed, escaped and cut.

Bounds: the tee gives at most `MAX_REPLY` bytes; per tool call at most `MAX_FRAGMENTS` bytes of argument fragments;
at most `MAX_CALLS` calls per reply."""
from __future__ import annotations

import json
import zlib

from modellens.plugin_api import endpoint, scrub, usage_fields

MAX_REPLY = 8 * 1024 * 1024
MAX_REQUEST_PARSE = 8 * 1024 * 1024
MAX_FRAGMENTS = 1024 * 1024
MAX_CALLS = 128
MODEL_CUT = 120
TOOL_CUT = 64
USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")
# fixed parse notes (never the offending text)
NOTES = ("parse_error", "not_json", "too_large", "encoding", "fragments_too_large", "too_many_calls",
         "request_too_large", "request_not_json")


def clean(text, keys, cut: int) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    return endpoint.escape_control(scrub(text, keys))[:cut]


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_args(raw) -> str:
    """Arguments as canonical JSON when they parse, else the raw string (a fragment stream that never closed)."""
    if not isinstance(raw, str):
        return canonical(raw)
    try:
        return canonical(json.loads(raw))
    except (ValueError, RecursionError):
        return raw


def decode(body: bytes, encoding: str | None) -> tuple[bytes | None, str | None]:
    """The tee's bytes decoded (gzip/deflate, bounded), or (None, note)."""
    enc = (encoding or "").strip().lower()
    if enc in ("", "identity"):
        return body, None
    if enc not in ("gzip", "x-gzip", "deflate"):
        return None, "encoding"
    tries = (16 + zlib.MAX_WBITS,) if enc != "deflate" else (zlib.MAX_WBITS, -zlib.MAX_WBITS)
    for wbits in tries:
        try:
            d = zlib.decompressobj(wbits)
            out = d.decompress(body, MAX_REPLY)
            if d.unconsumed_tail:
                return None, "too_large"
            return out, None
        except zlib.error:
            continue
    return None, "encoding"


def parse_request(style: str, body: bytes) -> dict:
    """{model, stream, include_usage, chain_material (canonical text or None), notes}. Never raises."""
    out = {"model": None, "stream": False, "include_usage": False, "chain_material": None, "notes": []}
    try:
        if len(body) > MAX_REQUEST_PARSE:
            out["notes"].append("request_too_large")
            return out
        if not body:
            return out
        try:
            d = json.loads(body)
        except (ValueError, RecursionError):
            out["notes"].append("request_not_json")
            return out
        if not isinstance(d, dict):
            out["notes"].append("request_not_json")
            return out
        out["model"] = d.get("model") if isinstance(d.get("model"), str) else None
        out["stream"] = d.get("stream") is True
        so = d.get("stream_options")
        out["include_usage"] = isinstance(so, dict) and so.get("include_usage") is True
        msgs = d.get("messages") if isinstance(d.get("messages"), list) else []
        if style == "anthropic":
            material = [d.get("system"), msgs[:1]]      # F1: system + the first message: one chain per conversation
        else:
            material = [None, msgs[:1]]                 # OpenAI: the system message, if any, is messages[0]
        if msgs or d.get("system"):
            out["chain_material"] = canonical(material)
    except Exception:  # noqa: BLE001 — never raise
        out["notes"].append("parse_error")
    return out


def _empty() -> dict:
    return {"model": None, "provider": None, "usage": {k: None for k in USAGE_KEYS}, "usage_reported": False,
            "tool_calls": [], "notes": []}


def sse_events(text: str):
    """(event name, data string) per SSE event; multi-line data joined with newlines."""
    name, data = None, []
    for line in text.splitlines():
        if not line:
            if data:
                yield name, "\n".join(data)
            name, data = None, []
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            name = value
        elif field == "data":
            data.append(value)
    if data:
        yield name, "\n".join(data)


class _Calls:
    """Tool calls by key, argument fragments bounded."""

    def __init__(self, notes: list):
        self.calls: dict = {}
        self.notes = notes

    def get(self, key):
        if key not in self.calls:
            if len(self.calls) >= MAX_CALLS:
                if "too_many_calls" not in self.notes:
                    self.notes.append("too_many_calls")
                return None
            self.calls[key] = {"name": None, "frags": [], "size": 0, "whole": None}
        return self.calls[key]

    def add(self, key, frag) -> None:
        c = self.get(key)
        if c is None or not isinstance(frag, str) or not frag:
            return
        if c["size"] + len(frag) > MAX_FRAGMENTS:
            if "fragments_too_large" not in self.notes:
                self.notes.append("fragments_too_large")
            return
        c["frags"].append(frag)
        c["size"] += len(frag)

    def result(self, keys) -> list[dict]:
        out = []
        for c in self.calls.values():
            raw = c["whole"] if c["whole"] is not None else "".join(c["frags"])
            out.append({"name": clean(c["name"], keys, TOOL_CUT) or "?", "args": canonical_args(raw)})
        return out


def _usage_from(d) -> dict:
    return usage_fields(d)


def _merge_usage(into: dict, new: dict) -> None:
    for k in USAGE_KEYS:
        if new.get(k) is not None:
            into[k] = new[k]


def parse_reply(style: str, content_type: str | None, body: bytes, keys=()) -> dict:
    """{model, provider, usage (4 fields), usage_reported, tool_calls [{name, args}], notes}. Never raises."""
    out = _empty()
    try:
        sse = "text/event-stream" in (content_type or "").lower()
        text = body.decode("utf-8", errors="replace")
        if sse:
            _parse_sse(style, text, out, keys)
        else:
            try:
                d = json.loads(text)
            except (ValueError, RecursionError):
                out["notes"].append("not_json")
                return out
            _parse_plain(style, d, out, keys)
        out["usage_reported"] = any(out["usage"][k] is not None for k in USAGE_KEYS)
    except Exception:  # noqa: BLE001 — a parser failure is a note, never touches the forward
        out["notes"].append("parse_error")
    return out


def _who(d, out, keys) -> None:
    if isinstance(d, dict):
        if out["model"] is None:
            out["model"] = clean(d.get("model"), keys, MODEL_CUT)
        if out["provider"] is None:
            out["provider"] = clean(d.get("provider"), keys, MODEL_CUT)


def _parse_plain(style: str, d, out: dict, keys) -> None:
    if not isinstance(d, dict):
        out["notes"].append("not_json")
        return
    _who(d, out, keys)
    _merge_usage(out["usage"], _usage_from(d))
    calls = _Calls(out["notes"])
    if style == "anthropic":
        for i, b in enumerate(d.get("content") if isinstance(d.get("content"), list) else []):
            if isinstance(b, dict) and b.get("type") == "tool_use":
                c = calls.get(i)
                if c is not None:
                    c["name"], c["whole"] = b.get("name"), canonical(b.get("input"))
    else:
        for ci, ch in enumerate(d.get("choices") if isinstance(d.get("choices"), list) else []):
            msg = ch.get("message") if isinstance(ch, dict) else None
            tcs = msg.get("tool_calls") if isinstance(msg, dict) else None
            for ti, tc in enumerate(tcs if isinstance(tcs, list) else []):
                fn = tc.get("function") if isinstance(tc, dict) else None
                if isinstance(fn, dict):
                    c = calls.get((ci, ti))
                    if c is not None:
                        c["name"] = fn.get("name")
                        a = fn.get("arguments")
                        c["whole"] = a if isinstance(a, str) else canonical(a)
    out["tool_calls"] = calls.result(keys)


def _parse_sse(style: str, text: str, out: dict, keys) -> None:
    calls = _Calls(out["notes"])
    for _name, data in sse_events(text):
        if data.strip() == "[DONE]":
            continue
        try:
            d = json.loads(data)
        except (ValueError, RecursionError):
            continue
        if not isinstance(d, dict):
            continue
        if style == "anthropic":
            t = d.get("type")
            idx = d.get("index") if isinstance(d.get("index"), int) else 0
            if t == "message_start" and isinstance(d.get("message"), dict):
                _who(d["message"], out, keys)
                _merge_usage(out["usage"], _usage_from(d["message"]))
            elif t == "message_delta":
                _merge_usage(out["usage"], _usage_from(d))
            elif t == "content_block_start" and isinstance(d.get("content_block"), dict):
                cb = d["content_block"]
                if cb.get("type") == "tool_use":
                    c = calls.get(idx)
                    if c is not None:
                        c["name"] = cb.get("name")
                        if isinstance(cb.get("input"), dict) and cb["input"]:
                            c["whole"] = canonical(cb["input"])
            elif t == "content_block_delta" and isinstance(d.get("delta"), dict):
                dl = d["delta"]
                if dl.get("type") == "input_json_delta" and idx in calls.calls:
                    calls.add(idx, dl.get("partial_json"))
        else:
            _who(d, out, keys)
            if isinstance(d.get("usage"), dict):
                _merge_usage(out["usage"], _usage_from(d))
            for ch in d.get("choices") if isinstance(d.get("choices"), list) else []:
                if not isinstance(ch, dict):
                    continue
                delta = ch.get("delta")
                tcs = delta.get("tool_calls") if isinstance(delta, dict) else None
                for tc in tcs if isinstance(tcs, list) else []:
                    if not isinstance(tc, dict):
                        continue
                    key = (ch.get("index") if isinstance(ch.get("index"), int) else 0,
                           tc.get("index") if isinstance(tc.get("index"), int) else 0)
                    c = calls.get(key)
                    fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                    if c is not None:
                        if fn.get("name"):
                            c["name"] = fn["name"]
                        calls.add(key, fn.get("arguments"))
    out["tool_calls"] = calls.result(keys)

