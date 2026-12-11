# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Secret shapes shared by the shell's history redaction and stored probe replies (v0.14.0).

Numpy-free and dependency-free. `SHAPES` matches values that look like keys (sk-…, hf_…, ghp_…, github_pat_…, Google's
AIza… (v0.33.0 fix round m5), a Bearer token); `scrub` also replaces header forms (`x-api-key: …`, `Authorization: …`) and the literal keys given."""
from __future__ import annotations

import re
from collections.abc import Iterable

# value shapes: long enough to be a real key, and not a path segment (/data/sk-models, 0.9.0 review R4)
SHAPES = re.compile(r"(?<![A-Za-z0-9/._-])(sk-[A-Za-z0-9_-]{16,}|hf_[A-Za-z0-9]{16,}|ghp_[A-Za-z0-9]{20,}"
                    r"|github_pat_\w{20,}|AIza[0-9A-Za-z_-]{35})|(?i:\bbearer\s+)[A-Za-z0-9._~+/=-]{8,}")
HEADER_FORMS = re.compile(r"(?i)([\"']?)\b(x-api-key|api[_-]?key|authorization|proxy-authorization)\1(\s*[:=]\s*)"
                          r"(?:(\")[^\"\n]*\"?|(')[^'\n]*'?|(?:bearer\s+|basic\s+)?[^\s\"'}]+)")
MIN_KEY = 8          # a shorter "key" would blank ordinary words


PREFIX_MIN = 4       # v0.16.0: a key cut at a text boundary keeps a prefix this long or longer


def mask_cut_tail(text: str, keys: Iterable[str | None] = ()) -> str:
    """`text` with a trailing prefix (at least PREFIX_MIN characters) of any literal key masked: what is left of a key
    that a length limit cut in two."""
    for k in keys:
        if not k or len(k) < MIN_KEY:
            continue
        for n in range(min(len(k) - 1, len(text)), PREFIX_MIN - 1, -1):
            if text.endswith(k[:n]):
                return text[:-n] + "***"
    return text


def scrub(text: str, keys: Iterable[str | None] = ()) -> str:
    """`text` with every literal key (at least MIN_KEY characters), header-form value and key shape as ***."""
    if not text:
        return text
    from .keys import values as _key_values    # v0.60.0: every set key variable, not only the one in use
    for k in (*keys, *_key_values()):
        if k and len(k) >= MIN_KEY:
            text = text.replace(k, "***")
    text = scrub_registered(text)          # v0.28.0: plugin-registered token forms (<canary>) and literals
    def header(m: re.Match) -> str:
        q = m[4] or m[5] or ""           # a quoted value runs to its closing quote or the end of the line (N1)
        closed = q and m[0].endswith(q) and len(m[0]) > len(m[1] + m[2] + m[1] + m[3]) + 1
        return f"{m[1]}{m[2]}{m[1]}{m[3]}{q}***{q if closed else ''}"
    text = HEADER_FORMS.sub(header, text)
    return SHAPES.sub(lambda m: "Bearer ***" if m[0].lower().startswith("bearer") else "***", text)


# ---------------------------------------------------------------- v0.28.0
# Registered secrets: plugins hand over DATA, never a regex. `secret_token_forms()` gives token forms (a literal prefix,
# one bounded character class from FORM_ALPHABETS, a literal suffix); the core builds the pattern itself (escaped
# literals around `[class]{n}`, case-insensitive: linear by construction, timed by tests/test_regex_sweep.py through
# SAMPLE_FORMS). `secret_literals()` gives exact strings (the canary AWS secret while its variable is set). `scrub`
# masks both everywhere it runs; the store applies `scrub_registered` to every string it writes and reads.
CANARY_MASK = "<canary>"
FORM_ALPHABETS = {"a-z2-7": "[a-z2-7]"}
FORM_KEYS = frozenset({"name", "prefix", "alphabet", "length", "suffix"})
FORM_MIN, FORM_MAX = 16, 64            # token length bounds
FORM_LITERAL_MAX = 255
SAMPLE_FORMS = ({"name": "sample-dns", "prefix": "t", "alphabet": "a-z2-7", "length": 26, "suffix": ".zone.example"},
                {"name": "sample-http", "prefix": "/c/", "alphabet": "a-z2-7", "length": 26, "suffix": ""},
                {"name": "sample-image", "prefix": "/i/", "alphabet": "a-z2-7", "length": 26, "suffix": ".png"})
_SOURCES: list = []                    # callables -> (forms, literals[, hashes]); plugins.py registers the loader's one
# v0.28.0 (field trial major): literals known by hash only. A plugin gives {name, sha256, length,
# alphabet}; the core masks every run of exactly `length` characters of that alphabet (bounded on both sides) whose
# sha256 is listed, so a secret is masked without anyone keeping it (the canary AWS secret after its variable is gone)
HASH_ALPHABETS = {"base64": "A-Za-z0-9+/"}
HASH_KEYS = frozenset({"name", "sha256", "length", "alphabet"})
HASH_MIN, HASH_MAX = 16, 128
SAMPLE_HASHED = ({"name": "sample-aws-secret", "sha256": "0" * 64, "length": 40, "alphabet": "base64"},)
_HEXCHARS = frozenset("0123456789abcdef")
_BUILT: dict = {}


def register_source(fn) -> None:
    if fn not in _SOURCES:
        _SOURCES.append(fn)


def _literal_ok(s) -> bool:
    return isinstance(s, str) and len(s) <= FORM_LITERAL_MAX and all(33 <= ord(c) < 127 for c in s)


def form_problem(form) -> str | None:
    """Why a token form is refused, or None."""
    if not isinstance(form, dict) or set(form) != FORM_KEYS:
        return f"a token form is a dict with exactly {', '.join(sorted(FORM_KEYS))}"
    if form["alphabet"] not in FORM_ALPHABETS:
        return f"alphabet must be one of {', '.join(FORM_ALPHABETS)}"
    n = form["length"]
    if isinstance(n, bool) or not isinstance(n, int) or not FORM_MIN <= n <= FORM_MAX:
        return f"length must be {FORM_MIN}-{FORM_MAX}"
    if not (_literal_ok(form["prefix"]) and _literal_ok(form["suffix"])):
        return "prefix and suffix are printable ASCII without spaces, at most 255 characters"
    if len(form["prefix"]) + len(form["suffix"]) < 1:
        return "a token form needs a literal prefix or suffix"
    if not isinstance(form["name"], str) or not 1 <= len(form["name"]) <= 40:
        return "name must be 1-40 characters"
    return None


def hashed_problem(item) -> str | None:
    """Why a hashed-literal entry is refused, or None."""
    if not isinstance(item, dict) or set(item) != HASH_KEYS:
        return f"a hashed literal is a dict with exactly {', '.join(sorted(HASH_KEYS))}"
    if item["alphabet"] not in HASH_ALPHABETS:
        return f"alphabet must be one of {', '.join(HASH_ALPHABETS)}"
    n = item["length"]
    if isinstance(n, bool) or not isinstance(n, int) or not HASH_MIN <= n <= HASH_MAX:
        return f"length must be {HASH_MIN}-{HASH_MAX}"
    h = item["sha256"]
    if not isinstance(h, str) or len(h) != 64 or set(h) - _HEXCHARS:
        return "sha256 must be 64 lowercase hex characters"
    if not isinstance(item["name"], str) or not 1 <= len(item["name"]) <= 40:
        return "name must be 1-40 characters"
    return None


def hashed_pattern(alphabet: str, length: int) -> re.Pattern:
    """Runs of exactly `length` characters of the alphabet, not part of a longer run (linear: one bounded class
    between two single-character look-arounds)."""
    key = ("#", alphabet, length)
    rx = _BUILT.get(key)
    if rx is None:
        c = HASH_ALPHABETS[alphabet]
        rx = re.compile(f"(?<![{c}])[{c}]{{{length}}}(?![{c}])")
        if len(_BUILT) > 256:
            _BUILT.clear()
        _BUILT[key] = rx
    return rx


def form_pattern(form) -> re.Pattern | None:
    """The linear pattern of a valid token form (cached), or None for an invalid one."""
    if form_problem(form) is not None:
        return None
    key = (form["prefix"], form["alphabet"], form["length"], form["suffix"])
    rx = _BUILT.get(key)
    if rx is None:
        rx = re.compile("(?i)" + re.escape(form["prefix"]) + FORM_ALPHABETS[form["alphabet"]] + "{%d}" % form["length"]
                        + re.escape(form["suffix"]))
        if len(_BUILT) > 256:
            _BUILT.clear()
        _BUILT[key] = rx
    return rx


def registered() -> tuple[list[re.Pattern], list[str], list]:
    """(patterns, literals, [(run pattern, sha256 set)]) from the registered sources now; a failing source gives
    nothing (never raises)."""
    pats: list[re.Pattern] = []
    lits: list[str] = []
    hashed: dict = {}
    for fn in list(_SOURCES):
        try:
            got = fn()
            forms, literals = got[0], got[1]
            hashes = got[2] if len(got) > 2 else ()
        except Exception:  # noqa: BLE001 — scrubbing never fails because a plugin did
            continue
        for h in hashes or ():
            if hashed_problem(h) is None:
                hashed.setdefault((h["alphabet"], h["length"]), set()).add(h["sha256"])
        for f in forms or ():
            rx = form_pattern(f)
            if rx is not None and rx not in pats:
                pats.append(rx)
        lits += [s for s in literals or () if isinstance(s, str) and len(s) >= MIN_KEY and s not in lits]
    runs = [(hashed_pattern(a, n), frozenset(hs)) for (a, n), hs in sorted(hashed.items())]
    return pats, sorted(lits, key=len, reverse=True), runs


def scrub_registered(text: str, extras: tuple | None = None) -> str:
    """`text` with the registered literals as *** and every registered token form as <canary>."""
    if not text or not isinstance(text, str):
        return text
    pats, lits, *rest = extras if extras is not None else registered()
    for rx in pats:                        # forms first: a whole canary becomes <canary>, then any literal left
        text = rx.sub(CANARY_MASK, text)
    for s in lits:
        text = text.replace(s, "***")
    for rx, hs in (rest[0] if rest else ()):
        text = rx.sub(lambda m: "***" if _sha(m[0]) in hs else m[0], text)
    return text


def _sha(s: str) -> str:
    import hashlib
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def scrub_keys_tree(value, keys: Iterable[str | None]):
    """v0.52.1: every string in a JSON-like value (dict keys too) through `scrub` with the key in use."""
    if isinstance(value, str):
        return scrub(value, keys)
    if isinstance(value, list):
        return [scrub_keys_tree(v, keys) for v in value]
    if isinstance(value, tuple):
        return tuple(scrub_keys_tree(v, keys) for v in value)
    if isinstance(value, dict):
        return {scrub(k, keys) if isinstance(k, str) else k: scrub_keys_tree(v, keys) for k, v in value.items()}
    return value


def scrub_evidence(evidence, keys: Iterable[str | None]):
    """v0.52.1: measured evidence with every reply-derived string (value, note) scrubbed of the key in use
    before anything stores it (a served id, listing id or header that echoes the key). None stays None."""
    if evidence is None:
        return None
    keys = [k for k in keys if k]
    if not keys:
        return evidence
    out = []
    for e in evidence:
        v, n = scrub_keys_tree(e.value, keys), scrub(e.note, keys) if isinstance(e.note, str) else e.note
        out.append(e if (v == e.value and n == e.note) else e.model_copy(update={"value": v, "note": n}))
    return out


def scrub_tree(value, extras: tuple | None = None):
    """Every string in a JSON-like value (dict keys too), scrubbed with the registered secrets."""
    extras = registered() if extras is None else extras
    if not any(extras):
        return value
    if isinstance(value, str):
        return scrub_registered(value, extras)
    if isinstance(value, list):
        return [scrub_tree(v, extras) for v in value]
    if isinstance(value, tuple):
        return tuple(scrub_tree(v, extras) for v in value)
    if isinstance(value, dict):
        return {scrub_tree(k, extras) if isinstance(k, str) else k: scrub_tree(v, extras) for k, v in value.items()}
    return value
