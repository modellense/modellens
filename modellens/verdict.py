# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.50.0 (plan with its revisions): two read-only summaries of evidence already stored.

`answering(p)`: who answers (the asked id, what the replies said, the measured tokenizer, the self-report) and whether
they agree. `exposure(p)`: whether the listing, the listing paths and the chat were open without a key. Both are pure:
no store, no network, no write; they never raise (None for anything they cannot read). Values are scrubbed
(`secrets.scrub`) and cut, never escaped: the CLI escapes when it prints, the GUI uses textContent. Evidence, not a
verdict: the state words are fixed and never say hidden, rogue, malicious or fraud.
"""
from __future__ import annotations

from typing import Any

VALUE_MAX = 120
WHY_MAX = 3
SELF_SOURCE = "probe:self_id"
# M2: aliases dropped by `norm` (never a size or a variant: `-mini`, `:8b` stay)
DROP_TAGS = (":latest", ":free", ":nitro", ":floor", ":online", ":extended", ":beta", ":thinking")
DROP_SUFFIXES = ("-latest",)
LISTING_PATH_OPEN = ("listing", "listing (first page)", "server info")     # = listing_paths.LISTING_CLASSES + server info
AUTH_REQUIRED = "auth required"

LABEL_AGREE = "agree"
LABEL_AGREE_WEAK = "agree (weak: a gateway counting with tiktoken looks the same)"
LABEL_NOT_MEASURED = "names agree; not measured"
LABEL_SAME_FAMILY = "names differ, same family"
LABEL_UNKNOWN = "not enough to tell"
LABEL_SELF_ONLY = "not enough to tell; the self-report differs (weak)"

WOULD_CHANGE = {
    "agree": "A later probe whose replies or measured tokenizer point to another model family would change this.",
    "differs": "A later probe whose replies and measured tokenizer both match the requested model would change this "
               "(a gateway counting with tiktoken can look like OpenAI's tokenizer).",
    "unknown": "A probe that measures the tokenizer and gets replies naming the model (mll probe URL --model M) "
               "would settle this.",
}
EXPOSURE_WOULD_CHANGE = {
    "open": "A keyless check that is refused (mll probe URL --no-key) would change this.",
    "closed": "A keyless check that gets a listing or a reply (mll probe URL --no-key) would change this.",
    "unknown": "A keyless check (mll probe URL --no-key) would tell more; mll never sends a chat without a key.",
}


def _clean(v: Any) -> str | None:
    """A stored value as a scrubbed, cut string (str/int/float/bool only), else None."""
    if not isinstance(v, (str, int, float)):
        return None
    from .secrets import scrub
    s = scrub(str(v))
    s = s if isinstance(s, str) else ""
    return s[:VALUE_MAX] if s else None


def norm(name: Any) -> str:
    """A model id for comparison: lower case, the vendor prefix before the last `/` dropped, `:latest`/`-latest` and the
    OpenRouter variant tags dropped, a date suffix `-YYYY-MM-DD` or `-YYYYMMDD` dropped (repeated until stable)."""
    if not isinstance(name, str):
        return ""
    s = name.strip().lower()[:512].rsplit("/", 1)[-1]
    while True:
        before = s
        for t in DROP_TAGS + DROP_SUFFIXES:
            if s.endswith(t) and len(s) > len(t):
                s = s[:-len(t)]
        if len(s) > 11 and s[-11] == "-" and _is_date(s[-10:], dashed=True):
            s = s[:-11]
        elif len(s) > 9 and s[-9] == "-" and _is_date(s[-8:], dashed=False):
            s = s[:-9]
        if s == before:
            return s


def _is_date(t: str, *, dashed: bool) -> bool:
    if dashed:
        parts = t.split("-")
        if len(parts) != 3 or [len(x) for x in parts] != [4, 2, 2]:
            return False
        t = "".join(parts)
    if len(t) != 8 or not t.isascii() or not t.isdigit():
        return False
    y, m, d = int(t[:4]), int(t[4:6]), int(t[6:])
    return 1990 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31


def _families(name: str | None) -> set:
    if not name:
        return set()
    from . import signatures as sig
    return {f for f, _ in sig.families_in_text(name[:VALUE_MAX])}


def _field_item(p, field: str, value: Any = None) -> dict | None:
    r = p.fields.get(field) if isinstance(getattr(p, "fields", None), dict) else None
    if r is None:
        return None
    shown = _clean(value if value is not None else r.value)
    if shown is None and value is None and isinstance(r.value, (list, dict)):
        shown = _clean(f"({len(r.value)} items)" if isinstance(r.value, list) else "(object)")
    conf = r.confidence if isinstance(r.confidence, (int, float)) and not isinstance(r.confidence, bool) else 0.0
    src = r.sources[0] if isinstance(r.sources, list) and r.sources and isinstance(r.sources[0], str) else ""
    return {"field": field, "value": shown, "source": _clean(src) or "", "confidence": round(float(conf), 2)}


def _tiktoken_ids() -> tuple:
    """The OpenAI tiktoken reference ids (a match is weak: a gateway counting with tiktoken looks the same)."""
    return ("openai-o200k", "openai-cl100k")


def _why(items: list) -> list:
    items = [i for i in items if i is not None]
    items.sort(key=lambda i: -i["confidence"])
    return items[:WHY_MAX]


def _reply_models(p) -> list[str] | None:
    """The reply model names (most frequent first), or None when `deployment.reply_models` is not a stored reply list."""
    v = p.get("deployment.reply_models")
    if not isinstance(v, dict) or not isinstance(v.get("models"), list) or not v["models"]:
        return None
    names = []
    for m in v["models"][:64]:
        if isinstance(m, dict) and (s := _clean(m.get("model"))) is not None and s not in names:
            names.append(s)
    return names


def _self_report(p) -> Any:
    ev = getattr(p, "evidence", None)
    if not isinstance(ev, list):
        return None
    return next((e for e in reversed(ev) if getattr(e, "field", None) == "identity.name"
                 and isinstance(getattr(e, "source", None), str) and e.source.startswith(SELF_SOURCE)), None)


def _answering(p) -> dict | None:
    names = _reply_models(p)
    if names is None:
        return None
    target = getattr(p, "target", None)
    asked = _clean(getattr(target, "model_hint", None))
    reply = names[0] if names else None
    check = p.get("deployment.tokenizer_check")
    tid = p.get("architecture.tokenizer")
    fams = p.get("deployment.tokenizer_families")
    fams = [s for f in fams[:16] if (s := _clean(f))] if isinstance(fams, list) else []
    tokenizer = None
    if isinstance(check, str):
        tokenizer = {"check": _clean(check), "tokenizer": _clean(tid) if check == "matched" else None,
                     "families": fams}
    sub = None                                 # this edition does not measure the tokenizer
    self_ev = _self_report(p)
    self_report = _clean(self_ev.value) if self_ev is not None else None

    differs_on: list[str] = []
    if sub is True:
        differs_on.append("tokenizer")
    relation = "unknown"                       # agree | differ_family | same_family | unknown
    if asked and names:
        other = (p.get("deployment.reply_models") or {}).get("other")
        uncounted = isinstance(other, int) and not isinstance(other, bool) and other > 0
        if all(norm(n) == norm(asked) for n in names):
            relation = "unknown" if uncounted else "agree"
        else:
            fa = _families(asked)
            fr = [_families(n) for n in names if norm(n) != norm(asked)]
            if fa and any(f and fa.isdisjoint(f) for f in fr):
                relation = "differ_family"
            elif fa and all(f and not fa.isdisjoint(f) for f in fr):
                relation = "same_family"
    if relation == "differ_family":
        differs_on.append("reply")
    if self_report:
        fs = _families(self_report)
        ref = _families(reply) or _families(asked)
        if fs and ref and fs.isdisjoint(ref):
            differs_on.append("self-report")
    strong = [d for d in differs_on if d != "self-report"]
    measured = check == "matched" and sub is False
    if strong:
        state, label = "differs", "differs on " + " and ".join(strong)
    elif differs_on:
        state, label = "unknown", LABEL_SELF_ONLY
    elif relation == "agree":
        weak = tid in _tiktoken_ids()
        state, label = ("agree", LABEL_AGREE_WEAK if weak else LABEL_AGREE) if measured \
            else ("unknown", LABEL_NOT_MEASURED)
    elif relation == "same_family":
        state, label = "unknown", LABEL_SAME_FAMILY
    else:
        state, label = "unknown", LABEL_UNKNOWN

    reply_item = _field_item(p, "deployment.reply_models", reply)
    sub_item = None
    tok_item = _field_item(p, "architecture.tokenizer") if check == "matched" \
        else _field_item(p, "deployment.tokenizer_check")
    self_item = None
    if "self-report" in differs_on and self_ev is not None:
        c = self_ev.confidence if isinstance(self_ev.confidence, (int, float)) else 0.0
        self_item = {"field": "identity.name", "value": self_report, "source": SELF_SOURCE,
                     "confidence": round(float(c), 2)}
    # the items that decided the state (at most WHY_MAX), then shown highest confidence first
    if label == LABEL_SELF_ONLY:
        items = [self_item, reply_item, sub_item or tok_item]
    elif "tokenizer" in strong or state == "agree":
        items = [sub_item, tok_item, reply_item]
    else:
        items = [reply_item, self_item, tok_item if tokenizer is not None else None]
    return {"asked": asked, "reply": reply, "mixed": len(names) if len(names) > 1 else None,
            "tokenizer": tokenizer, "self_report": self_report, "state": state, "label": label,
            "differs_on": differs_on, "why": _why(items), "would_change": WOULD_CHANGE[state]}


def _listing_paths(p) -> tuple[str | None, dict | None]:
    rows = p.get("deployment.listing_paths")
    if not isinstance(rows, list):
        return None, None
    nokey = [r for r in rows[:2000] if isinstance(r, dict) and r.get("auth") == "none"]
    if not nokey:
        return None, None
    hit = next((r for r in nokey if r.get("class") in LISTING_PATH_OPEN), None)
    if hit is not None:
        return "open", hit
    if all(r.get("class") == AUTH_REQUIRED for r in nokey):
        return "key required", nokey[0]
    return "unknown", None


TRIED_WORDS = {"limited": "rate limited", "error": "no answer", "not served": "model not served"}


def _exposure(p) -> dict | None:
    auth = p.get("deployment.auth")
    lp, row = _listing_paths(p)
    names = _reply_models(p)
    kc = p.get("deployment.keyless_chat")         # v0.54.0: the anonymous check, measured
    kc = kc if isinstance(kc, dict) and kc.get("outcome") in (*TRIED_WORDS, "answered", "refused") else None
    tried = kc if kc is not None and kc["outcome"] in TRIED_WORDS else None   # tried, undecided
    kc = None if tried is not None else kc
    if not isinstance(auth, str) and lp is None and names is None and kc is None and tried is None:
        return None
    listing = "open" if auth == "public listing" else \
        "key required" if isinstance(auth, str) and auth.startswith("required") else "unknown"
    header = p.get("deployment.auth_header_used")
    if kc is not None:
        when = str(kc.get("at") or "")[:10] or "?"
        chat = (f"open without a key (measured {when})" if kc["outcome"] == "answered"
                else f"needs a key (measured {when})")
    elif names is not None and header == "none":
        chat = "open without a key"
    elif tried is not None:
        when = str(tried.get("at") or "")[:10] or "?"
        chat = f"tried without a key: {TRIED_WORDS[tried['outcome']]} ({when})"
    elif names is not None:
        chat = "answered"
    else:
        chat = "not tried without a key"
    parts = [f"listing {listing}"]
    if lp is not None:
        parts.append(f"listing paths {lp}")
    parts.append(f"chat {chat}")
    opened = listing == "open" or lp == "open" or chat.startswith("open without a key")
    closed = not opened and (listing == "key required" or lp == "key required" or chat.startswith("needs a key"))
    state = "open" if opened else "closed" if closed else "unknown"
    items = [_field_item(p, "deployment.auth")]
    if lp is not None:
        shown = f"GET {row.get('path')}: {row.get('class')}" if isinstance(row, dict) else lp
        items.append(_field_item(p, "deployment.listing_paths", shown))
    if kc is not None:
        items.append(_field_item(p, "deployment.keyless_chat", kc["outcome"]))
    elif tried is not None and not (names is not None and header == "none"):
        items.append(_field_item(p, "deployment.keyless_chat", tried["outcome"]))
    elif names is not None:
        items.append(_field_item(p, "deployment.auth_header_used") if header == "none"
                     else _field_item(p, "deployment.reply_models", names[0] if names else None))
    return {"listing": listing, "listing_paths": lp, "chat": chat, "state": state, "label": " · ".join(parts),
            "why": _why(items), "would_change": EXPOSURE_WOULD_CHANGE[state]}


def answering(p: Any) -> dict | None:
    """Who answers, from stored evidence (None unless `deployment.reply_models` is stored). Never raises."""
    try:
        return _answering(p)
    except Exception:  # noqa: BLE001 — a summary of stored data: never an exception
        return None


def exposure(p: Any) -> dict | None:
    """What answered without a key, from stored evidence (None when nothing about it is stored). Never raises."""
    try:
        return _exposure(p)
    except Exception:  # noqa: BLE001 — a summary of stored data: never an exception
        return None
