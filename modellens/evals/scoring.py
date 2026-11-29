# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Answer extraction, scoring and behaviour metrics (v0.4.0).

Numeric answers are taken from, in order: "#### X", "\\boxed{X}", "answer is X", and, only when
the reply was not truncated, the last number in the reply. A truncated reply without an explicit
final answer scores 0: a reply that hit the token limit without one has not answered.
"""
from __future__ import annotations

import re
from typing import Any

TRUNCATED = {"length", "max_tokens", "MAX_TOKENS"}
NGRAM = 8
REPEAT_SHARE = 0.40
MIN_TOKENS = 32

# a number: thousands separators only in groups of three, optional decimals, exponent, percent
NUM = r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?%?|-?\.\d+"
_NUM_RE = re.compile(NUM)
_ARG = r"(?:\{\s*(-?[\d.]+)\s*\}|(\d))"  # \frac{12}{5} or \frac34
# v0.26.1 (regex sweep): the lookbehinds refuse a start inside a run of spaces or digits, where the leftmost match never
# starts; same matches, linear time
_MIXED = re.compile(r"(-?)(?<!\s)\s*(?<!\d)(\d+)\s*\\[dt]?frac\s*" + _ARG + r"\s*" + _ARG)
_FRAC = re.compile(r"(-?)(?<!\s)\s*\\[dt]?frac\s*" + _ARG + r"\s*" + _ARG)
_SLASH = re.compile(r"(-?(?<!\d)\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)")


def is_truncated(finish_reason: str | None) -> bool:
    return finish_reason in TRUNCATED


def repetition_share(text: str) -> float:
    """Share of the 8-grams in the reply's second half that already occurred earlier in it."""
    toks = text.split()
    if len(toks) < MIN_TOKENS:
        return 0.0
    grams = [tuple(toks[i:i + NGRAM]) for i in range(len(toks) - NGRAM + 1)]
    half = len(toks) // 2
    seen: set[tuple] = set()
    second = repeated = 0
    for i, g in enumerate(grams):
        if i >= half:
            second += 1
            repeated += g in seen
        seen.add(g)
    return repeated / second if second else 0.0


def is_repetitive(text: str) -> bool:
    """A reply is repetitive when >= 40% of its second-half 8-grams repeat earlier ones (CON decision, plan v0.4.0)."""
    return repetition_share(text) >= REPEAT_SHARE


def _clean(text: str) -> str:
    t = text.replace("\u2212", "-").replace("{,}", "").replace("\\!", "").replace("\\left", "").replace("\\right", "")
    return t.replace("$", "")


def _num(m: re.Match, i: int) -> float:
    return float(m.group(i) if m.group(i) is not None else m.group(i + 1))


def _to_number(s: str) -> float | None:
    s = _clean(s).strip().rstrip(".")
    m = _MIXED.search(s)
    if m:
        den = _num(m, 5)
        if den:
            val = float(m.group(2)) + _num(m, 3) / den
            return -val if m.group(1) else val
    m = _FRAC.search(s)
    if m:
        den = _num(m, 4)
        if den:
            val = _num(m, 2) / den
            return -val if m.group(1) else val
    m = _SLASH.search(s)
    if m and float(m.group(2)):
        return float(m.group(1)) / float(m.group(2))
    m = _NUM_RE.search(s)
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "").rstrip("%"))
    except ValueError:
        return None


def _boxed(text: str) -> str | None:
    i = text.rfind("\\boxed{")
    if i < 0:
        return None
    depth, j = 0, i + len("\\boxed{") - 1
    for k in range(j, len(text)):
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return text[j + 1:k]
    return None


def extract_numeric(text: str, truncated: bool) -> tuple[float | None, str | None]:
    """Return (value, how) where how names the rule that matched."""
    text = _clean(text)
    m = re.findall(r"####\s*([^\n]+)", text)
    if m:
        return _to_number(m[-1]), "####"
    b = _boxed(text)
    if b is not None:
        return _to_number(b), "boxed"
    m = [x for x in re.findall(r"answer is[:\s]*([^\n]*)", text, re.I) if not re.match(r"\s*not\b", x, re.I)]
    if m and _to_number(m[-1]) is not None:
        return _to_number(m[-1]), "answer is"
    if truncated:
        return None, None
    # last standalone number: skip exponents (m^2) and numbers glued to letters (x2, h264)
    cands = [mm for mm in _NUM_RE.finditer(text)
             if not (mm.start() > 0 and (text[mm.start() - 1] == "^" or text[mm.start() - 1].isalpha()))]
    return (_to_number(cands[-1].group(0)), "last number") if cands else (None, None)


def _norm(s: str) -> str:
    s = re.sub(r"\s+", " ", s.lower().replace("\u2212", "-"))
    return re.sub(r"^[\s\"'`.,!?;:]+|[\s\"'`.,!?;:]+$", "", s)


def score(reply: str, answer: str, kind: str, truncated: bool) -> dict[str, Any]:
    if kind == "numeric":
        got, how = extract_numeric(reply, truncated)
        want = _to_number(answer)
        ok = got is not None and want is not None and abs(got - want) <= 1e-6 * max(1.0, abs(want))
        return {"correct": bool(ok), "extracted": got, "rule": how}
    if kind == "exact":
        return {"correct": _norm(reply) == _norm(answer), "extracted": _norm(reply)[:80], "rule": "exact"}
    if kind == "contains":
        return {"correct": _norm(answer) in _norm(reply), "extracted": None, "rule": "contains"}
    if kind == "choice":
        m = (re.findall(r"answer is\s*:?\s*\(?([A-Ja-j])\)?(?=\s*(?:$|[).,;:!?\n]))", reply, re.I)
             or re.findall(r"\boption\s+\(?([A-J])\)?\b", reply, re.I)
             or re.findall(r"\(([A-J])\)", reply)
             or [x for x in re.findall(r"\b([A-J])\b", reply) if x != "I"])
        got = m[-1].upper() if m else None
        return {"correct": got == answer.strip().strip("()").upper(), "extracted": got, "rule": "choice"}
    raise ValueError(f"unknown answer kind {kind!r}")
