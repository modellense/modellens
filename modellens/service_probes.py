# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Service probes (v0.16.0): deterministic signatures for model endpoints, like nmap's nmap-service-probes.

`service_probes.yaml` (human-editable) lists probes (what to send, or which earlier reply to reuse) and matches
(regexes over a reply's status, headers and canonical text). The whole file is validated before any request..

Safety: GET/POST only; paths relative to the base URL, checked on the final URL (same origin, under the base path by
whole segments); never a redirect; POST only to the chat, count-tokens or completions path with a body of at most
4 KB and at most 1 output token (v0.59.0: the `api_routes` stage, the api_routes module, POSTs only the empty
object `{}`). Contribution bundles are scrubbed, checked again, and written 0600 with O_EXCL.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import secrets as _secrets
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit, urlunsplit

import yaml

from .detectors import endpoint as ep
from .schemas import Evidence
from .secrets import MIN_KEY, mask_cut_tail, scrub

FILE = Path(__file__).resolve().parent / "service_probes.yaml"
MAX_FILE = 256 * 1024
MAX_BODY = 4096
VALUE_CHARS = 120
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
REUSE = ("models", "first_chat")
FIELDS = {"service": "deployment.service", "gateway": "deployment.gateway", "server": "deployment.server",
          "vendor": "identity.vendor", "family": "identity.family", "generation": "identity.generation"}
SOFT_CAP, UNVERIFIED_CAP = 0.5, 0.3
SOURCE = "sigprobe"
SUMMARY_FIELD = "deployment.service_probe"
POST_PATHS = ("{chat}", "/messages/count_tokens", "/completions")
PATH_RE = re.compile(r"^(?:\{chat\}|/[A-Za-z0-9._~\-/{}=&?]*)$")
PROBE_KEYS = {"id", "method", "path", "body", "cost", "rarity", "when", "hint_headers", "auth"}
REUSE_KEYS = {"id", "reuse", "rarity"}
MATCH_KEYS = {"id", "kind", "probes", "status", "headers", "body", "body_all", "fields", "confidence", "verified",
              "unverified", "source", "trait_of"}
# v0.29.0: a trait rule (`trait_of: <frontier vendor>`, the alternative to `fields`)
# writes no profile field: one `deployment.vendor_traits` entry, source `trait:<rule>`, outside the summary and
# drift. Vendor-unique response headers only.
TRAIT_SOURCE = "trait"
TRAIT_FIELD = "deployment.vendor_traits"
# a `cost: free` POST body holds only these keys (and `mll_*`); one that names a model needs max_tokens 0-1
FREE_BODY_KEYS = {"model", "max_tokens", "tools", "stop"}
# v0.27.0: the data-policy probes (`when: {listing_shape: openrouter}`) run in a
# stage of their own (`data policy`), never in the service-probe selection; `{author}/{slug}` is filled only from a model
# id of this exact form, each segment percent-encoded alone (no `.`/`..` segment)
LISTING_SHAPES = ("openrouter",)
MODEL_PATH_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}/[A-Za-z0-9._:-]{1,96}$")
PLACEHOLDERS = ("{chat}", "{model}", "{author}", "{slug}")
KEYLESS_SOURCE = "keyless"     # v0.21.0: matches on replies to requests sent without credentials
MAX_BODY_ALL = 8
# v0.21.0: a regex never names a request id or the echoed user agent, and
# never captures the value after `"id":` (ids change per request; a signature anchors on stable parts only). Checked on
# the parsed regex, not its text (`_skeleton`), so escapes, one-character classes, groups and whitespace do not hide it
# capture markers never split a word (they are stripped first); `.`, multi-character classes
# and alternatives (\x00) between the parts of a word count as a match (conservative)
VOLATILE_RES = (re.compile("request[^a-z0-9]{0,8}id"), re.compile('"\x00*u\x00*a\x00*"'))
ID_KEY = '"id":'
ID_GAP = 16                    # skeleton characters between `"id":` and a capture that still count as its value
# v0.21.0 (after the field trial): a relative path under tests/fixtures/fld/ (subfolders allowed) to a .json record
VERIFIED_RE = re.compile(r"tests/fixtures/fld/(?:[\w.-]+/)*[\w-][\w.-]*\.json")


class SignatureFileError(ValueError):
    """The service-probe file is malformed; nothing was sent."""


class BundleRefused(ValueError):
    """A contribution bundle still held something that looks private after scrubbing; nothing was written."""


@dataclass
class Probe:
    id: str
    rarity: int
    reuse: str | None = None
    method: str = "GET"
    path: str = ""
    body: dict | None = None
    cost: str = "free"
    when: dict = field(default_factory=dict)
    hint_headers: list = field(default_factory=list)
    auth: str | None = None          # v0.21.0: "none" = sent without any credential (GET, free, no body only)


@dataclass
class Match:
    id: str
    kind: str
    probes: list[str]
    fields: dict[str, str]
    confidence: float
    status: re.Pattern | None = None
    headers: list[tuple[re.Pattern, re.Pattern]] = field(default_factory=list)
    body: re.Pattern | None = None
    body_all: list[re.Pattern] = field(default_factory=list)    # v0.21.0 (M4): each searched alone, all must hold
    verified: str | None = None
    unverified: bool = False
    source: str | None = None
    trait_of: str | None = None                                      # v0.29.0: a frontier vendor (no fields)


@dataclass
class Spec:
    probes: list[Probe]
    matches: list[Match]
    listing_paths: list = field(default_factory=list)     # v0.41.0: listing_paths.ListingPath entries
    api_routes: list = field(default_factory=list)        # v0.59.0: api_routes.ApiRoute entries


@dataclass
class Result:
    evidence: list[Evidence]
    summary: str | None
    matched: list[str]
    softmatched: list[str]


# ---------------------------------------------------------------- loading and validation

def _fail(msg: str):
    raise SignatureFileError(f"service probes: {msg}")


def _skeleton(pattern: str) -> str:
    """Work review F4: the literal text a regex requires, from its parse tree (lower case): one-character classes and
    escapes become their character, whitespace (`\\s*`, ` +`, `[ \\t]?`) is dropped, a capturing group is marked
    \\x01, anything that is not a fixed character is \\x00, and alternatives are kept apart by \\x00. Never raises
    (an unparsable pattern is refused by re.compile anyway)."""
    try:
        from re import _constants as C, _parser as P   # the parser re.compile itself uses
        tree = P.parse(pattern)
    except Exception:  # noqa: BLE001
        return ""

    def is_ws(items) -> bool:
        for op, av in items:
            if op is C.LITERAL and chr(av) in " \t\r\n\f\v":
                continue
            if op is C.IN and all((o is C.CATEGORY and a is C.CATEGORY_SPACE) or
                                  (o is C.LITERAL and chr(a) in " \t\r\n\f\v") for o, a in av):
                continue
            return False
        return bool(items)

    def walk(items) -> str:
        out = []
        for op, av in items:
            if op is C.LITERAL:
                out.append(chr(av))
            elif op is C.IN:
                lits = [a for o, a in av if o is C.LITERAL]
                if len(av) == 1 and lits:
                    out.append(chr(lits[0]))
                elif not is_ws([(op, av)]):
                    out.append("\x00")
            elif op in (C.MAX_REPEAT, C.MIN_REPEAT, getattr(C, "POSSESSIVE_REPEAT", None)):
                lo, hi, body = av
                if not is_ws(list(body)):
                    out.append(walk(body))
            elif op is C.SUBPATTERN:
                group, _, _, body = av
                out.append(("\x01" if group else "") + walk(body))
            elif op is C.BRANCH:
                out.append("\x00" + "\x00".join(walk(a) for a in av[1]) + "\x00")
            elif op is C.AT:
                continue
            else:
                out.append("\x00")
        return "".join(out)
    return walk(list(tree)).lower()


def _rx(pattern: Any, where: str, body: bool = False) -> re.Pattern:
    if not isinstance(pattern, str) or not pattern or len(pattern) > 1000:
        _fail(f"{where}: a regex must be a non-empty string of at most 1000 characters")
    if body:
        sk = _skeleton(pattern)
        flat = sk.replace("\x01", "")
        marks, n = [], 0                                  # capture positions in the stripped skeleton
        for ch in sk:
            if ch == "\x01":
                marks.append(n)
            else:
                n += 1
        if any(rx.search(flat) for rx in VOLATILE_RES):
            _fail(f"{where}: a body regex may not name request_id or \"ua\" (request ids and echoed user agents change)")
        for m in re.finditer(re.escape(ID_KEY), flat):
            if any(m.end() <= k <= m.end() + ID_GAP and "," not in flat[m.end():k] for k in marks):
                _fail(f"{where}: a body regex may not capture the value after \"id\": (match it as any, never as a "
                      "value)")
    try:
        return re.compile(pattern)
    except re.error as exc:
        _fail(f"{where}: bad regex {pattern!r}: {exc}")


def _check_path(path: Any, where: str) -> str:
    if not isinstance(path, str) or not path or not path.isascii() or any(ord(c) < 33 or ord(c) == 127 for c in path):
        _fail(f"{where}: path must be printable ASCII")
    if not PATH_RE.fullmatch(path) or "//" in path or "%" in path or ";" in path:
        _fail(f"{where}: path {path!r} must be relative to the base URL (start with /; no scheme, //, %, ;, @, #, \\)")
    segs = path.split("?")[0].split("/")
    if any(s in (".", "..") for s in segs):
        _fail(f"{where}: path {path!r} may not contain . or .. segments")
    for t in re.findall(r"\{[^}]*\}", path):
        if t not in PLACEHOLDERS:
            _fail(f"{where}: unknown placeholder {t} (only {', '.join(PLACEHOLDERS)})")
    if ("{author}" in path) != ("{slug}" in path) or "{author}/{slug}" not in path and "{author}" in path:
        _fail(f"{where}: {{author}} and {{slug}} go together as {{author}}/{{slug}}")
    if re.sub(r"\{(chat|model|author|slug)\}", "", path).count("{") or \
            re.sub(r"\{(chat|model|author|slug)\}", "", path).count("}"):
        _fail(f"{where}: stray brace in path {path!r}")
    return path


def _probe(d: Any, i: int) -> Probe:
    where = f"probes[{i}]"
    if not isinstance(d, dict):
        _fail(f"{where}: must be a mapping")
    pid = d.get("id")
    if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
        _fail(f"{where}: bad id {pid!r}")
    where = f"probe {pid}"
    rarity = d.get("rarity")
    if type(rarity) is not int or not 0 <= rarity <= 9:
        _fail(f"{where}: rarity must be an integer 0-9")
    if "reuse" in d:
        if set(d) - REUSE_KEYS:
            _fail(f"{where}: unknown key(s) {sorted(set(d) - REUSE_KEYS)}")
        if d["reuse"] not in REUSE or rarity != 0:
            _fail(f"{where}: reuse must be one of {REUSE}, with rarity 0")
        return Probe(id=pid, rarity=0, reuse=d["reuse"])
    if set(d) - PROBE_KEYS:
        _fail(f"{where}: unknown key(s) {sorted(set(d) - PROBE_KEYS)}")
    if rarity < 1:
        _fail(f"{where}: a probe that sends a request needs rarity 1-9")
    method = d.get("method")
    if method not in ("GET", "POST"):
        _fail(f"{where}: method must be GET or POST")
    path = _check_path(d.get("path"), where)
    body = d.get("body")
    cost = d.get("cost")
    if cost not in ("free", "tokens"):
        _fail(f"{where}: cost must be free or tokens")
    if method == "GET" and body is not None:
        _fail(f"{where}: a GET probe has no body")
    auth = d.get("auth")
    if auth is not None and auth != "none":
        _fail(f"{where}: auth may only be none")
    if auth == "none" and (method != "GET" or cost != "free" or body is not None):
        _fail(f"{where}: auth: none only on a GET probe with cost free and no body (nothing is ever POSTed keyless)")
    if method == "POST":
        if path not in POST_PATHS:
            _fail(f"{where}: POST only to {', '.join(POST_PATHS)}")
        if not isinstance(body, dict):
            _fail(f"{where}: a POST probe needs a body mapping")
        if len(json.dumps(body)) > MAX_BODY:
            _fail(f"{where}: body over {MAX_BODY} bytes")
        mt = body.get("max_tokens")
        if mt is not None and (type(mt) is not int or not 0 <= mt <= 1):
            _fail(f"{where}: max_tokens may be at most 1")
        if cost == "free" and "messages" in body:
            _fail(f"{where}: a body with messages may generate tokens: cost must be tokens")   # review m8
        if cost == "free":              # v0.26.0 (m3): an allow-list, so no prompt carrier slips through
            extra = sorted(k for k in body if k not in FREE_BODY_KEYS and not str(k).startswith("mll_"))
            if extra:
                _fail(f"{where}: a cost: free body may hold only {', '.join(sorted(FREE_BODY_KEYS))} and mll_* keys "
                      f"(got {extra})")
            if "model" in body and mt != 1:     # 0 may mean "the server's default" somewhere
                _fail(f"{where}: a cost: free body that names a model needs max_tokens exactly 1")
        if cost == "tokens" and "messages" in body and mt is None:
            _fail(f"{where}: a body with messages needs max_tokens <= 1")
    when = d.get("when") or {}
    if not isinstance(when, dict) or set(when) - {"api_style", "listing_shape"} or when.get(
            "api_style", "openai") not in ("openai", "anthropic"):
        _fail(f"{where}: when may only hold api_style: openai|anthropic and listing_shape: openrouter")
    if "listing_shape" in when and (when["listing_shape"] not in LISTING_SHAPES or method != "GET" or cost != "free"
                                    or auth is not None):
        _fail(f"{where}: listing_shape: openrouter only on a keyed GET probe with cost free (v0.27.0)")
    hints = d.get("hint_headers") or []
    if not isinstance(hints, list):
        _fail(f"{where}: hint_headers must be a list of regexes")
    for h in hints:
        _rx(h, where)
    return Probe(id=pid, rarity=rarity, method=method, path=path, body=body, cost=cost, when=when, hint_headers=hints,
                 auth=auth)


def _groups(rx: re.Pattern | None) -> tuple[int, set[str]]:
    return (rx.groups, set(rx.groupindex)) if rx is not None else (0, set())


def _match(d: Any, i: int, probe_ids: set[str]) -> Match:
    where = f"matches[{i}]"
    if not isinstance(d, dict):
        _fail(f"{where}: must be a mapping")
    mid = d.get("id")
    if not isinstance(mid, str) or not ID_RE.fullmatch(mid):
        _fail(f"{where}: bad id {mid!r}")
    where = f"match {mid}"
    if set(d) - MATCH_KEYS:
        _fail(f"{where}: unknown key(s) {sorted(set(d) - MATCH_KEYS)}")
    kind = d.get("kind")
    if kind not in ("match", "softmatch"):
        _fail(f"{where}: kind must be match or softmatch")
    probes = d.get("probes")
    if not isinstance(probes, list) or not probes or any(p not in probe_ids for p in probes):
        _fail(f"{where}: probes must list known probe ids")
    status = _rx(d["status"], where) if "status" in d else None
    body = _rx(d["body"], where, body=True) if "body" in d else None
    body_all = []
    if "body_all" in d:
        raw = d["body_all"]
        if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_BODY_ALL:
            _fail(f"{where}: body_all must be a list of 1-{MAX_BODY_ALL} regexes")
        body_all = [_rx(x, where, body=True) for x in raw]
    hd = d.get("headers") or {}
    if not isinstance(hd, dict):
        _fail(f"{where}: headers must map name regex -> value regex")
    headers = [(_rx(k, where), _rx(v, where)) for k, v in hd.items()]
    if status is None and body is None and not body_all and not headers:
        _fail(f"{where}: needs at least one of status, headers, body")
    trait = d.get("trait_of")
    if ("fields" in d) == ("trait_of" in d):
        _fail(f"{where}: exactly one of fields or trait_of")
    if trait is not None:
        from .refine import FRONTIER_VENDORS
        if trait not in FRONTIER_VENDORS:
            _fail(f"{where}: trait_of must be one of {', '.join(FRONTIER_VENDORS)}")
        if not headers or status is not None or body is not None or body_all:
            _fail(f"{where}: a trait rule reads response headers only (headers; no status, body, body_all)")
    flds = d.get("fields") if trait is None else {}
    if trait is None and (not isinstance(flds, dict) or not flds or set(flds) - set(FIELDS)):
        _fail(f"{where}: fields must be a non-empty mapping of {', '.join(FIELDS)}")
    n, names = _groups(body)
    used: set[int] = set()
    for v in flds.values():
        if isinstance(v, str):
            used |= {int(r) for r in re.findall(r"\$(\d+)", v)}
            used |= {body.groupindex[r] for r in re.findall(r"\$<(\w+)>", v) if body is not None and r in body.groupindex}
    if any(rx.groups for rx in body_all):
        _fail(f"{where}: body_all regexes may not capture (no field can use them; write (?:...))")
    if n and set(range(1, n + 1)) - used:
        _fail(f"{where}: every capture group of body must be used by a field ($N or $<name>); write (?:...) otherwise")
    for k, v in flds.items():
        if not isinstance(v, str) or not v or len(v) > VALUE_CHARS:
            _fail(f"{where}: field {k} must be a string of 1-{VALUE_CHARS} characters")
        for ref in re.findall(r"\$(\d+)", v):
            if int(ref) < 1 or int(ref) > n:
                _fail(f"{where}: field {k} uses ${ref}, the body regex has {n} group(s)")
        for ref in re.findall(r"\$<(\w+)>", v):
            if ref not in names:
                _fail(f"{where}: field {k} uses $<{ref}>, not a named group of the body regex")
    conf = d.get("confidence")
    if type(conf) not in (int, float) or not 0 <= conf <= 1:
        _fail(f"{where}: confidence must be a number 0-1")
    verified, unverified = d.get("verified"), d.get("unverified")
    if (verified is None) == (unverified is None) or (unverified is not None and unverified is not True):
        _fail(f"{where}: exactly one of `verified: \"<record>\"` or `unverified: true`")
    if verified is not None and (not isinstance(verified, str) or not VERIFIED_RE.fullmatch(verified)
                                 or ".." in verified.split("/")):
        _fail(f"{where}: verified must be the relative path of the tests/fixtures/fld/ .json record it rests on (no .., not "
              "absolute)")
    src = d.get("source")
    if src is not None and not isinstance(src, str):
        _fail(f"{where}: source must be a string")
    return Match(id=mid, kind=kind, probes=probes, fields=dict(flds), confidence=float(conf), status=status,
                 headers=headers, body=body, body_all=body_all, verified=verified, unverified=unverified is True,
                 source=src, trait_of=trait)


def validate(doc: Any) -> Spec:
    if not isinstance(doc, dict) or set(doc) - {"version", "probes", "matches", "listing_paths", "api_routes"}:
        _fail("top level must hold version, probes, matches (and listing_paths, api_routes) only")
    if type(doc.get("version")) is not int or doc.get("version") != 1:      # v0.43.4 (B4): not `true`
        _fail("version must be 1")
    raw_p, raw_m = doc.get("probes"), doc.get("matches")
    if not isinstance(raw_p, list) or not isinstance(raw_m, list):
        _fail("probes and matches must be lists")
    probes = [_probe(d, i) for i, d in enumerate(raw_p)]
    ids = [p.id for p in probes]
    if len(ids) != len(set(ids)):
        _fail("duplicate probe ids")
    matches = [_match(d, i, set(ids)) for i, d in enumerate(raw_m)]
    mids = [m.id for m in matches]
    if len(mids) != len(set(mids)):
        _fail("duplicate match ids")
    from . import listing_paths as lp          # v0.41.0: validated with the file, before any request
    try:
        paths = lp.validate(doc.get("listing_paths"))
    except lp.ListingPathError as exc:
        _fail(str(exc))
    from . import api_routes as ar             # v0.59.0: validated with the file, before any request
    try:
        routes = ar.validate(doc.get("api_routes"))
    except ar.ApiRouteError as exc:
        _fail(str(exc))
    return Spec(probes=probes, matches=matches, listing_paths=paths, api_routes=routes)


def load(path: str | Path | None = None) -> Spec:
    p = Path(path) if path is not None else FILE
    try:
        raw = p.read_bytes()
    except OSError as exc:
        _fail(f"cannot read {p}: {exc}")
    if len(raw) > MAX_FILE:
        _fail(f"{p} is over {MAX_FILE // 1024} KB")
    try:
        doc = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError) as exc:
        _fail(f"{p} is not valid YAML: {exc}")
    return validate(doc)


# ---------------------------------------------------------------- running

def select(spec: Spec, intensity: int, api_style: str, replies: list[dict], keyless: bool = False) -> list[Probe]:
    """Probes to send at this intensity: rarity <= intensity, `when` met; by rarity, a probe whose hint header is in an
    earlier reply first. v0.21.0: `auth: none` probes only when the caller asks for the keyless stage
    (`keyless=True`), and then first; `drift` never asks."""
    if intensity <= 0 or _family(api_style):      # v0.48.0 (D8): no service or route probe on a new API family
        return []
    seen = {k for r in replies for k in r.get("headers", {})}
    out = [p for p in spec.probes if not p.reuse and p.rarity <= intensity and "listing_shape" not in p.when
           and p.when.get("api_style", api_style) == api_style and (keyless or p.auth != "none")]
    hinted = lambda p: any(re.search(h, k) for h in p.hint_headers for k in seen)  # noqa: E731
    return sorted(out, key=lambda p: (p.auth != "none", not hinted(p), p.rarity))


def _family(api_style: str) -> bool:
    from . import families
    return families.is_family(api_style)


def keyless_probes(spec: Spec, intensity: int, api_style: str, model: str | None = None,
                   no_key: bool = False) -> list[Probe]:
    """v0.21.0: what the keyless stage sends. A keyed probe: the `auth: none` probes with rarity <=
    intensity (none at 0). `--no-key`: the `auth: none` probes always, plus the free GET probes selected at this
    intensity (a `{model}` path only with a model); never a POST."""
    if _family(api_style):                         # v0.48.0 (D8): no keyless signature stage either
        return []
    nokey = [p for p in spec.probes if p.auth == "none" and p.when.get("api_style", api_style) == api_style]
    if not no_key:
        return [p for p in nokey if 0 < p.rarity <= intensity]
    return nokey + [p for p in select(spec, intensity, api_style, []) if p.method == "GET" and p.cost == "free"
                    and p.body is None and ("{model}" not in p.path or model)]


def data_policy_probes(spec: Spec, intensity: int, api_style: str) -> list[Probe]:
    """v0.27.0: the `data policy` stage's probes at this intensity (sent only when the run's listing
    is OpenRouter-shaped; OpenAI style only)."""
    if api_style != "openai":
        return []
    return [p for p in spec.probes if "listing_shape" in p.when and p.rarity <= intensity
            and p.when.get("api_style", "openai") == api_style]


def model_path(model: str | None) -> tuple[str, str]:
    """(author, slug) of a model id usable in `/models/{author}/{slug}/...`, each percent-encoded on its own; raises
    ValueError for anything else (an extra `/`, a `.`/`..` segment, `%`, spaces, over-long parts)."""
    if not isinstance(model, str) or not MODEL_PATH_RE.fullmatch(model):
        raise ValueError("model id not usable in a path (author/slug of letters, digits, . _ - and : only)")
    a, s = model.split("/")
    if a in (".", "..") or s in (".", ".."):
        raise ValueError("model id not usable in a path (a . or .. segment)")
    return quote(a, safe=""), quote(s, safe="")


def count(intensity: int, api_style: str) -> int:
    return len(select(load(), intensity, api_style, []))


def build_url(base_url: str, api_style: str, path: str, model: str | None) -> str:
    """The probe's URL: the base's scheme, host and path (Anthropic style adds /v1 as the client does), the probe path
    with {chat} and {model} (percent-encoded, no `/`), and no base query. Refused unless it stays under the base."""
    chat = "/messages" if api_style == "anthropic" else "/chat/completions"
    if "{model}" in path and (not model or set(model) == {"."}):
        raise ValueError("service probe needs a model id that is not empty or only dots")   # `..` survives quote()
    if "{author}" in path:                        # v0.27.0: checked and encoded per segment (O3)
        a, s_ = model_path(model)
        path = path.replace("{author}", a).replace("{slug}", s_)
    filled = path.replace("{chat}", chat).replace("{model}", quote(model or "", safe=""))
    b = urlsplit(base_url)
    base_path = b.path.rstrip("/")
    if api_style == "anthropic" and not base_path.endswith("/v1"):
        base_path += "/v1"
    p, _, q = filled.partition("?")
    url = urlunsplit((b.scheme, b.netloc.rpartition("@")[2], base_path + p, q, ""))
    base = urlunsplit((b.scheme, b.netloc.rpartition("@")[2], base_path, "", ""))
    if not ep.prepared_under_base(base, url):
        raise ValueError("service probe URL leaves the base URL")
    return url


def send_keyless(client: ep.ChatClient, probe: Probe) -> dict:
    """v0.21.0: a GET probe through `ChatClient.http_nokey` (no credential, no redirect)."""
    url = build_url(client.base_url, client.api_style, probe.path, client.model)
    status, headers, data = client.http_nokey("GET", probe.path, note=f"keyless {probe.id}", url=url)
    return {"probe": probe.id, "method": "GET", "path": probe.path, "status": status, "auth": False,
            "headers": {str(k).lower(): str(v) for k, v in (headers or {}).items()}, "text": ep.canonical_text(data),
            "_data": data}


def _send(client: ep.ChatClient, probe: Probe) -> dict:
    url = build_url(client.base_url, client.api_style, probe.path, client.model)
    body = None
    if probe.body is not None:
        body = json.loads(json.dumps(probe.body).replace('"{model}"', json.dumps(client.model or "")))
    shown = probe.path.replace("{chat}", "/messages" if client.api_style == "anthropic" else "/chat/completions")
    status, headers, data = client._http(probe.method, shown, body, note=f"service probe {probe.id}", follow=False,
                                         url=url)
    return {"probe": probe.id, "method": probe.method, "path": probe.path, "status": status,
            "headers": {str(k).lower(): str(v) for k, v in (headers or {}).items()}, "text": ep.canonical_text(data),
            "_data": data}


def run_data_policy(client: ep.ChatClient, probes: list[Probe]) -> tuple[dict[str, tuple[int | None, Any]], dict]:
    """v0.27.0: send the data-policy GETs (keyed, free, never following a redirect; a URL that would leave the base or a
    model id not usable in a path is not sent). Returns probe id -> (status, parsed body) and the stage details."""
    out: dict[str, tuple[int | None, Any]] = {}
    sent, errors, skipped = 0, 0, []
    for p in probes:
        try:
            build_url(client.base_url, client.api_style, p.path, client.model)
        except ValueError:
            skipped.append(p.id)
            continue
        try:
            r = _send(client, p)
        except Exception:  # noqa: BLE001 — one failed GET never ends the stage
            sent += 1
            errors += 1
            continue
        sent += 1
        out[p.id] = (r["status"], r["_data"])
    return out, {"sent": sent, "errors": errors, "skipped": skipped}


def reused(client: ep.ChatClient) -> dict[str, list[dict]]:
    """The replies `probe` already received (review B1): the first GET /models page and the first chat request,
    including a rejected attempt before a retry."""
    out: dict[str, list[dict]] = {}
    m = next((r for r in client.replies if r["method"] == "GET" and r["path"].startswith("/models")), None)
    c = next((r for r in client.replies if r["method"] == "POST"), None)
    if m is not None:
        out["models"] = [{**m, "probe": "models"}]
    if c is not None:
        out["first_chat"] = [{**c, "probe": "first_chat"}]
    return out


def _value(template: str, m: re.Match | None, key: str | None) -> str:
    def sub(x: re.Match) -> str:
        if m is None:
            return ""
        g = m.group(int(x[1])) if x[1] else m.group(x[2])
        return g or ""
    v = re.sub(r"\$(?:(\d+)|<(\w+)>)", sub, template)
    return ep.escape_control(scrub(v, [key]))[:VALUE_CHARS]


def _hit(rule: Match, r: dict) -> re.Match | None | bool:
    if rule.status is not None and not rule.status.search(
            str(r.get("status"))):
        return False
    hs = r.get("headers") or {}
    for kx, vx in rule.headers:
        if not any(kx.search(k.lower()) and vx.search(str(v)) for k, v in hs.items()):
            return False
    text = (r.get("text") or "")[:ep.TEXT_CAP]
    if any(rx.search(text) is None for rx in rule.body_all):
        return False
    if rule.body is not None:
        m = rule.body.search(text)
        return m if m is not None else False
    return True


def match_all(spec: Spec, replies: dict[str, list[dict]], key: str | None = None, intensity: int = 0,
              source: str = SOURCE, summary_field: str | None = SUMMARY_FIELD) -> Result:
    """`source` (v0.21.0): the evidence prefix (`keyless` for the keyless stage); `summary_field` None stores no
    summary item."""
    ev: list[Evidence] = []
    matched, soft = [], []
    for rule in spec.matches:
        for pid in rule.probes:
            hit = next((h for r in replies.get(pid, []) if (h := _hit(rule, r)) is not False), False)
            if hit is False:
                continue
            if rule.trait_of is not None:          # v0.29.0: keyed replies only; never a field, summary or match
                if source == SOURCE:
                    ev.append(Evidence(field=TRAIT_FIELD, value=[{"vendor": rule.trait_of, "rule": rule.id}],
                                       confidence=_capped(rule), source=f"{TRAIT_SOURCE}:{rule.id}",
                                       note="first-party response headers; unverified signature" if rule.unverified
                                       else "first-party response headers"))
                break
            m = hit if isinstance(hit, re.Match) else None
            conf = rule.confidence
            notes = []
            if rule.kind == "softmatch":
                conf, _ = min(conf, SOFT_CAP), notes.append("softmatch: narrows, does not identify")
            if rule.unverified:
                conf, _ = min(conf, UNVERIFIED_CAP), notes.append("unverified signature")
            for k, tmpl in rule.fields.items():
                v = _value(tmpl, m, key)
                if v:
                    ev.append(Evidence(field=FIELDS[k], value=v, confidence=round(conf, 3), source=f"{source}:{rule.id}",
                                       note="; ".join(notes) or None))
            (matched if rule.kind == "match" else soft).append(rule.id)
            break
    kinds = {f"{source}:{r.id}": r.kind for r in spec.matches}
    # latest-wins fields: the strongest rule last; on a tie a match beats a softmatch
    ev.sort(key=lambda e: (e.confidence, kinds.get(e.source) == "match"))
    n = sum(len(v) for v in replies.values())
    if matched:
        summary = f"matched {', '.join(matched)}" + (f"; softmatch {', '.join(soft)}" if soft else "")
    elif soft:
        hint = f"; try --intensity {max(intensity + 1, 3)}" if intensity < 9 else ""
        summary = f"softmatch {', '.join(soft)} (narrows only{hint})"
    elif intensity > 0:
        summary = f"no signature matched ({n} replies)"
    else:
        summary = None                               # intensity 0 and nothing matched: nothing stored (review B1)
    if summary and summary_field:
        ev.append(Evidence(field=summary_field, value=summary, confidence=0.9, source=f"{source}:summary"))
    return Result(evidence=ev, summary=summary, matched=matched, softmatched=soft)


def _capped(rule: Match) -> float:
    conf = rule.confidence
    if rule.kind == "softmatch":
        conf = min(conf, SOFT_CAP)
    if rule.unverified:
        conf = min(conf, UNVERIFIED_CAP)
    return round(conf, 3)


def best_rule(spec: Spec, ids: list[str]) -> Match | None:
    """The chosen rule among evidence ids: a match before a softmatch, then the higher capped confidence, then the
    later rule."""
    hits = [(m.kind == "match", _capped(m), i, m) for i, m in enumerate(spec.matches) if m.id in ids]
    return max(hits, key=lambda h: h[:3])[3] if hits else None


def run(client: ep.ChatClient, intensity: int, spec: Spec | None = None) -> tuple[list[Evidence], dict]:
    spec = spec or load()
    replies = reused(client)
    sent: list[dict] = []
    errors = 0
    probes = select(spec, intensity, client.api_style, [r for v in replies.values() for r in v])
    for p in probes:
        try:
            r = _send(client, p)
        except ValueError:
            continue                                 # a URL that would leave the base is never sent
        except Exception:  # noqa: BLE001 — review F3: one failed probe (reset, timeout) never ends the run
            errors += 1
            continue
        sent.append(r)
    for r in sent:
        replies.setdefault(r["probe"], []).append(r)
    res = match_all(spec, replies, client.api_key, intensity)
    if probes:                       # R12: which sent probes answered, for drift (never at intensity 0)
        note = answered_note([r["probe"] for r in sent if answered(r["status"])])
        res.evidence = [e.model_copy(update={"note": note}) if e.source == f"{SOURCE}:summary" else e
                        for e in res.evidence]
    details = {"intensity": intensity, "sent": len(sent), "errors": errors, "matched": res.matched,
               "softmatched": res.softmatched, "summary": res.summary, "_replies": replies}
    return res.evidence, details


# R12: which service probes got an answer, in the order sent; kept in the service-probe summary's note (drift reads it)
ANSWERED_PREFIX = "answered: "


def answered(status: Any) -> bool:
    """An HTTP reply that is not a transport error, an unfollowed 3xx, a 429 or a 5xx."""
    return (isinstance(status, int) and not isinstance(status, bool) and not 300 <= status < 400 and status != 429
            and status < 500)


def answered_note(ids: list[str]) -> str:
    return ANSWERED_PREFIX + ", ".join(ids)


def answered_of(note: Any) -> tuple[str, ...] | None:
    if not isinstance(note, str) or not note.startswith(ANSWERED_PREFIX):
        return None
    return tuple(x for x in note[len(ANSWERED_PREFIX):].split(", ") if x)


# ---------------------------------------------------------------- contribution bundles (review M9)

ALLOWED_HEADERS = re.compile(r"^(server|content-type|via|x-powered-by|request-id|x-request-id|retry-after|location"
                             r"|x-ratelimit-[a-z-]+|anthropic-ratelimit-[a-z-]+|openai-processing-ms|openai-version"
                             r"|x-litellm-[a-z-]+|cf-ray|x-envoy-[a-z-]+)$")
SHAPE_HEADERS = ("request-id", "x-request-id", "cf-ray")
PRIVATE = {
    # bounded and anchored at a boundary: the unbounded form took 2.6 s on 64 KB without an @ (review-fix timing)
    "email": re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63})*"
                        r"\.[A-Za-z]{2,24}"),
    "ipv4": re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"),
    # two or more colons among hex digits (also masks clock times: over-scrubbing is the safe side)
    "ipv6": re.compile(r"(?<![\w:])(?=[0-9a-fA-F]{0,4}:[0-9a-fA-F]{0,4}:)[0-9a-fA-F:]{3,39}(?![\w:])"),
    "aws": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "google": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.eyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{10,}"),
    "hex32": re.compile(r"\b[0-9a-fA-F]{32,}\b"),
    "account": re.compile(r"\b(?:org|proj|user|acct|account|ws|team)[-_][A-Za-z0-9]{6,}\b"),
    "home": re.compile(r"(?:/Users|/home|[A-Za-z]:\\\\Users)/[^/\s\"']+"),
    "fine_tune": re.compile(r"\bft:[^\s\"']+"),
}


def _shape(v: str) -> str:
    """Letters -> x, digits -> N: neither is a hex digit, so a shape never looks like an IPv6 address (review F8)."""
    return re.sub(r"[0-9]", "N", re.sub(r"[A-Za-z]", "x", v))


def _scrub_text(text: str, ctx: dict) -> str:
    text = scrub(text, ctx["keys"])
    for host in ctx["hosts"]:
        text = re.sub(re.escape(host), "<host>", text, flags=re.I)
    for name, rx in PRIVATE.items():
        text = rx.sub(f"<{name}>", text)
    return text


def _leftover(text: str, ctx: dict) -> str | None:
    if scrub(text, ctx["keys"]) != text:
        return "key"
    for k in ctx["keys"]:                              # review F1: a cut key leaves a prefix behind
        if k and len(k) >= MIN_KEY and k[:MIN_KEY] in text:
            return "key prefix"
    for host in ctx["hosts"]:
        if host.lower() in text.lower():
            return "host"
    for name, rx in PRIVATE.items():
        if rx.search(text):
            return name
    return None


def _bundle_name() -> str:
    return f"mll-contribution-{_dt.date.today().isoformat()}-{_secrets.token_hex(4)}.json"


def bundle(replies: dict[str, list[dict]], *, base_url: str, api_style: str, model: str | None, key: str | None,
           matched: list[str], softmatched: list[str], contributor: str | None, mll_version: str) -> dict:
    if contributor and PRIVATE["email"].search(contributor):
        raise ValueError("--contributor: give a name, not an e-mail address (bundles never hold e-mail addresses)")
    split = urlsplit(base_url)
    hosts = [h for h in {split.hostname or ""} if h]
    keys = [key, *[v for _, v in _query_pairs(split.query)], split.password, split.username]
    ctx = {"keys": [k for k in keys if k], "hosts": hosts}
    out = []
    for pid, rs in replies.items():
        for r in rs:
            item: dict[str, Any] = {"probe": pid, "method": r["method"], "path": r.get("path", ""), "status": r["status"]}
            hs = {}
            for k, v in sorted((r.get("headers") or {}).items()):
                k = k.lower()
                if not ALLOWED_HEADERS.fullmatch(k):
                    continue
                if k in SHAPE_HEADERS:
                    v = _shape(v)
                elif k == "location":                  # review F7: no host, query or fragment
                    loc = urlsplit(v)
                    v = urlunsplit((loc.scheme, "<host>" if loc.netloc else "", loc.path, "", ""))
                elif k == "via":
                    v = re.sub(r"(\d(?:\.\d)?\s+)\S+", r"\1<host>", v)
                elif k.startswith("x-litellm-"):        # review F7: values may be aliases or ids: shapes only
                    v = _shape(v)
                hs[k] = _scrub_text(v, ctx)
            item["headers"] = hs
            if pid == "models":
                try:
                    data = json.loads(r.get("text") or "")
                    ids = [m.get("id") for m in data.get("data", []) if isinstance(m, dict)]
                except (ValueError, AttributeError):
                    ids = []
                item["models"] = {"count": len(ids), "id_shapes": sorted({_shape(str(i))[:40] for i in ids})[:50]}
            else:
                raw = r.get("text") or ""
                if len(raw) >= ep.TEXT_CAP:               # the transport's cut may have split a key (review F1)
                    raw = mask_cut_tail(raw, ctx["keys"])
                item["text"] = mask_cut_tail(_scrub_text(raw, ctx)[:16384], ctx["keys"])
            out.append(item)
    from .hooks import host_class
    doc = {"schema": "mll-contribution/1", "licence": "Apache-2.0",
           "contributor": (contributor or "anonymous")[:80], "date": _dt.date.today().isoformat(),
           "statement": "Contributed under Apache-2.0; the contributor confirms the right to submit it "
                        "(CONTRIBUTING-DATA.md).",
           "collected": {"protocol": "service-probes/1", "api_style": api_style,
                         "model_reported": _scrub_text(str(model or ""), ctx)[:120],
                         "host_class": host_class(base_url)},
           "matches": {"match": matched, "softmatch": softmatched}, "mll_version": mll_version,
           "id": str(uuid.uuid4()), "replies": out}
    text = json.dumps(doc, ensure_ascii=False)
    why = _leftover(text, ctx)
    if why:
        raise BundleRefused(f"contribution bundle not written: something that looks private ({why}) survived scrubbing")
    return doc


def _query_pairs(q: str) -> list[tuple[str, str]]:
    from urllib.parse import parse_qsl
    return parse_qsl(q, keep_blank_values=True)


def check_bundle_args(directory: str | Path, contributor: str | None) -> None:
    """Before any request: the folder exists and the contributor is a name, not an e-mail address."""
    if contributor and PRIVATE["email"].search(contributor):
        raise ValueError("--contributor: give a name, not an e-mail address (bundles never hold e-mail addresses)")
    if not Path(directory).expanduser().is_dir():
        raise FileNotFoundError(f"--contribute: no such folder {directory}")


def write_bundle(directory: str | Path, doc: dict) -> Path:
    d = Path(directory).expanduser()
    if not d.is_dir():
        raise FileNotFoundError(f"--contribute: no such folder {d}")
    p = d / _bundle_name()
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    return p
