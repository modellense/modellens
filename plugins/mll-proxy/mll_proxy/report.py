# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`mll proxy sessions|report` (core): numbers from the store only; evidence, never a verdict."""
from __future__ import annotations

import datetime as _dt
import statistics

from . import store as st

OK = ("ok",)
REFUSED = ("refused", "busy")
LOOP_MIN = 3
NOT_PRICED_PLUGIN = "not priced (mll-cost not loaded)"
NOT_PRICED_TABLE = "not priced (no price on file)"
NOT_PRICED_USAGE = "not priced (usage not reported)"
USAGE_HINT = ("streamed OpenAI-style requests without stream_options.include_usage: the API reports no usage for "
              "them; the agent can ask for it (mll proxy never changes a request)")


def cost_api(lens):
    """mll-cost's read API (capability, not version: `read_api()` with READ_API >= 1), or None."""
    ext = getattr(lens, "ext", None) or {}
    state = ext.get("cost") if isinstance(ext, dict) else None
    fn = getattr(state, "read_api", None)
    if not callable(fn):
        return None
    try:
        api = fn()
    except Exception:  # noqa: BLE001
        return None
    return api if getattr(api, "READ_API", 0) >= 1 and callable(getattr(api, "cost_of", None)) else None


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return round(s[k], 1)


def _ts(text: str | None):
    try:
        return _dt.datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def build(con, sid: str, cost=None) -> dict | None:
    sess = st.session_row(con, sid)
    if sess is None:
        return None
    reqs = st.requests(con, sid)
    calls = st.tool_calls(con, sid)
    fwd = [r for r in reqs if r["outcome"] not in REFUSED]
    tok = {k: sum(r[k] or 0 for r in fwd) for k in ("input_tokens", "output_tokens", "cache_read_tokens",
                                                     "cache_write_tokens")}
    if sess["style"] == "openai":            # prompt_tokens include the cached ones
        denom = tok["input_tokens"]
    else:
        denom = tok["input_tokens"] + tok["cache_read_tokens"] + tok["cache_write_tokens"]
    share = round(tok["cache_read_tokens"] / denom, 4) if denom else None
    ms = [r["ms"] for r in fwd if r["ms"] is not None]
    fb = [r["first_byte_ms"] for r in fwd if r["first_byte_ms"] is not None]
    t_start, t_end = _ts(sess["started_at"]), _ts(sess["ended_at"])
    if t_end is None and reqs:
        t_end = _ts(reqs[-1]["ts"])
    wall = round((t_end - t_start).total_seconds(), 3) if t_start and t_end else None
    models: dict[str, int] = {}
    for r in fwd:
        if r["reply_model"]:
            models[r["reply_model"]] = models.get(r["reply_model"], 0) + 1
    by_req: dict[int, list] = {}
    for c in calls:
        by_req.setdefault(c["request_id"], []).append(c)
    # loop spans: >= LOOP_MIN consecutive tool-call replies of one chain whose calls are all repeats
    spans, runs = [], {}
    for r in fwd:
        cs = by_req.get(r["id"], [])
        chain = r["chain"] or "-"
        cur = runs.setdefault(chain, [])
        if cs and all(c["repeat"] for c in cs):
            cur.append(r)
        else:
            if len(cur) >= LOOP_MIN:
                spans.append(list(cur))
            runs[chain] = []
    spans += [list(c) for c in runs.values() if len(c) >= LOOP_MIN]
    notes: dict[str, int] = {}
    for r in reqs:
        for n in (r["notes"] or "").split(","):
            if n:
                notes[n] = notes.get(n, 0) + 1
    no_usage = [r for r in fwd if r["outcome"] == "ok" and not r["usage_reported"]]
    no_option = [r for r in no_usage if sess["style"] == "openai" and r["stream"] and not r["include_usage"]]
    reasons: dict[str, int] = {}
    for r in reqs:
        if r["outcome"] in REFUSED:
            reasons[r["reason"] or r["outcome"]] = reasons.get(r["reason"] or r["outcome"], 0) + 1
    doc = {
        "session": sid, "upstream": sess["upstream"], "style": sess["style"], "host_class": sess["host_class"], "started_at": sess["started_at"],
        "ended_at": sess["ended_at"], "key_alias": sess["key_alias"],
        "bad_session_headers": sess["bad_session_headers"],
        "requests": {"total": len(reqs), "ok": sum(1 for r in reqs if r["outcome"] in OK),
                     "errors": sum(1 for r in fwd if r["outcome"] not in OK),
                     "refused": sum(1 for r in reqs if r["outcome"] in REFUSED), "refused_reasons": reasons,
                     "streamed": sum(1 for r in fwd if r["stream"])},
        "tokens": {**tok, "cache_hit_share": share},
        "usage_not_reported": {"count": len(no_usage), "streamed_without_include_usage": len(no_option)},
        "timing_ms": {"wall_s": wall, "request_median": _pct(ms, 0.5), "request_p90": _pct(ms, 0.9),
                      "first_byte_median": _pct(fb, 0.5),
                      "request_total": round(sum(ms), 1) if ms else 0.0},
        "reply_models": models, "reply_model_changed": len(models) >= 2,
        "tool_calls": {"total": len(calls), "repeats": sum(1 for c in calls if c["repeat"]),
                       "names": _counts(c["name"] for c in calls)},
        "loops": {"count": len(spans), "requests": sum(len(s) for s in spans),
                  "ms": round(sum(r["ms"] or 0 for s in spans for r in s), 1)},
        "parse_notes": notes,
        "chains": len({r["chain"] for r in fwd if r["chain"]}),
        "cost": _cost(fwd, sess["style"], cost, sess["host_class"]),
    }
    return doc


def _counts(values) -> dict:
    out: dict = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return out


def _cost(rows: list[dict], style: str, cost, host_class: str | None) -> dict:
    if cost is None:
        return {"usd": None, "priced": 0, "unpriced": len(rows), "note": NOT_PRICED_PLUGIN}
    usd, priced, unpriced, no_usage = 0.0, 0, 0, 0
    for r in rows:
        u = {k: r[k] for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens")}
        if not r["usage_reported"]:
            unpriced += 1
            no_usage += 1
            continue
        try:
            v, _why = cost.cost_of(style, r["model"], host_class, u)
        except Exception:  # noqa: BLE001
            v = None
        if v is None:
            unpriced += 1
        else:
            usd += v
            priced += 1
    if not unpriced:
        note = None
    elif priced:
        note = f"{unpriced} request(s) not priced"
    else:
        note = NOT_PRICED_USAGE if no_usage == unpriced else NOT_PRICED_TABLE   # F2
    return {"usd": round(usd, 6) if priced else None, "priced": priced, "unpriced": unpriced, "note": note}


def text(doc: dict) -> list[str]:
    q, t, tm = doc["requests"], doc["tokens"], doc["timing_ms"]
    out = [f"mll proxy session {doc['session']}: {doc['style']} -> {doc['upstream']}",
           f"  started {doc['started_at']}, ended {doc['ended_at'] or '(still open or not closed)'}"
           + (f", key {doc['key_alias']}" if doc["key_alias"] else ""),
           f"  requests: {q['total']} ({q['ok']} ok, {q['errors']} errors, {q['refused']} refused; "
           f"{q['streamed']} streamed)"]
    if q["refused_reasons"]:
        out.append("  refused: " + ", ".join(f"{k} {v}" for k, v in sorted(q["refused_reasons"].items())))
    share = "n/a" if t["cache_hit_share"] is None else f"{t['cache_hit_share'] * 100:.1f}%"
    out.append(f"  tokens: input {t['input_tokens']}, output {t['output_tokens']}, cache read {t['cache_read_tokens']}, "
               f"cache write {t['cache_write_tokens']}; cache-hit share {share}")
    nu = doc["usage_not_reported"]
    if nu["count"]:
        out.append(f"  usage not reported: {nu['count']} request(s)")
        if nu["streamed_without_include_usage"]:
            out.append(f"    {nu['streamed_without_include_usage']} {USAGE_HINT}")
    out.append(f"  time: wall {tm['wall_s']} s; per request median {tm['request_median']} ms, p90 {tm['request_p90']} "
               f"ms, first byte median {tm['first_byte_median']} ms")
    if doc["reply_models"]:
        out.append("  reply models: " + ", ".join(f"{m} ({n})" for m, n in doc["reply_models"].items()))
        if doc["reply_model_changed"]:
            out.append("    the reply model changed during the session (evidence, not a verdict)")
    tc = doc["tool_calls"]
    out.append(f"  tool calls: {tc['total']} ({tc['repeats']} repeats of an earlier name and arguments)")
    lp = doc["loops"]
    if lp["count"]:
        out.append(f"  loop spans: {lp['count']} ({lp['requests']} requests, {lp['ms']} ms): runs of {LOOP_MIN}+ "
                   "tool-call replies that only repeat earlier calls")
    if doc["parse_notes"]:
        out.append("  parse notes: " + ", ".join(f"{k} {v}" for k, v in sorted(doc["parse_notes"].items())))
    if doc["bad_session_headers"]:
        out.append(f"  ignored X-MLL-Session values: {doc['bad_session_headers']}")
    c = doc["cost"]
    if c["usd"] is not None:
        out.append(f"  cost: ${c['usd']:.6f} ({c['priced']} priced" + (f", {c['note']})" if c["note"] else ")"))
    else:
        out.append(f"  cost: {c['note']}")
    return out
