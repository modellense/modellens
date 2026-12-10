# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.59.0: text provenance signals in the chat replies a probe already receives (no extra request).

Stored: counts, code points (U+XXXX) and the names of headers or JSON keys only; never reply text, never the text tag
characters spell, never a header or field value other than true/false.

What a probe can see, and what it cannot (read 2026-12-10):

* A declared watermark. xAI's API sends `x-watermark: true` on a text reply generated with its watermark
  (docs.x.ai, Advanced API usage: Watermarking). Any other response header or JSON key naming a watermark,
  provenance, C2PA or SynthID is recorded as seen, never interpreted.
* Invisible characters in the reply text: zero-width characters, word joiners, bidi controls, Unicode tag characters
  (which can spell out hidden ASCII) and stray variation selectors. No major provider documents marking text this
  way (OpenAI, Anthropic and xAI each say their text watermark adds no characters), but a gateway, wrapper or
  self-hosted server can, and some guides still call them "AI watermarks". Their legitimate uses are left out: a
  zero-width joiner inside an emoji sequence, a variation selector after an emoji or keycap, tag characters in a
  subdivision flag.
* Typographic spaces (no-break, narrow no-break, thin, ...) are counted apart and are never a watermark signal:
  some models emit U+202F as a plain typographic habit (OpenAI developer forum, GPT-5 outputs).

Not measured: statistical (token-choice) watermarks, which carry the signal in word choice: OpenAI's textGrain
(opt-in per project or organization, "Text provenance"), SynthID-Text (Google Gemini; xAI), and Anthropic's
SynthID-style mark. Their detectors need the provider's secret key and a few hundred tokens of text, and key-less
presence tests need thousands of controlled samples, so a probe's few short replies say nothing either way. A reply
with no signal here is not evidence that the endpoint does not watermark.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

FIELD = "deployment.text_provenance"
SOURCE = "measure:provenance"
CONFIDENCE = 0.5
NOTE = ("from the probe's own chat replies (evidence only); statistical watermarks (OpenAI textGrain, SynthID-Text, "
        "Anthropic's) add no characters and need the provider's key: not measured, and no signal here does not mean "
        "no watermark")

WATERMARK_HEADER = "x-watermark"          # xAI: `true` = this reply was generated with the watermark
NAME_RE = re.compile(r"watermark|provenance|c2pa|synthid|text[-_]?grain", re.I)
MAX_NAMED = 8                             # header and JSON names kept
VALUE_CUT = 60
MAX_DEPTH = 4

# invisible characters, by kind
ZERO_WIDTH = {0x200B: "ZWSP", 0x200C: "ZWNJ", 0x200D: "ZWJ", 0x2060: "WJ", 0xFEFF: "ZWNBSP",
              0x180E: "MVS", 0x2061: "FA", 0x2062: "IT", 0x2063: "IS", 0x2064: "IP", 0x034F: "CGJ"}
BIDI = set(range(0x202A, 0x202F)) | set(range(0x2066, 0x206A)) | {0x200E, 0x200F, 0x061C}
TAG_LO, TAG_HI, TAG_CANCEL, BLACK_FLAG = 0xE0000, 0xE007F, 0xE007F, 0x1F3F4
VS = set(range(0xFE00, 0xFE10)) | set(range(0xE0100, 0xE01F0))
KEYCAP = 0x20E3
# review m8: the soft hyphen (U+00AD) is ordinary hyphenation (German, Dutch): counted here, never a signal
TYPO_SPACES = {0x00A0, 0x00AD, 0x202F, 0x205F, 0x3000, *range(0x2000, 0x200B)}
KINDS = ("zero_width", "bidi", "tag", "variation_selector")


def _emojiish(ch: str | None) -> bool:
    """A character a ZWJ or variation selector legitimately follows or joins: a symbol, or anything outside the
    Latin, Greek and Cyrillic blocks (CJK ideographs take ideographic variation selectors)."""
    if not ch:
        return False
    o = ord(ch)
    return o >= 0x2000 or unicodedata.category(ch) in ("So", "Sk", "Sm") or o in (0x00A9, 0x00AE)


def _joiner_ok(prev: str | None, nxt: str | None) -> bool:
    """ZWJ/ZWNJ between two non-ASCII letters or symbols (emoji sequences; Persian, Indic scripts)."""
    return bool(prev and nxt) and ord(prev) > 0x7F and ord(nxt) > 0x7F


def scan(text: Any) -> dict:
    """Counts of invisible characters by kind (`KINDS`), typographic spaces, the code points seen (U+XXXX, at most
    MAX_NAMED) and how many tag characters spell printable ASCII (the text itself is never kept). Never raises; a
    non-string counts nothing."""
    out: dict[str, Any] = {k: 0 for k in KINDS}
    out["typographic_spaces"] = 0
    seen: dict[str, int] = {}
    hidden = 0
    if not isinstance(text, str):
        out["cp_counts"], out["code_points"], out["hidden_chars"] = {}, [], 0
        return out
    n = len(text)
    in_flag = False
    for i, ch in enumerate(text):
        o = ord(ch)
        prev = text[i - 1] if i else None
        nxt = text[i + 1] if i + 1 < n else None
        kind = None
        if o in TYPO_SPACES:
            out["typographic_spaces"] += 1
            continue
        if TAG_LO <= o <= TAG_HI:
            if prev is not None and ord(prev) == BLACK_FLAG:
                in_flag = True
            if in_flag:                                 # a subdivision flag: black flag, tags, cancel tag
                if o == TAG_CANCEL:
                    in_flag = False
                continue
            kind = "tag"
            if 0xE0020 <= o <= 0xE007E:
                hidden += 1
        elif o in (0x200C, 0x200D):
            if not _joiner_ok(prev, nxt):
                kind = "zero_width"
        elif o in ZERO_WIDTH:
            if not (o == 0xFEFF and i == 0):            # a leading byte-order mark is an encoding habit
                kind = "zero_width"
        elif o in BIDI:
            kind = "bidi"
        elif o in VS:
            stray = not _emojiish(prev) and not (nxt is not None and ord(nxt) == KEYCAP)
            run = prev is not None and ord(prev) in VS
            if stray or run:
                kind = "variation_selector"
        else:
            in_flag = False
        if kind:
            out[kind] += 1
            cp = f"U+{o:04X}"
            seen[cp] = seen.get(cp, 0) + 1
    out["cp_counts"] = seen
    out["code_points"] = _top(seen)
    out["hidden_chars"] = hidden
    return out


def _top(counts: dict) -> list[str]:
    """The code points seen most often (ties by code point), at most MAX_NAMED."""
    return sorted(counts, key=lambda c: (-counts[c], c))[:MAX_NAMED]


def _clean(v: Any, cut: int = VALUE_CUT, key: str | None = None) -> str:
    """Server-supplied text: scrubbed (with the key in use, review m1), escaped, cut (the API-text rule)."""
    from . import secrets
    from .detectors.endpoint import escape_control
    return escape_control(secrets.scrub(str(v), [key] if key else ()))[:cut]


def _flag(v: Any) -> str:
    """A named header's or field's value as kept: true/false when it says so, else only its kind (never the value)."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str) and v.strip().lower() in ("true", "false"):
        return v.strip().lower()
    return "(object)" if isinstance(v, (dict, list)) else "(value not kept)"


def _named_keys(data: Any, path: str = "", depth: int = 0, out: list | None = None, key: str | None = None) -> list:
    """JSON paths (a.b[0].c) of keys naming a watermark or provenance, with `_flag` of their value."""
    out = [] if out is None else out
    if depth > MAX_DEPTH or len(out) >= MAX_NAMED:
        return out
    if isinstance(data, dict):
        for k, v in data.items():
            p = f"{path}.{k}" if path else str(k)
            if NAME_RE.search(str(k)):
                out.append({"name": _clean(p, key=key), "value": _flag(v)})
                if len(out) >= MAX_NAMED:
                    return out
            elif isinstance(v, (dict, list)):
                _named_keys(v, p, depth + 1, out, key)
    elif isinstance(data, list):
        for j, v in enumerate(data[:4]):
            _named_keys(v, f"{path}[{j}]", depth + 1, out, key)
    return out


def observe(tally: dict, headers: Any, data: Any, text: Any, key: str | None = None) -> None:
    """Add one successful chat reply to `tally` (a ChatClient's in-memory dict). Never raises."""
    try:
        # a name is scrubbed as the server sent it, then lower-cased (a mixed-case key stays masked)
        h = {_clean(k, cut=10**6, key=key).lower(): str(v) for k, v in (headers or {}).items()}
        tally["replies"] = tally.get("replies", 0) + 1
        tally["chars"] = tally.get("chars", 0) + (len(text) if isinstance(text, str) else 0)
        wm = h.get(WATERMARK_HEADER)
        if wm is not None:
            state = "true" if wm.strip().lower() == "true" else "other"      # never `key`
            hdr = tally.setdefault("header", {})
            hdr[state] = hdr.get(state, 0) + 1
        names = tally.setdefault("named", [])
        for name, value in h.items():
            if name != WATERMARK_HEADER and NAME_RE.search(name):
                item = {"name": "header " + _clean(name, key=key), "value": _flag(value)}
                if item not in names and len(names) < MAX_NAMED:
                    names.append(item)
        for item in _named_keys(data, key=key):
            item = {"name": "body " + item["name"], "value": item["value"]}
            if item not in names and len(names) < MAX_NAMED:
                names.append(item)
        s = scan(text)
        inv = tally.setdefault("invisible", {k: 0 for k in KINDS})
        for k in KINDS:
            inv[k] += s[k]
        if any(s[k] for k in KINDS):
            tally["replies_with_invisible"] = tally.get("replies_with_invisible", 0) + 1
        tally["typographic_spaces"] = tally.get("typographic_spaces", 0) + s["typographic_spaces"]
        cps = tally.setdefault("cp_counts", {})
        for cp, c in s["cp_counts"].items():
            cps[cp] = cps.get(cp, 0) + c
        if s["hidden_chars"]:
            tally["hidden_chars"] = tally.get("hidden_chars", 0) + s["hidden_chars"]
    except Exception:          # a reading never fails a probe
        return


def result(tally: dict) -> str:
    """One word for what the replies showed: declared, invisible, named, or none."""
    if (tally.get("header") or {}).get("true"):
        return "declared"
    if tally.get("replies_with_invisible"):
        return "invisible"
    if tally.get("named"):
        return "named"
    return "none"


def evidence(tally: dict):
    """The field for a run with at least one scanned reply, else None (the stored one stays)."""
    if not tally or not tally.get("replies"):
        return None
    from .schemas import Evidence
    v: dict[str, Any] = {"result": result(tally), "replies": tally["replies"], "chars": tally.get("chars", 0)}
    for k in ("header", "invisible", "replies_with_invisible", "hidden_chars", "typographic_spaces", "named"):
        if tally.get(k):
            v[k] = tally[k]
    if tally.get("cp_counts"):
        v["code_points"] = _top(tally["cp_counts"])
    if not any((v.get("invisible") or {}).values()):
        v.pop("invisible", None)
    v["statistical"] = "not measured"
    return Evidence(field=FIELD, value=v, confidence=CONFIDENCE, source=SOURCE, note=NOTE)


RESULT_TEXT = {
    "declared": "the provider declares a watermark (x-watermark: true)",
    "invisible": "invisible characters in the reply text",
    "named": "a header or field names a watermark or provenance",
    "none": "no header or character signal",
}


def line(value: Any, evidence_mode: bool = False) -> list[str]:
    """`show`'s line, or [] for a profile without the field."""
    if not isinstance(value, dict):
        return []
    from .detectors.endpoint import escape_control as esc
    res = str(value.get("result") or "none")
    parts = [RESULT_TEXT.get(res, esc(res))]
    hdr = value.get("header") if isinstance(value.get("header"), dict) else {}
    n = value.get("replies")
    if hdr.get("true"):
        parts.append(f"x-watermark: true on {hdr['true']} of {n} replies")
    inv = value.get("invisible") if isinstance(value.get("invisible"), dict) else {}
    found = [f"{k.replace('_', ' ')} {c}" for k, c in inv.items() if isinstance(c, int) and c > 0]
    if found:
        cps = value.get("code_points") if isinstance(value.get("code_points"), list) else []
        parts.append(", ".join(found) + (f" ({', '.join(esc(str(c)) for c in cps)})" if cps else "") +
                     f" in {value.get('replies_with_invisible', '?')} of {n} replies")
    lines = [f"  text provenance: {' · '.join(parts)}; statistical watermarks not measured (evidence only)"]
    if evidence_mode:
        if isinstance(value.get("hidden_chars"), int) and value["hidden_chars"]:
            lines.append(f"    tag characters spelling ASCII: {value['hidden_chars']} (the text is not kept)")
        for item in value.get("named") or []:
            if isinstance(item, dict):
                lines.append(f"    named: {esc(str(item.get('name')))} = {esc(str(item.get('value')))}")
        if value.get("typographic_spaces"):
            lines.append(f"    typographic spaces: {value['typographic_spaces']} (not a watermark signal)")
    return lines
