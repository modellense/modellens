# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.32.0 (plan v0.32.0 §2, D1-D3): how fast an endpoint answered, from the chat replies a probe already gets.

Pure stdlib arithmetic over `{ms, output_tokens}` samples (`ChatClient.timings`). Replies are non-streamed, so each
sample is the whole reply's wall time on this machine's network path: there is no time to first token here. The fit
`ms = overhead + tokens / rate` (Theil–Sen, D2) estimates a decode rate and a fixed overhead; the overhead is an upper
bound on time to first token plus network, never called TTFT."""
from __future__ import annotations

import math
from statistics import median
from typing import Any, Iterable

FIELD = "deployment.timing"
SOURCE = "measure:timing"
CONFIDENCE = 0.5           # D4: one measurement on one network at one moment
MIN_TOKENS = 16            # D3: shorter replies are mostly fixed overhead
MIN_REPLIES = 3            # below it: "not measured", never a number from one or two replies
MIN_FIT = 4                # D2: Theil–Sen with 4+ points tolerates one outlier
SPREAD = 2.0               # the longest usable reply has at least 2x the tokens of the shortest
KEYS = ("n", "latency_ms_median", "e2e_tokens_per_s_median", "decode_tokens_per_s", "overhead_ms", "fitted", "note",
        "measured_at")


def usable(samples: Iterable[dict]) -> list[tuple[float, int]]:
    out = []
    for s in samples or ():
        ms, n = s.get("ms"), s.get("output_tokens")
        if isinstance(n, bool) or not isinstance(n, int) or isinstance(ms, bool) or not isinstance(ms, (int, float)):
            continue
        if n >= MIN_TOKENS and math.isfinite(ms) and ms > 0:      # review M3: no zero or non-finite duration
            out.append((float(ms), n))
    return out


def theil_sen(points: list[tuple[int, float]]) -> tuple[float, float] | None:
    """(slope, intercept) of y over x: the median of pairwise slopes (pairs with equal x skipped), the intercept the
    median of y - slope*x. None without any pair of distinct x."""
    slopes = [(y2 - y1) / (x2 - x1) for i, (x1, y1) in enumerate(points) for (x2, y2) in points[i + 1:] if x2 != x1]
    if not slopes:
        return None
    b = median(slopes)
    return b, median(y - b * x for x, y in points)


def summarize(samples: Iterable[dict], measured_at: str) -> dict[str, Any]:
    """The `deployment.timing` value: every key of KEYS, numbers rounded (ms to int, rates to 1 decimal)."""
    u = usable(samples)
    out: dict[str, Any] = {"n": len(u), "latency_ms_median": None, "e2e_tokens_per_s_median": None,
                           "decode_tokens_per_s": None, "overhead_ms": None, "fitted": False, "note": None,
                           "measured_at": measured_at}
    if len(u) < MIN_REPLIES:
        out["note"] = f"not measured: {len(u)} usable replies"
        return out
    out["latency_ms_median"] = round(median(ms for ms, _ in u))
    out["e2e_tokens_per_s_median"] = round(median(n / (ms / 1000) for ms, n in u), 1)
    lo, hi = min(n for _, n in u), max(n for _, n in u)
    if len(u) < MIN_FIT:
        out["note"] = f"decode not estimated: {len(u)} usable replies (fit needs {MIN_FIT})"
    elif hi < SPREAD * lo:
        out["note"] = ("decode not estimated: all replies of one length" if hi == lo else
                       f"decode not estimated: reply lengths {lo}-{hi} tokens (fit needs a {SPREAD:g}x spread)")
    else:
        fit = theil_sen([(n, ms) for ms, n in u])
        slope, icpt = fit if fit else (0.0, 0.0)
        if slope <= 0:
            out["note"] = "decode not estimated: time does not grow with reply length"
        elif icpt <= 0:
            out["note"] = "decode not estimated: the fit gave no positive overhead"
        else:
            out["decode_tokens_per_s"] = round(1000 / slope, 1)
            out["overhead_ms"] = round(icpt)
            out["fitted"] = True
    for k in ("latency_ms_median", "e2e_tokens_per_s_median", "decode_tokens_per_s", "overhead_ms"):
        v = out[k]
        if v is not None and not math.isfinite(v):                # review M3: never Infinity/NaN in JSON
            out[k] = None
            if k in ("decode_tokens_per_s", "overhead_ms"):
                out["decode_tokens_per_s"] = out["overhead_ms"] = None
                out["fitted"] = False
            out["note"] = f"{k.replace('_', ' ')} not finite: durations too short to measure"
    return out


def evidence(samples: Iterable[dict], measured_at: str):
    from .schemas import Evidence
    return Evidence(field=FIELD, value=summarize(samples, measured_at), confidence=CONFIDENCE, source=SOURCE,
                    note="this machine's network path; whole replies, not time to first token")


def line(value: Any) -> str | None:
    """`show`'s one line, or None for a profile without the field (or a value of another shape)."""
    if not isinstance(value, dict):
        return None
    from .detectors.endpoint import escape_control as esc
    head = "  timing (this network, evidence only): "
    day = esc(str(value.get("measured_at") or "?"))[:10]
    lat, e2e = value.get("latency_ms_median"), value.get("e2e_tokens_per_s_median")
    if not _num(lat) or not _num(e2e):
        return f"{head}{esc(str(value.get('note') or 'not measured'))} ({day})"
    parts = [f"latency {lat / 1000:.1f} s median", f"{e2e:.0f} tok/s end-to-end"]
    dec, ov = value.get("decode_tokens_per_s"), value.get("overhead_ms")
    if value.get("fitted") is True and _num(dec) and _num(ov):
        parts += [f"~{dec:.0f} tok/s decode", f"~{ov / 1000:.1f} s overhead"]
    else:
        parts.append(esc(str(value.get("note") or "decode not estimated")))
    return f"{head}{', '.join(parts)} (n={esc(str(value.get('n')))}, {day})"


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)
