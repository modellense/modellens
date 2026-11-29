# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.39.0 (plan v0.39.0 C3, review minor 4): the request bodies `ChatClient.converse` sends for text-only turns. Run
as a script (`python tests/chat_bodies_capture.py OUT.json`): the golden `tests/golden/chat-bodies-v0.36.0.json` was
written by this file against the 0.36.0 `converse` (before the media change); `tests/test_v0390_media.py` runs `cases()`
against the current code and compares. Uses only names that exist in 0.36.0."""
from __future__ import annotations

import json
import sys

from modellens.detectors import endpoint as ep

MSGS3 = [{"role": "user", "content": "one"}, {"role": "assistant", "content": "echo 1: one"},
         {"role": "user", "content": "two ü ’"}]
CASES = [
    # name, style, temperature_ok, thinking_mode, route_pref, messages, system, max_tokens, temperature
    ("openai-plain", "openai", None, None, None, [{"role": "user", "content": "hi"}], None, 1024, None),
    ("openai-system-temp", "openai", None, None, None, MSGS3, "be brief", 77, 0.7),
    ("openai-temp-rejected", "openai", False, None, None, MSGS3, None, 1024, 0.7),
    ("openai-route", "openai", True, None, {"order": ["acme"], "allow_fallbacks": False},
     [{"role": "user", "content": "hi"}], "s", 16, 1.0),
    ("anthropic-plain", "anthropic", None, None, None, [{"role": "user", "content": "hi"}], None, 1024, None),
    ("anthropic-system-temp", "anthropic", None, None, None, MSGS3, "be brief", 77, 0.2),
    ("anthropic-disabled", "anthropic", None, "disabled", None, MSGS3, "s", 50, None),
    ("anthropic-budget", "anthropic", None, "budget", None, MSGS3, None, 50, 0.5),
]


def cases() -> dict:
    out = {}
    for name, style, tok, mode, pref, msgs, system, mt, temp in CASES:
        seen: list = []

        def transport(method, url, headers, body, seen=seen, style=style, **kw):
            seen.append({"method": method, "path": url[len("http://stub/v1"):], "body": body})
            if style == "anthropic":
                return 200, {}, {"type": "message", "model": "m", "content": [{"type": "text", "text": "ok"}],
                                 "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 1}}
            return 200, {}, {"model": "m", "choices": [{"message": {"role": "assistant", "content": "ok"},
                                                        "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        c = ep.ChatClient("http://stub/v1", "MODEL", style, "sk-test", transport, temperature_ok=tok,
                          thinking_mode=mode, route_pref=pref)
        c.converse([dict(m) for m in msgs], system=system, max_tokens=mt, temperature=temp)
        out[name] = seen
    return out


if __name__ == "__main__":
    doc = {"_note": "v0.36.0 ChatClient.converse request bodies (text only), captured before the v0.39.0 media change",
           "cases": cases()}
    with open(sys.argv[1], "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True, ensure_ascii=False)
        f.write("\n")
