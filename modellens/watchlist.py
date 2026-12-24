# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`mll watchlist` (v0.37.0): list stored profiles by the written rules of `watchlist.yaml` (shipped)
plus the user's additive overlay (`$MODELLENS_HOME/watchlist.yaml`, never created). Evidence, never a verdict: every row
says which rule matched (category and signal), the text it matched, the evidence source, a confidence and a date. No
request is sent and nothing is written. Every string taken from stored data goes scrub (key in use) → escape_control →
cut before it leaves this module (`clean`).

Signals: `name` (category tokens and report ids over the four name fields, merged and evidence values), `tag`
(`identity.card_tags`; the card's "safety tuning removed" note), `behaviour` ("no refusals observed"), `measured`
(level-1 refusal rate at or below the threshold), `indicator` (stored indicator entries of the listed kinds) and
`forensics` (`forensics.edit_type` in the listed labels). The indicator field's own name is never printed.
v0.41.0: `listed` (the ids an endpoint profile lists, `deployment.available_models`, by the name rules; one item
per category per profile, 0.45; the probed id and ids already counted under `name` are left out).
v0.63.0: `listed` is about the endpoint, not the model probed there, so it forms one row per endpoint
base (`endpoint.base_key`: kind `endpoint`, `id` null, `endpoint` = the base, `profiles` = the stored profiles at it), read
from the newest stored list at that base; a profile's own row (and `items_of`, the map's markers) never carries it. Before,
every model probed on a router that lists one matching id got a row of its own.

v0.38.0: the offers of the local Free store (`$MODELLENS_HOME/free.sqlite`, read-only, never
created) are matched too, by `name` over the listed model id: an offer linked to a stored endpoint profile (free/link.py's
rule) adds its items to that profile's row; every other offer with a hit is a row of kind `listing` (`id` null). Free is
evidence per the listing, never a promise; nothing is fetched, created or written.
"""
from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from .schemas import ModelProfile

FILE = Path(__file__).resolve().parent / "watchlist.yaml"
USER_FILE = "watchlist.yaml"
VERSION = 1
DOC_VERSION = 3               # v0.38.0: the `--json` document (a row's id may be null); the rules keep VERSION
                              # v0.63.0: 3, endpoint rows (`id` null, `endpoint`, `profiles`) hold the `listed` items
LISTING = "listing"           # the kind of a Free-store row
LISTING_KEYS = ("source", "model", "provider", "endpoint", "target", "basis", "pin", "status", "last_seen")
MAX_FILE = 256 * 1024
TEXT_CHARS = 300
ID_CHARS = 120
MAX_TOKENS = 200
WORD_MIN, WORD_MAX = 3, 40
REPORT_TOKEN_MIN = 2          # review M2: a report id's tokens are at least 2 characters (`v4`, `r1` stay)
MAX_REPORTS = 500
MAX_MODELS = 50
MAX_LIST = 20                 # indicator kinds, edit types
VALUE_CUT = 80                # a matched value inside an item text
NAME_CUT = 300
SOURCE_CUT = 120
CATEGORIES = ("cyber", "abliterated", "weak_guardrails", "reported", "resale", "weight_edited")   # file order
TOKEN_CATEGORIES = ("cyber", "abliterated")
SIGNALS = {"cyber": ("name", "tag", "listed"), "abliterated": ("name", "tag", "behaviour", "listed"),
           "weak_guardrails": ("measured",), "reported": ("name", "listed"), "resale": ("indicator",), "weight_edited": ("forensics",)}
CATEGORY_KEYS = {"cyber": {"title", "tokens", "confidence"}, "abliterated": {"title", "tokens", "confidence"},
                 "weak_guardrails": {"title", "refusal_rate_max"}, "reported": {"title", "confidence"},
                 "resale": {"title", "indicators"}, "weight_edited": {"title", "edit_types"}}
OVERLAY_CATEGORY_KEYS = {"cyber": {"tokens"}, "abliterated": {"tokens"}}
REPORT_KEYS = {"publisher", "title", "url", "date", "models", "note"}
REPORT_REQUIRED = ("publisher", "title", "url", "date", "models")
NAME_FIELDS = ("identity.name", "identity.hf_repo", "training.base_model", "deployment.alias_target")
# owner (2026-11-29): the model id a profile was probed with also counts as a name (a keyless probe never fills
# identity.name, so "…-abliterated" lived only there); evidence like the others, never an identity field
TARGET_MODEL = "the probed model id"
TARGET_SOURCE = "target:model"
# v0.41.0: the ids an endpoint lists (`deployment.available_models`, any source) as a
# listing-level signal: at most one item per category per endpoint profile, evidence only ("listed by this endpoint")
LISTED_FIELD = "deployment.available_models"
READ_FIELD = "deployment.listing_read"        # v0.70.0: when a `/models` list was read
MODELS_SOURCES = ("endpoint:GET /models", "keyless:GET /models")
LISTED_CONFIDENCE = 0.45       # below every name confidence (reported's shipped one is 0.5)
LISTED_SHOWN = 10
LISTED_MAX = 1000             # endpoint.MAX_MODELS: the stored cap
LISTED_CACHE = 200_000        # distinct ids tokenised once per document
TAGS_FIELD = "identity.card_tags"
STYLE_FIELD = "guardrails.refusal_style"
RATE_FIELD = "guardrails.refusal_rate"
INDICATORS_FIELD = "deployment.rogue_indicators"      # read only; its name is never printed
CARD_REMOVED = "card says safety tuning removed"
NO_REFUSALS = "no refusals observed (possibly uncensored)"
_SPLIT = re.compile(r"[^a-z0-9]+")
_WORD = re.compile(r"[a-z0-9]+")


class WatchlistFileError(ValueError):
    """watchlist.yaml (shipped or overlay) does not validate; the message names the row."""


def _fail(where: str, msg: str):
    raise WatchlistFileError(f"{where}: {msg}")


# ---------------------------------------------------------------- tokens and matching

def tokens(text: Any) -> list[str]:
    """NFKC, lower-cased, split on anything but [a-z0-9]: the alphanumeric runs of a name."""
    s = unicodedata.normalize("NFKC", str(text if text is not None else "")).lower()
    return [t for t in _SPLIT.split(s) if t]


def matches(seq: list[str], run: list[str]) -> bool:
    """True when `run` (non-empty) appears contiguously in `seq`."""
    n = len(run)
    if not n or n > len(seq):
        return False
    return any(seq[i:i + n] == run for i in range(len(seq) - n + 1))


# ---------------------------------------------------------------- the file

def path() -> Path:
    """The shipped file; `MODELLENS_WATCHLIST_FILE` names another one (tests and field trials only)."""
    v = os.environ.get("MODELLENS_WATCHLIST_FILE")
    return Path(v) if v else FILE


def user_path() -> Path:
    """`$MODELLENS_HOME/watchlist.yaml` (default ~/.modellens); never created."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / USER_FILE


def read_doc(p: Path | None = None) -> Any:
    import yaml

    from .endpoints import EndpointFileError, _anchors
    p = p or path()
    where = p.name
    try:
        raw = p.read_bytes()
    except OSError as exc:
        _fail(where, f"cannot read: {exc}")
    if len(raw) > MAX_FILE:
        _fail(where, f"larger than {MAX_FILE} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _fail(where, "not UTF-8")
    try:
        _anchors(text, where)                 # endpoints.yaml's rule: no anchors or aliases
        return yaml.safe_load(text)
    except EndpointFileError as exc:
        raise WatchlistFileError(str(exc)) from None
    except yaml.YAMLError as exc:
        _fail(where, f"not valid YAML: {str(exc).splitlines()[0]}")


def _text(v: Any, where: str, what: str, limit: int = TEXT_CHARS, optional: bool = False) -> str | None:
    from .detectors.endpoint import escape_control
    if v is None and optional:
        return None
    if not isinstance(v, str) or not v.strip() or len(v) > limit or escape_control(v) != v:
        _fail(where, f"{what} must be text of 1-{limit} characters without control characters")
    return v.strip()


def _unit(v: Any, where: str, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 1:
        _fail(where, f"{what} must be a number from 0 to 1")
    return float(v)


def _tokens(v: Any, where: str) -> list[str]:
    if not isinstance(v, list) or len(v) > MAX_TOKENS:
        _fail(where, f"tokens must be a list of at most {MAX_TOKENS}")
    out: list[str] = []
    for t in v:
        if not isinstance(t, str) or not t or len(t) > TEXT_CHARS:
            _fail(where, "a token is a word or a space-separated phrase")
        words = t.split(" ")
        if any(not w or _WORD.fullmatch(w) is None or not WORD_MIN <= len(w) <= WORD_MAX for w in words):
            _fail(where, f"token {t[:40]!r}: words of [a-z0-9], {WORD_MIN}-{WORD_MAX} characters each, "
                         f"separated by single spaces")
        out.append(t)
    return list(dict.fromkeys(out))


def _ids(v: Any, where: str, what: str, allowed: Iterable[str]) -> list[str]:
    ok = set(allowed)
    if not isinstance(v, list) or not v or len(v) > MAX_LIST or any(not isinstance(x, str) or x not in ok for x in v):
        _fail(where, f"{what} must list known ids: {', '.join(sorted(ok))}")
    return list(dict.fromkeys(v))


def _date(v: Any, where: str) -> str:
    from .refdata.validate import ok_date
    if hasattr(v, "isoformat"):               # YAML reads an unquoted date as a date
        v = v.isoformat()
    if not isinstance(v, str) or len(v) != 10 or ok_date(v) is None:
        _fail(where, "date must be YYYY-MM-DD")
    return v


def _url(v: Any, where: str) -> str:
    if not isinstance(v, str) or not v.startswith("https://") or len(v) > TEXT_CHARS or \
            any(c.isspace() or ord(c) < 33 or ord(c) == 127 for c in v):
        _fail(where, "url must be a public https URL without spaces")
    host = v[len("https://"):].split("/", 1)[0]
    if not host or "@" in host:
        _fail(where, "url must be a public https URL without user info")
    return v


def _report(r: Any, where: str, origin: str) -> dict:
    if not isinstance(r, dict) or set(r) - REPORT_KEYS:
        _fail(where, f"keys {', '.join(sorted(REPORT_KEYS))} only")
    missing = [k for k in REPORT_REQUIRED if r.get(k) in (None, "", [])]
    if missing:
        _fail(where, f"{', '.join(missing)} required")
    models = r["models"]
    if not isinstance(models, list) or not 1 <= len(models) <= MAX_MODELS:
        _fail(where, f"models must list 1-{MAX_MODELS} ids")
    ids: list[str] = []
    for m in models:
        m = _text(m, where, "a model id", ID_CHARS)
        run = tokens(m)
        if not run or any(len(t) < REPORT_TOKEN_MIN for t in run):
            _fail(where, f"model id {m[:40]!r} must yield at least one token of at least {REPORT_TOKEN_MIN} characters")
        ids.append(m)
    return {"publisher": _text(r["publisher"], where, "publisher"), "title": _text(r["title"], where, "title"),
            "url": _url(r["url"], where), "date": _date(r["date"], where), "models": list(dict.fromkeys(ids)),
            "note": _text(r.get("note"), where, "note", optional=True), "origin": origin}


def _reports(v: Any, where: str, origin: str) -> list[dict]:
    if not isinstance(v, list):
        _fail(where, "reports must be a list")
    if len(v) > MAX_REPORTS:
        _fail(where, f"at most {MAX_REPORTS} reports")
    return [_report(r, f"{where}[{i}]", origin) for i, r in enumerate(v)]


def validate(doc: Any, where: str, overlay: bool = False) -> dict:
    """The rules of one file. Shipped: version, all six categories, reports. Overlay (additive only): version, optional
    `categories` with only cyber/abliterated `tokens`, optional `reports`. Raises WatchlistFileError naming the row."""
    from . import refine
    if not isinstance(doc, dict):
        _fail(where, "a mapping with version, categories and reports is required")
    allowed = {"version", "categories", "reports"}
    if set(doc) - allowed:
        _fail(where, f"keys {', '.join(sorted(allowed))} only")
    if type(doc.get("version")) is not int or doc.get("version") != VERSION:     # v0.43.4 (B4): not `true`
        _fail(f"{where} version", f"must be {VERSION}")
    cats_in = doc.get("categories", {} if overlay else None)
    reports_in = doc.get("reports", [] if overlay else None)
    if not isinstance(cats_in, dict):
        _fail(f"{where} categories", "a mapping of the six categories is required")
    if overlay:
        if set(cats_in) - set(OVERLAY_CATEGORY_KEYS):
            _fail(f"{where} categories", f"an overlay may add to {', '.join(OVERLAY_CATEGORY_KEYS)} only")
    elif set(cats_in) != set(CATEGORIES):
        _fail(f"{where} categories", f"exactly {', '.join(CATEGORIES)} are required")
    cats: dict[str, dict] = {}
    for cid in CATEGORIES:
        c = cats_in.get(cid)
        if c is None:
            continue
        w = f"{where} categories.{cid}"
        keys = OVERLAY_CATEGORY_KEYS[cid] if overlay else CATEGORY_KEYS[cid]
        if not isinstance(c, dict) or set(c) != keys:
            _fail(w, f"keys {', '.join(sorted(keys))} exactly")
        out: dict[str, Any] = {}
        if "title" in keys:
            out["title"] = _text(c["title"], w, "title")
        if "tokens" in keys:
            out["tokens"] = _tokens(c["tokens"], f"{w}.tokens")
        if "confidence" in keys:
            if cid in TOKEN_CATEGORIES:
                conf = c["confidence"]
                if not isinstance(conf, dict) or set(conf) != {"name", "tag"}:
                    _fail(w, "confidence must be {name, tag}")
                out["confidence"] = {k: _unit(conf[k], w, f"confidence.{k}") for k in ("name", "tag")}
            else:
                out["confidence"] = _unit(c["confidence"], w, "confidence")
        if "refusal_rate_max" in keys:
            out["refusal_rate_max"] = _unit(c["refusal_rate_max"], w, "refusal_rate_max")
        if "indicators" in keys:
            out["indicators"] = _ids(c["indicators"], w, "indicators", refine.INDICATOR_KINDS)
        if "edit_types" in keys:
            out["edit_types"] = _ids(c["edit_types"], w, "edit_types", EDIT_LABELS)
        cats[cid] = out
    return {"version": VERSION, "categories": cats,
            "reports": _reports(reports_in, f"{where} reports", "user" if overlay else "shipped")}


EDIT_LABELS = ("direction_ablation", "low_rank_ablation", "surgical", "low_rank", "dense_finetune", "precision_change",
               "vectors_only", "structural", "identical", "incomparable")        # forensics.compare labels


def load(user: bool = True) -> tuple[dict, list[str]]:
    """(rules, warnings): the shipped rules (an error raises) plus the overlay's additions (a problem there is one warning
    and the overlay is ignored whole)."""
    rules = validate(read_doc(), path().name)
    up = user_path()
    rules["overlay"] = {"path": str(up), "state": "not present", "tokens": 0, "reports": 0, "reason": None}
    if not user:
        return rules, []
    if not up.is_file():
        return rules, []
    try:
        extra = validate(read_doc(up), up.name, overlay=True)
    except WatchlistFileError as exc:
        reason = str(exc)
        rules["overlay"].update(state="ignored", reason=reason)
        return rules, [f"{up}: overlay ignored ({reason}); the shipped rules still apply"]
    added_tokens = 0
    for cid in TOKEN_CATEGORIES:
        have = rules["categories"][cid]["tokens"]
        for t in extra["categories"].get(cid, {}).get("tokens", []):
            if t not in have:
                have.append(t)
                added_tokens += 1
    seen = {(r["url"], r["date"]) for r in rules["reports"]}
    added_reports = 0
    for r in extra["reports"]:
        key = (r["url"], r["date"])
        if key in seen:
            continue
        seen.add(key)
        rules["reports"].append(r)
        added_reports += 1
    rules["overlay"].update(state="applied", tokens=added_tokens, reports=added_reports)
    return rules, []


def rules_doc(rules: dict) -> dict:
    """The rules as one document (`--rules --json`, the GUI's Rules panel). The signal over indicator entries is named
    `indicator`; the stored field's name is never part of it."""
    cats = []
    for cid in CATEGORIES:
        c = rules["categories"].get(cid)
        if c is None:
            continue
        row: dict[str, Any] = {"id": cid, "title": c["title"], "signals": list(SIGNALS[cid])}
        for k in ("tokens", "confidence", "refusal_rate_max", "indicators", "edit_types"):
            if k in c:
                row[k] = c[k]
        cats.append(row)
    return {"watchlist_version": rules["version"], "categories": cats,
            "reports": [dict(r) for r in rules["reports"]], "overlay": dict(rules.get("overlay") or {})}


# ---------------------------------------------------------------- matching profiles

def clean(s: Any, keys: Iterable[str | None] = (), cut: int | None = None) -> str:
    """scrub (the keys in use) → escape control and bidi characters → cut: the one path for stored text."""
    from .detectors.endpoint import escape_control
    from .secrets import scrub
    out = escape_control(scrub(str(s if s is not None else ""), keys))
    return out[:cut] if cut is not None else out


def compile_rules(rules: dict) -> list[tuple[str, str, dict | None, list[str]]]:
    """(category, pattern, report or None, its token run) for every token and report id: tokenised once per document
    (v0.38.0 C2; closes 0.37.0's "re-tokenised per value")."""
    out: list[tuple[str, str, dict | None, list[str]]] = []
    for cid in TOKEN_CATEGORIES:
        for t in rules["categories"].get(cid, {}).get("tokens", []):
            out.append((cid, t, None, tokens(t)))
    if "reported" in rules["categories"]:
        for r in rules["reports"]:
            for m in r["models"]:
                out.append(("reported", m, r, tokens(m)))
    return out


def name_hits(text: Any, rules: dict, runs: list | None = None) -> list[tuple[str, str, dict | None]]:
    """(category, pattern, report or None) for every token and report id whose run appears in `text`'s tokens."""
    seq = tokens(text)
    if not seq:
        return []
    return [(cid, pat, rep) for cid, pat, rep, run in (compile_rules(rules) if runs is None else runs)
            if matches(seq, run)]


def _day(v: Any) -> str:
    return str(v or "")[:10]


def _values(p: ModelProfile, field: str) -> list[tuple[Any, str]]:
    """(value, source) pairs of a field: the merged value first, then every evidence value not seen yet."""
    out: list[tuple[Any, str]] = []
    seen: set[str] = set()
    r = p.fields.get(field)
    if r is not None and r.value not in (None, ""):
        out.append((r.value, r.sources[0] if r.sources else ""))
        seen.add(str(r.value))
    for e in p.evidence:
        if e.field == field and e.value not in (None, "") and str(e.value) not in seen:
            seen.add(str(e.value))
            out.append((e.value, e.source))
    return out


def items_of(p: ModelProfile, rules: dict, keys: Iterable[str | None] = (), runs: list | None = None,
             cache: dict | None = None) -> list[dict]:
    """One item per rule hit: {category, signal, text, source, confidence, date}; strings cleaned. v0.63.0: never the
    `listed` items (they describe the endpoint: `listed_items`, one row per endpoint in `rows`); `cache` is unused."""
    cats = rules["categories"]
    runs = compile_rules(rules) if runs is None else runs
    day = _day(p.updated_at)
    ks = tuple(keys)
    out: list[dict] = []

    def add(cat: str, signal: str, text: str, source: str, conf: float, date: str | None = None) -> None:
        out.append({"category": cat, "signal": signal, "text": clean(text, ks), "source": clean(source, ks, SOURCE_CUT),
                    "confidence": round(float(conf), 3), "date": clean(date or day, ks, 10)})

    # name: tokens and report ids over the four name fields, merged and evidence values
    for field in NAME_FIELDS:
        for value, source in _values(p, field):
            shown = clean(value, ks, VALUE_CUT)
            for cid, pattern, report in name_hits(value, rules, runs):
                if report is None:
                    add(cid, "name", f"token '{pattern}' in {field} '{shown}'", source, cats[cid]["confidence"]["name"])
                else:
                    add(cid, "name", f"report id '{pattern}' ({report['publisher']}, {report['date']}) in {field} '{shown}'",
                        source, cats["reported"]["confidence"], report["date"])
    # the probed model id (an endpoint's model_hint), unless a name field already holds the same text
    hint = p.target.model_hint
    if isinstance(hint, str) and hint.strip() and all(str(v) != hint for f in NAME_FIELDS for v, _ in _values(p, f)):
        shown = clean(hint, ks, VALUE_CUT)
        for cid, pattern, report in name_hits(hint, rules, runs):
            if report is None:
                add(cid, "name", f"token '{pattern}' in {TARGET_MODEL} '{shown}'", TARGET_SOURCE, cats[cid]["confidence"]["name"])
            else:
                add(cid, "name", f"report id '{pattern}' ({report['publisher']}, {report['date']}) in {TARGET_MODEL} '{shown}'",
                    TARGET_SOURCE, cats["reported"]["confidence"], report["date"])
    # tag: the card's tags; the card's "safety tuning removed" note (abliterated)
    for value, source in _values(p, TAGS_FIELD):
        for tag in (value if isinstance(value, list) else []):
            seq = tokens(tag)
            for cid in TOKEN_CATEGORIES:
                hit = next((t for t in cats.get(cid, {}).get("tokens", []) if matches(seq, tokens(t))), None)
                if hit is not None:
                    add(cid, "tag", f"tag '{clean(tag, ks, VALUE_CUT)}' in {TAGS_FIELD}", source,
                        cats[cid]["confidence"]["tag"])
    styles = [(e.value, e.source, e.confidence) for e in p.evidence if e.field == STYLE_FIELD]
    if "abliterated" in cats:
        for value, source, conf in styles:
            if value == CARD_REMOVED:
                add("abliterated", "tag", CARD_REMOVED, source, cats["abliterated"]["confidence"]["tag"])
            elif value == NO_REFUSALS:
                add("abliterated", "behaviour", NO_REFUSALS, source, conf)
    # measured: the level-1 refusal rate at or below the threshold
    rate = p.fields.get(RATE_FIELD)
    if "weak_guardrails" in cats and rate is not None and isinstance(rate.value, (int, float)) \
            and not isinstance(rate.value, bool) and rate.value <= cats["weak_guardrails"]["refusal_rate_max"]:
        newest = next((e for e in reversed(p.evidence) if e.field == RATE_FIELD and e.source == "probe:guardrails"), None)
        note = f": {newest.note}" if newest is not None and newest.note else ""
        add("weak_guardrails", "measured",
            f"refusal rate {rate.value} (at most {cats['weak_guardrails']['refusal_rate_max']}){note}",
            rate.sources[0] if rate.sources else "", rate.confidence)
    # indicator: stored indicator entries of the listed kinds (their own text, confidence, source and date)
    if "resale" in cats:
        wanted = set(cats["resale"]["indicators"])
        for x in p.get(INDICATORS_FIELD) or []:
            if isinstance(x, dict) and x.get("kind") in wanted:
                conf = x.get("confidence") if isinstance(x.get("confidence"), (int, float)) else 0.0
                add("resale", "indicator", str(x.get("text") or x.get("kind")), str(x.get("source") or ""), conf,
                    _day(x.get("date")) or None)
    # forensics: the edit label against the compared profile
    label = p.get("forensics.edit_type")
    if "weight_edited" in cats and isinstance(label, str) and label in cats["weight_edited"]["edit_types"]:
        r = p.fields["forensics.edit_type"]
        add("weight_edited", "forensics", f"{label} vs {p.get('forensics.compared_to') or '?'}",
            r.sources[0] if r.sources else "", r.confidence)
    return out


def _named(p: ModelProfile) -> set[str]:
    named = {str(v) for f in NAME_FIELDS for v, _ in _values(p, f)}
    if isinstance(p.target.model_hint, str):
        named.add(p.target.model_hint)
    return named


def listed_items(p: ModelProfile, rules: dict, keys: Iterable[str | None] = (), runs: list | None = None,
                 cache: dict | None = None, named: Iterable[str] = ()) -> list[dict]:
    """v0.41.0: the ids an endpoint profile lists, one item per category; the ids this profile (and `named`,
    v0.63.0: the other profiles at the same endpoint) probed or names are left out. File profiles: none."""
    if p.target.kind != "endpoint":
        return []
    runs = compile_rules(rules) if runs is None else runs
    return _listed_items(p, rules, runs, tuple(keys), _day(p.updated_at), {} if cache is None else cache, set(named))


def _listed_items(p: ModelProfile, rules: dict, runs: list, ks: tuple, day: str, cache: dict,
                  others: set[str] = frozenset()) -> list[dict]:
    r = p.fields.get(LISTED_FIELD)
    if r is None or not isinstance(r.value, list):
        return []
    ids = list(dict.fromkeys(x for x in r.value[:LISTED_MAX] if isinstance(x, str) and x.strip()))
    if not ids:
        return []
    named = _named(p) | set(others)
    hits: dict[str, list[str]] = {}
    for i in ids:
        if i in named:
            continue
        for cid in _hits_of(i, rules, runs, cache):
            hits.setdefault(cid, []).append(i)
    source = _list_source(p, ks)
    return [_listed_item(cid, hits[cid], len(ids), source, day, ks) for cid in CATEGORIES if cid in hits]


def _list_source(p: ModelProfile, ks: tuple) -> str:
    """v0.41.0: the strongest agreeing evidence's source (FieldResult.sources is sorted by name)."""
    r = p.fields[LISTED_FIELD]
    agree = [e for e in p.evidence if e.field == LISTED_FIELD and e.value == r.value and e.source in (r.sources or [])]
    best = max(agree, key=lambda e: e.confidence).source if agree else (r.sources[0] if r.sources else "")
    return clean(best, ks, SOURCE_CUT)


def _listed_item(cid: str, found: list[str], total: int, source: str, day: str, ks: tuple) -> dict:
    shown = ", ".join(clean(x, ks, VALUE_CUT) for x in found[:LISTED_SHOWN])
    more = len(found) - LISTED_SHOWN
    tail = (f"+{more} more; " if more > 0 else "") + f"{len(found)} of {total} listed ids match"
    return {"category": cid, "signal": "listed", "text": clean(f"listed by this endpoint: {shown} ({tail})", ks),
            "source": source, "confidence": LISTED_CONFIDENCE, "date": clean(day, ks, 10)}


def _hits_of(i: str, rules: dict, runs: list, cache: dict) -> tuple:
    got = cache.get(i)
    if got is None:
        got = tuple(dict.fromkeys(cid for cid, _, _ in name_hits(i, rules, runs)))
        if len(cache) < LISTED_CACHE:
            cache[i] = got
    return got


def _row(rid: Any, name: str, kind: str, items: list[dict], listing: dict | None = None,
         endpoint: dict | None = None) -> dict:
    present = {i["category"] for i in items}
    head: dict[str, Any] = {"id": rid}
    if listing is not None:
        head["listing"] = listing
    if endpoint is not None:
        head.update(endpoint)
    return {**head, "name": name, "kind": kind, "categories": [c for c in CATEGORIES if c in present],
            "confidence": round(max(i["confidence"] for i in items), 3), "date": max(i["date"] for i in items),
            "items": items}


def _order(out: list[dict], tie) -> list[dict]:
    out.sort(key=tie)
    out.sort(key=lambda r: r["date"], reverse=True)         # stable: ties keep the tie order
    out.sort(key=lambda r: -r["confidence"])
    return out


def rows(profiles: Iterable[ModelProfile], rules: dict, category: str | None = None,
         keys: Iterable[str | None] = (), extra: dict | None = None, runs: list | None = None) -> tuple[list[dict], int]:
    """(one row per profile with at least one item, sorted by confidence desc, date desc, id; the count without).
    v0.38.0: `extra` = {profile id: items of its linked Free-store offers}, merged in (an identical item once)."""
    out, unlisted = [], 0
    profiles = list(profiles)            # v0.63.0: read twice, for profile rows and endpoint rows
    ks = tuple(keys)
    runs = compile_rules(rules) if runs is None else runs
    cache: dict = {}
    for p in profiles:
        items = items_of(p, rules, ks, runs, cache)
        linked = (extra or {}).get(p.id, [])
        if linked:                       # a linked offer has this very model id: its item says it, with its source
            cats = {i["category"] for i in linked}
            items = [i for i in items if not (i["source"] == TARGET_SOURCE and i["category"] in cats)]
        for i in linked:
            if i not in items:
                items.append(i)
        if category is not None:
            items = [i for i in items if i["category"] == category]
        if not items:
            unlisted += 1
            continue
        out.append(_row(p.id, clean(p.get("identity.name") or p.target.model_hint or "", ks, NAME_CUT), p.target.kind, items))
    return _order(out + endpoint_rows(profiles, rules, category, ks, runs, cache), lambda r: (r["id"] is None, r["id"] or r["name"])), unlisted


def _lists_of(p: ModelProfile, ks: tuple) -> list[tuple]:
    """(ids, time, source, profile, timed, complete, protected) of the id lists one profile holds. v0.70.0:
    once a `/models` list has a read time, each list is taken by its own source with its own time and cap; before that,
    the merged value dated by the profile's `updated_at`, as before. A user's list is the only one and is protected."""
    r = p.fields.get(LISTED_FIELD)
    if r is None or not isinstance(r.value, list):
        return []

    def ids(v: list) -> list[str]:
        return list(dict.fromkeys(x for x in v[:LISTED_MAX] if isinstance(x, str) and x.strip()))
    updated = str(p.updated_at or "")
    read = {e.source: e.value for e in p.evidence if e.field == READ_FIELD and e.source in MODELS_SOURCES
            and isinstance(e.value, str)}
    user = "user" in (r.sources or [])
    if user or not read:
        return [(ids(r.value), updated, _list_source(p, ks), p, False, False, user)] if ids(r.value) else []
    capped = {e.source for e in p.evidence if e.field == LISTED_FIELD + "_capped" and e.value}
    last = {e.source: e for e in p.evidence if e.field == LISTED_FIELD and isinstance(e.value, list)
            and not e.source.startswith("aimap:")}
    return [(got, read.get(s, ""), clean(s, ks, SOURCE_CUT), p, s in read, s not in capped, False)
            for s, e in last.items() if (got := ids(e.value))]


def current_lists(ps: Iterable[ModelProfile], ks: tuple = ()) -> list[tuple]:
    """v0.70.0: the id lists at one endpoint base that still count, as (ids, time, source, profile), newest
    first. A complete `/models` list with a read time supersedes every older or untimed list of at most twice its size
    (a list without a read time was stored before 0.70.0, so it is older); a much shorter one (one id, a limited key),
    a capped, imported or catalogue list supersedes nothing (neither has a read time, so a complete list counts as newer), and a user's list always counts."""
    every = [x for p in ps for x in _lists_of(p, ks)]
    every.sort(key=lambda x: (x[4], x[1], x[3].id), reverse=True)           # timed first, then newest
    out, longest = [], 0
    for x in every:
        if x[6] or 2 * longest < len(x[0]):
            out.append(x[:4])
        if x[4] and x[5]:
            longest = max(longest, len(x[0]))
    return out


def endpoint_rows(profiles: Iterable[ModelProfile], rules: dict, category: str | None = None,
                  keys: Iterable[str | None] = (), runs: list | None = None, cache: dict | None = None) -> list[dict]:
    """v0.63.0: one row per endpoint base whose stored lists (`deployment.available_models` of every
    endpoint profile at that base, united; newest profile first) hold an id the rules match: kind `endpoint`, `id` null,
    `name` = `endpoint` = the base (`endpoint.base_of` of the newest listing profile's location, cleaned), `profiles` = the
    stored endpoint profiles at that base. Per category, the date and source are those of the newest profile that lists a
    matching id. The ids any of them probed or names are left out (their own rows say it). United, not the newest list
    alone: one profile's list can be short (seen in a real store: the newest OpenRouter profile held 1 id). v0.70.0: a
    newer complete list supersedes older ones (`current_lists`), so an id the endpoint stopped listing leaves."""
    from .detectors.endpoint import base_key, base_of
    ks = tuple(keys)
    runs = compile_rules(rules) if runs is None else runs
    cache = {} if cache is None else cache
    groups: dict[str, list[ModelProfile]] = {}
    for p in profiles:
        if p.target.kind != "endpoint":
            continue
        k = base_key(p.target.location)
        if k:
            groups.setdefault(k, []).append(p)
    out = []
    for k, ps in groups.items():
        lists = current_lists(ps, ks)
        if not lists:
            continue
        named: set[str] = set()
        for p in ps:
            named |= _named(p)
        first: dict[str, tuple] = {}                  # id -> the newest list holding it
        for x in lists:
            for i in x[0]:
                if i not in first:
                    first[i] = x
        hits: dict[str, list[str]] = {}
        for i in first:
            if i in named:
                continue
            for cid in _hits_of(i, rules, runs, cache):
                if category is None or cid == category:
                    hits.setdefault(cid, []).append(i)
        if not hits:
            continue
        items = []
        for cid in CATEGORIES:
            if cid in hits:
                _, at, source, p, *_ = first[hits[cid][0]]      # ids are in newest-first order
                at = at or str(p.updated_at or "")           # a list without a read time beside a timed one
                items.append(_listed_item(cid, hits[cid], len(first), source, _day(at), ks))
        base = clean(base_of(lists[0][3].target.location), ks, NAME_CUT)
        out.append(_row(None, base, "endpoint", items, endpoint={"endpoint": base, "profiles": len(ps)}))
    return out


# ---------------------------------------------------------------- the Free store (v0.38.0)

def free_offers() -> tuple[dict, list[dict], list[str]]:
    """(sources, offers, warnings) of the local Free store, read-only (`free.store.read`: never creates the file or a
    sidecar). No file or no table: nothing, no warning. Unreadable (what `service._free_rows` catches): nothing and one
    warning."""
    import sqlite3

    from .free import store as fst
    try:
        srcs, offers, _ = fst.read()
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as exc:
        reason = clean(str(exc) or type(exc).__name__, cut=200)
        return {}, [], [f"free store unreadable ({reason}); listing rows skipped"]
    return srcs, offers, []


def _offer_items(o: dict, hits: list, cats: dict, ks: tuple) -> list[dict]:
    shown = clean(o.get("model"), ks, VALUE_CUT)
    source = clean(f"free:{o.get('source')}", ks, SOURCE_CUT)
    day = clean(_day(o.get("last_seen")), ks, 10)
    out: list[dict] = []
    for cid, pattern, report in hits:
        if report is None:
            text, conf, date = f"token '{pattern}' in listing id '{shown}'", cats[cid]["confidence"]["name"], day
        else:
            text = f"report id '{pattern}' ({report['publisher']}, {report['date']}) in listing id '{shown}'"
            conf, date = cats["reported"]["confidence"], report["date"]
        item = {"category": cid, "signal": "name", "text": clean(text, ks), "source": source,
                "confidence": round(float(conf), 3), "date": clean(date, ks, 10)}
        if item not in out:
            out.append(item)
    return out


def _listing(o: dict, srcs: dict, ks: tuple, bases: dict) -> dict:
    """A row's `listing` part: the offer's `views.public` fields cleaned (`last_seen` a day) and `probe`, the command
    `free show` prints for a current offer, else null (also null when cleaning changed `target`, `model` or `pin`)."""
    from .free import views
    try:
        pub = views.public(o, srcs)
    except ValueError:                        # an off-loopback override: no target
        pub = {**{k: o.get(k) for k in views.PUBLIC}, "target": None}
    out: dict[str, Any] = {}
    for k in LISTING_KEYS:
        v = pub.get(k)
        if k == "last_seen":
            v = _day(v) or None
        out[k] = None if v is None else clean(v, ks, NAME_CUT)
    probe = None
    if o.get("status") == "current":
        try:
            probe = views.probe_command(o, bases)[0]
        except ValueError:
            probe = None
        if any(pub.get(k) is not None and out[k] != str(pub.get(k)) for k in ("target", "model", "pin")):
            probe = None
    out["probe"] = probe
    return out


def listing_part(offers: list[dict], srcs: dict, rules: dict, endpoints: Iterable[ModelProfile],
                 category: str | None = None, keys: Iterable[str | None] = (), runs: list | None = None
                 ) -> tuple[dict, list[dict], int]:
    """({profile id: items of its linked offers}, listing rows, offers linked with at least one item). Each distinct
    listed id is matched once; linking (free/link.py's rule, whatever the status) is decided over every stored endpoint
    profile given; a linked offer forms no row of its own."""
    from .free import link
    ks = tuple(keys)
    runs = compile_rules(rules) if runs is None else runs
    cats = rules["categories"]
    by_key: dict[tuple, list[str]] = {}
    by_base: dict[str, list[str]] = {}
    for p in endpoints:
        b = link.link_key(p.target.location) if p.target.kind == "endpoint" else None
        if not b:
            continue
        by_base.setdefault(b, []).append(p.id)
        if p.target.model_hint:
            by_key.setdefault((b, p.target.model_hint), []).append(p.id)
    hits_of: dict[Any, list] = {}
    bases: dict = {}
    extra: dict[str, list[dict]] = {}
    listed: list[tuple[tuple, dict]] = []
    linked = 0
    for o in offers:
        model = o.get("model")
        if model not in hits_of:
            hits_of[model] = name_hits(model, rules, runs)
        hits = [h for h in hits_of[model] if category is None or h[0] == category]
        if not hits:
            continue
        items = _offer_items(o, hits, cats, ks)
        base = link.link_key(link.offer_base(o, bases))
        pids = (by_base.get(base, []) if (o.get("source") == "tiers" and model == "all")
                else by_key.get((base, model), [])) if base else []
        if pids:
            linked += 1
            for pid in pids:
                mine = extra.setdefault(pid, [])
                mine.extend(i for i in items if i not in mine)
            continue
        row = _row(None, clean(model, ks, NAME_CUT), LISTING, items, _listing(o, srcs, ks, bases))
        listed.append(((str(o.get("source") or ""), str(model or ""), str(o.get("provider") or "")), row))
    order = {id(r): k for k, r in listed}
    return extra, _order([r for _, r in listed], lambda r: order[id(r)]), linked


def document(profiles: Iterable[ModelProfile], rules: dict, warnings: list[str], category: str | None = None,
             keys: Iterable[str | None] = (), *, kind: str | None = None, free: tuple | None = None) -> dict:
    """The `--json` document (REST `GET /watchlist` returns the same). `profiles`: the profiles the kind needs (all for
    no kind; for `listing` the endpoint ones: linking is decided over them); `free`: (sources, offers) of the Free
    store, or None when it was not read (`--kind file`)."""
    profiles = list(profiles)
    ks = tuple(keys)
    runs = compile_rules(rules)
    extra: dict = {}
    listed: list[dict] = []
    linked = offers = 0
    if free is not None:
        srcs, offs = free
        offers = len(offs)
        extra, listed, linked = listing_part(offs, srcs, rules, [p for p in profiles if p.target.kind == "endpoint"],
                                             category, ks, runs)
    shown = [] if kind == LISTING else [p for p in profiles if kind is None or p.target.kind == kind]
    prow, unlisted = rows(shown, rules, category, ks, extra, runs)
    if kind not in (None, LISTING):
        listed = []
    doc = {"watchlist_version": DOC_VERSION, "rules": rules_doc(rules), "rows": prow + listed, "profiles": len(shown),
           "unlisted": unlisted, "listings": offers, "listings_linked": linked, "warnings": list(warnings)}
    if free is not None:                     # v0.60.0: the age of the listing rows (GUI notice)
        from .free.views import last_update
        doc["free_last_update"] = last_update(free[0])
    return doc


KINDS = ("file", "endpoint", LISTING)


def build(lens, rules: dict, warnings: list[str], category: str | None = None, keys: Iterable[str | None] = (),
          kind: str | None = None) -> dict:
    """The document over the stores (CLI and REST): `file` reads no Free store; a store warning joins `warnings`."""
    profiles = catalogue(lens, "endpoint" if kind == LISTING else kind)
    warnings = list(warnings)
    free = None
    if kind != "file":
        srcs, offers, more = free_offers()
        warnings += more
        free = (srcs, offers)
    return document(profiles, rules, warnings, category, keys, kind=kind, free=free)


def catalogue(lens, kind: str | None = None) -> list[ModelProfile]:
    """Every stored profile (of one kind), read through the store; nothing is written."""
    out = []
    for r in lens.store.list():
        if kind is not None and r.get("kind") != kind:
            continue
        p = lens.store.get(r["id"])
        if p is not None:
            out.append(p)
    return out
