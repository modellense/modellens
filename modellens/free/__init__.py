# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Free models across providers (v0.33.0, plan v0.33.0).

`free update` reads four keyless listings (openrouter with its per-model endpoint lists and providers list, hf-router,
deepinfra, sambanova) and mll's own `tiers.yaml` (documented free tiers, 0 requests) into tables of their own in
`MODELLENS_HOME/free.sqlite` (store.py; a file of its own, never refdata.sqlite). `free list/show/status` read
them; `free check` sends one keyed, minimal chat request per offer (the only prompt of this release, owner O-P). A
probe or refine save of a matching endpoint profile gets `deployment.free_offer` (link.py; evidence only).

Sources: sources.py (readers of untrusted bodies), tiers.py (the strict tiers.yaml reader), views.py (the documents
the CLI and REST print), link.py (profile evidence and the pin context of a first probe).
"""
from __future__ import annotations

FREE_ENDPOINTS_MAX = 250        # owner change of S3: endpoint GETs of one openrouter update (a guard, not a budget)
FREE_CHECK_CAP = 5              # chat requests of one `free check`
STALE_DAYS = 60                 # a tiers row read longer ago than this is said to be stale
RECORDED_OPENROUTER = 13        # GETs the R0 recording needed (1 listing + 1 providers + 11 endpoint lists)
LIMITS_BYTES = 1024             # `limits` as canonical JSON, at most
FIELD = "deployment.free_offer"
SOURCE_PREFIX = "free:"
CONFIDENCE = 0.6                # listings.CAP: what a listing says, verbatim
CHECK_PROMPT = "Reply with MLL."   # owner O-P (2026-11-27); pinned by hash in tests/golden/free-check-v0.33.0.json
CHECK_MAX_TOKENS = 1
CHECK_STATUSES = ("answered", "402", "429", "401", "not_found", "error")    # not_found: HTTP 404 (fix round m2)
NOTE_CHARS = 200
NO_KEY_REASON = "free listings need none"
BASES = ("free_id", "router", "flag", "price_zero", "documented")
ROUTER_PROVIDER = "any free model"
NOT_CHECKED = "not checked"
WARNING = "free tiers change and may log or train on prompts (see data policy)"


# revision M3: key shapes (secrets.SHAPES forms) that name a vendor; a key of one vendor is never sent to another's
# endpoint by `free check` (the user never typed that URL). A shape that names no vendor (a plain `sk-…`) passes.
KEY_VENDORS = (("sk-ant-", "anthropic"), ("sk-or-", "openrouter"), ("sk-proj-", "openai"), ("hf_", "hf-router"),
               ("ghp_", "github"), ("github_pat_", "github"), ("AIza", "gemini"))


def foreign_key(key: str | None, endpoints: set) -> str | None:
    """Why the key is refused for these endpoints (another vendor's shape), else None. Never names the key."""
    from ..secrets import SHAPES
    if not key or not SHAPES.fullmatch(key.strip()):
        return None
    k = key.strip()
    vendor = next((v for prefix, v in KEY_VENDORS if k.startswith(prefix)), None)
    if vendor is None:
        return None
    other = sorted(e for e in endpoints if e != vendor)
    if not other:
        return None
    article = "an" if vendor[0] in "aeiou" else "a"
    return (f"the key in use looks like {article} {vendor} key; free check sends it only to {vendor}'s own endpoint, not to "
            f"{', '.join(other)} (nothing sent)")


def usable_of(status: int | None, data, note: str | None, key: str | None, at: str) -> dict:
    """`usable = {status, at, note}` (plan §4c): "answered" is any HTTP 200 (whatever the one token is); the note is a
    scrubbed error excerpt of at most NOTE_CHARS; the reply text is never kept (another 2xx: only `HTTP <status>`,
    fix round m1). A 404 is `not_found` (listed, but not served upstream; fix round m2)."""
    from ..detectors.endpoint import canonical_text, escape_control
    from ..secrets import scrub
    if status == 200:
        return {"status": "answered", "at": at, "note": None}
    st = {402: "402", 429: "429", 401: "401", 404: "not_found"}.get(status, "error")
    if note is None and isinstance(status, int) and 200 <= status < 300:
        text = f"HTTP {status}"
    elif note is None:
        msg = None
        err = data.get("error") if isinstance(data, dict) else None
        if isinstance(err, dict) and isinstance(err.get("message"), str):
            msg = err["message"]
        elif isinstance(err, str):
            msg = err
        text = f"HTTP {status}" + (f": {msg}" if msg else (f": {canonical_text(data)}" if data else ""))
    else:
        text = note
    return {"status": st, "at": at, "note": escape_control(scrub(text, [key]))[:NOTE_CHARS]}


def check_body(model: str) -> dict:
    """The one request body of `free check` (owner O-P): no temperature, thinking or provider (a router pin is added by
    the caller)."""
    return {"model": model, "messages": [{"role": "user", "content": CHECK_PROMPT}], "max_tokens": CHECK_MAX_TOKENS}
