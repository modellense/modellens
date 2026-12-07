# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.54.0 (plan): the anonymous check.

One POST to the chat path of a profile's (or a free offer's) request base, with no credential header at all (the client
holds no key and the request is sent with `auth=False`). The body is the pinned free-check body (`free.check_body`:
"Reply with MLL.", `max_tokens` 1; golden tests/golden/free-check-v0.33.0.json). No temperature, thinking, retry,
redirect, timing, reply models, kept replies or listing share. OpenAI and Anthropic style only.

Senders: `mll probe --no-key --chat-check` (opt-in), and, by the owner's card of 2026-12-07, `drift --every` runs and
`mll free update` (at most once a day per (request base, model): `Index`/`due`, shared by both; capped per run, oldest
first). Nothing else sends it.

Evidence: `deployment.keyless_chat` {outcome, status, at, served, cost_zero[, last_try]} (source `keyless:chat`, 0.9)
and the signature matches of its reply (`keyless:sig:<rule>`). `merge` is the one keep rule: only a run that sent the
check replaces it, except that an `error` or `limited` outcome never replaces an earlier `answered` or `refused` (it adds
`last_try`). Never a drift signal, an alert, an exit code, `deployment.auth` or an identity field.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Any

from .schemas import Evidence

FIELD = "deployment.keyless_chat"
SOURCE = "keyless:chat"
SIG_SOURCE = "keyless:sig"          # service_probes.match_all source: items are `keyless:sig:<rule>`
CONFIDENCE = 0.9
STAGE = "anonymous check"              # probe and drift --every (hooks.KEYLESS_STAGES)
FREE_STAGE = "free:anonymous-check"    # free update (hooks.KEYLESS_STAGES)
KEYLESS_CHAT_MAX = 50               # checks of one drift --every run
FREE_CHAT_MAX = 20                  # checks of one free update
DUE_SECONDS = 24 * 3600             # once a day per (request base, model)
STYLES = ("openai", "anthropic")
SERVED_CUT = 120
NOTE = "anonymous check"
KEPT = ("answered", "refused")      # outcomes an error/limited never replaces
FAMILY_TEXT = ("--chat-check: the anonymous check is OpenAI and Anthropic style only ({style} style); "
               "nothing was sent")


def is_chat_source(source: str) -> bool:
    return source == SOURCE or source.startswith(SIG_SOURCE + ":")


def chat_path(style: str) -> str:
    return "/messages" if style == "anthropic" else "/chat/completions"


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_at(text: Any) -> float | None:
    if not isinstance(text, str) or not text:
        return None
    try:
        d = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def base_key(location: Any, style: str | None = "openai") -> str | None:
    """The (request base) half of the once-a-day key: `endpoint.location_key` of the style's request base."""
    from .detectors import endpoint as ep
    try:
        return ep.location_key(ep.request_base(str(location), style or "openai")) if location else None
    except Exception:  # noqa: BLE001
        return None


def profile_style(p) -> str:
    """The style a stored profile is sent with: its own, else the one its location implies (as `drift` and `probe`)."""
    from .detectors import endpoint as ep
    t = p.target
    try:
        return t.api_style or ep.style_for(t.location, None) or "openai"
    except Exception:  # noqa: BLE001
        return t.api_style or "openai"


def profile_key(p) -> str | None:
    """The one (request base) key of a stored profile, its style resolved once (`profile_style`); used
    by `Index`, `apply_profiles` and `drift.chat_candidate`."""
    return base_key(p.target.location, profile_style(p))


def checkable(style: str | None) -> bool:
    return (style or "openai") in STYLES


# ---------------------------------------------------------------- sending (one request, no credential)

def client(base_url: str, model: str, style: str, transport=None, progress=None):
    """A ChatClient that holds no key (the check never reads one)."""
    from .detectors import endpoint as ep
    return ep.ChatClient(base_url, model, style, None, transport or ep.requests_transport, progress=progress)


def send(c, now: float | None = None) -> dict:
    """One anonymous check through client `c` (no key, `auth=False`, `follow=False`, not timed, not kept). Returns
    {outcome, status, at, served, cost_zero, _reply} (`_reply` = {status, headers, text} for the signature rules, never
    stored). A transport error is an `error` outcome; plan-only/local-only breaches and a sweep's stop propagate."""
    from . import free as fr
    from . import hooks
    from .detectors import endpoint as ep
    from .secrets import scrub
    keys = [os.environ.get("MODELLENS_API_KEY")]
    body = fr.check_body(c.model)
    status, headers, data = None, {}, None
    try:
        with hooks.unrecorded():                   # never a plugin record (no ledger row)
            status, headers, data = c._http_send("POST", chat_path(c.api_style), body, NOTE, follow=False,
                                                 auth=False, kept=False)
    except (hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
        raise
    except Exception:  # noqa: BLE001 — a transport error is a result ("error"), not a crash
        status, data = None, None
    outcome = ep.keyless_chat_outcome(c.api_style, status, data, c.model, keys)
    served = None
    if outcome == "answered" and isinstance(data, dict) and isinstance(data.get("model"), str) and data["model"]:
        served = ep.escape_control(scrub(data["model"], [k for k in keys if k]))[:SERVED_CUT]
    rc = ep.reported_cost(data) if outcome == "answered" else None
    cost_zero = None
    if rc is not None and rc["cost"] is not None:
        cost_zero = rc["cost"] == 0 and rc["byok"] is not True
    return {"outcome": outcome, "status": status if isinstance(status, int) else None,
            "at": iso(now if now is not None else datetime.now(timezone.utc).timestamp()), "served": served,
            "cost_zero": cost_zero,
            "_reply": {"method": "POST", "path": chat_path(c.api_style), "status": status,
                       "headers": {str(k).lower(): str(v) for k, v in (headers or {}).items()},
                       "text": ep.canonical_text(data) if data is not None else ""}}


def value(result: dict) -> dict:
    return {k: result.get(k) for k in ("outcome", "status", "at", "served", "cost_zero")}


def evidence(result: dict, spec: Any = None) -> list[Evidence]:
    """The check's evidence: `deployment.keyless_chat` and the matches of its reply (an explicit
    `service_probes.match_all` over `first_chat`, source `keyless:sig:<rule>`)."""
    from . import service_probes as sp
    from .secrets import scrub_evidence
    ev = [Evidence(field=FIELD, value=value(result), confidence=CONFIDENCE, source=SOURCE,
                   note="one chat request sent without any credential")]
    reply = result.get("_reply")
    if isinstance(reply, dict) and reply.get("status") is not None:
        try:
            spec = spec if spec is not None else sp.load()
            ev += list(sp.match_all(spec, {"first_chat": [{**reply, "probe": "first_chat"}]},
                                    os.environ.get("MODELLENS_API_KEY"), 0, source=SIG_SOURCE,
                                    summary_field=None).evidence)
        except Exception:  # noqa: BLE001 — a signature problem never loses the check's own evidence
            pass
    return scrub_evidence(ev, [os.environ.get("MODELLENS_API_KEY")])


def merge(existing: list[Evidence], new: list[Evidence]) -> list[Evidence]:
    """The keep rule: `new` = this run's check items (empty: the run did not send it → unchanged). An
    `error`/`limited` outcome over a stored `answered`/`refused` keeps the stored item and adds `last_try`; any other
    outcome replaces every earlier check item (the field and its signature matches)."""
    item = next((e for e in new if e.field == FIELD and e.source == SOURCE), None)
    if item is None:
        return list(existing)
    old = next((e for e in reversed(existing) if e.field == FIELD and e.source == SOURCE), None)
    v = item.value if isinstance(item.value, dict) else {}
    ov = old.value if old is not None and isinstance(old.value, dict) else None
    if v.get("outcome") in ("error", "limited") and ov is not None and ov.get("outcome") in KEPT:
        kept = old.model_copy(update={"value": {**ov, "last_try": {"outcome": v.get("outcome"),
                                                                   "status": v.get("status"), "at": v.get("at")}}})
        return [kept if e is old else e for e in existing]
    return [e for e in existing if not is_chat_source(e.source)] + list(new)


def latest_try(v: Any) -> float | None:
    """The newest attempt of a stored value: its `at` or its `last_try.at`."""
    if not isinstance(v, dict):
        return None
    ts = [t for t in (parse_at(v.get("at")), parse_at((v.get("last_try") or {}).get("at")
                                                      if isinstance(v.get("last_try"), dict) else None))
          if t is not None]
    return max(ts) if ts else None


# ---------------------------------------------------------------- once a day (one shared rule)

class Index:
    """{(base key, model): newest attempt} over every stored endpoint profile's `deployment.keyless_chat` and every
    free offer's `nokey` column. Built once per command (read-only)."""

    def __init__(self, lens=None, offers: list | None = None):
        self.last: dict[tuple, float] = {}
        if lens is not None:
            for row in lens.store.list():
                if row.get("kind") != "endpoint":
                    continue
                p = lens.store.get(row["id"])
                if p is None:
                    continue
                self.add(profile_key(p), p.target.model_hint, p.get(FIELD))
        if offers is None:
            offers = _offers()
        bases: dict = {}
        for o in offers:
            if isinstance(o.get("nokey"), dict):
                self.add(offer_key(o, bases), o.get("model"), o["nokey"])

    def add(self, key: str | None, model: Any, v: Any) -> None:
        t = latest_try(v)
        if key is None or not model or t is None:
            return
        k = (key, str(model))
        self.last[k] = max(t, self.last.get(k, t))

    def get(self, key: str | None, model: Any) -> float | None:
        return self.last.get((key, str(model))) if key and model else None


def _offers() -> list:
    from .free import store as fst
    try:
        return fst.read()[1]
    except Exception:  # noqa: BLE001 — a damaged free.sqlite: no offer rows
        return []


NOT_CHECKED = "not checked"       # offer_style of a row the check never asks (not in STYLES)


def offer_style(o: dict) -> str | None:
    """The API style of an offer's shipped endpoint (None when unknown); NOT_CHECKED (never `checkable`) for a `models:
    all` row (m1) and for a tiers row marked `needs_key: true` (keyed-only: an unkeyed POST there measures nothing)."""
    from .free import sources as fsrc
    facts = o.get("facts") if isinstance(o.get("facts"), dict) else {}
    if o.get("model") == "all" or (o.get("source") == "tiers" and facts.get("needs_key") is True):
        return NOT_CHECKED
    e = fsrc.shipped_endpoint(o.get("endpoint"))
    return e.api_style if e is not None else None


def offer_key(o: dict, bases: dict) -> str | None:
    from .free import link
    style = offer_style(o)
    if style == NOT_CHECKED:
        return None
    b = link.offer_base(o, bases)
    return base_key(b, style or "openai") if b else None


def due(index: Index, key: str | None, model: Any, now: float) -> bool:
    """True when (key, model) has no check, or none in the last DUE_SECONDS (by `at` or `last_try`)."""
    t = index.get(key, model)
    return t is None or now - t >= DUE_SECONDS or t - now > DUE_SECONDS    # a clock moved back: due


def pick(candidates: list[tuple], index: Index, now: float, cap: int) -> tuple[list, int]:
    """candidates: (item, key, model). The due ones, one per (key, model), never-checked first then oldest, at most
    `cap`; returns (chosen items, how many due ones wait for the next run)."""
    seen, due_ = set(), []
    for item, key, model in candidates:
        if key is None or not model or (key, model) in seen or not due(index, key, model, now):
            continue
        seen.add((key, model))
        due_.append((index.get(key, model), item))
    due_.sort(key=lambda x: (x[0] is not None, x[0] or 0.0))
    return [it for _, it in due_[:cap]], max(0, len(due_) - cap)


def deferred_note(n: int, what: str) -> str:
    return (f"note: anonymous check: {n} more {what} due; {'it waits' if n == 1 else 'they wait'} for the next run "
            "(at most one check a day each)")


# ---------------------------------------------------------------- shown

def cost_line(v: Any) -> str | None:
    """`show`'s line: "reported cost: 0 on 3 replies (gateway usage field, evidence only)"; None without the field."""
    if not isinstance(v, dict) or not isinstance(v.get("replies"), int):
        return None
    n = v["replies"]
    what = "0" if v.get("zero") is True else "not 0"
    byok = ", billed to the caller's own provider key (BYOK)" if v.get("byok") is True else ""
    return f"  reported cost: {what} on {n} repl{'y' if n == 1 else 'ies'}{byok} (gateway usage field, evidence only)"


# ---------------------------------------------------------------- both places

def record_offers(key: str | None, model: Any, v: dict, offers: list | None = None) -> int:
    """The check's value into the `nokey` column of every current free offer of (request base key, model); only when
    free.sqlite exists (never created here). Returns the rows written; a damaged file writes nothing."""
    from .free import store as fst
    if key is None or not model or not fst._home_path().exists():
        return 0
    try:
        offers = offers if offers is not None else fst.read()[1]
        bases: dict = {}
        rows = [(o["source"], o["model"], o["provider"]) for o in offers
                if o.get("status") == "current" and o.get("model") == str(model) and offer_key(o, bases) == key]
        if not rows:
            return 0
        con = fst.connect_rw()
        try:
            fst.set_nokey(con, rows, v)
        finally:
            con.close()
        return len(rows)
    except Exception:  # noqa: BLE001 — the offer copy is a convenience: the profile keeps the result
        return 0


def apply_profiles(lens, key: str | None, model: Any, result: dict, spec: Any = None, skip: Any = None) -> int:
    """The check into every stored endpoint profile of (request base key, model) (merge rule above), one save each;
    `skip` names a profile already saved with it (drift's own). Returns the profiles saved."""
    from .refine import rebuild
    if lens is None or key is None or not model:
        return 0
    new = evidence(result, spec)
    n = 0
    for row in lens.store.list():
        if row.get("kind") != "endpoint":
            continue
        p = lens.store.get(row["id"])
        if p is None or p.id == skip or p.target.model_hint != str(model) or profile_key(p) != key:
            continue
        p.evidence = merge(list(p.evidence), new)
        lens.store.save(rebuild(p))
        n += 1
    return n
