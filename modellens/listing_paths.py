# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Generic listing paths (v0.41.0, M1-M5, m1-m5, n1).

`mll probe` asks a host what it lists besides `/models`: one GET per path of `service_probes.yaml`'s `listing_paths:`
section (plus the user's additive overlay `$MODELLENS_HOME/listing_paths.yaml`, never created), keyless at
`--intensity >= 1` (always under `--no-key`) and keyed at `--intensity >= 2`. Every path is relative to the request base
(`endpoint.request_base`) and checked under it; `base: root` entries are sent only when the request base has no path.
Each reply is classified by its shape (`classify`, pure, never raises), never by vendor. Rows are stored per auth part
(`catalogue:paths:none`, `catalogue:paths:key`); when this run stored no `/models` ids, the first listing gives
`deployment.available_models` (`catalogue:<path>`, 0.6, below a `/models` listing).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .refine import LISTING_PATHS, LISTING_PATHS_KEY, LISTING_PATHS_NONE
from .schemas import Evidence
from .secrets import scrub

ID_RE = re.compile(r"^[a-z0-9_]{1,40}$")
PATH_RE = re.compile(r"^/[A-Za-z0-9/_.-]{1,79}$")
BASES = ("root", "any")
ENTRY_KEYS = {"id", "path", "base"}
MAX_PATHS = 24                    # shipped + overlay (v0.46.0: 16 -> 24; v0.56.0: 16 shipped)
OVERLAY_FILE = "listing_paths.yaml"
OVERLAY_MAX_BYTES = 64 * 1024
ID_KEYS = ("id", "modelId", "model_id", "model", "name", "inferenceProfileId", "slug", "model_name")   # v0.46.0: model_name
NOT_LIST_KEYS = ("error", "errors", "messages", "detail")         # never a listing
NEXT_KEYS = ("nextToken", "next", "next_page", "nextPageToken")   # a paged reply (page 1 only is read)
INFO_KEYS = ("model_id", "model_alias")                           # v0.46.0 (L5): one served model, not a listing
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,63}$")    # v0.56.0 (V2): a server's own version string
LOADED_IDS = ("api_ps",)          # v0.56.0 (review M3): the models loaded now, never the catalogue
# v0.56.0 ("Yes, keyless only", 2026-12-08): the one recorded exception to the 0.41.0 rule "every path is
# relative to the request base, never above it". For a base with a path (e.g. host/v1) these three shipped entries are
# also sent at the origin root, in the keyless part only: never with the key, never from the overlay (id and path must
# both match), never in the keyed part.
ROOT_KEYLESS = {"api_version": "/api/version", "api_ps": "/api/ps", "version": "/version"}
UNIFORM_MIN = 3                                                   # v0.46.0 (L3)
UNIFORM_EXEMPT = (404, 410)                                       # an identical "not found" is the honest answer
AUTH_WORDS = ("unauthori", "forbidden", "credential", "signature", "api key", "api-key", "missing authentication")
ID_SHARE = 0.9
ID_MAX = 200
MAX_MODELS = 1000                 # endpoint.MAX_MODELS
TEXT_SCAN = 65536
CONFIDENCE = 0.9
MODELS_CONFIDENCE = 0.6
STAGE_NOKEY = "listing paths (no key)"
STAGE_KEY = "listing paths"
CLASSES = ("listing", "listing (first page)", "listing (empty)", "server info", "auth required", "not found",
           "method not allowed", "redirect", "rate limited", "error", "other")
LISTING_CLASSES = ("listing", "listing (first page)")
MODELS_SOURCES = {"endpoint:GET /models", "keyless:GET /models"}
SOURCE_PREFIX = "catalogue:"
NO_CHAT_NOTE = "no chat API answered at this base"
UNIFORM_AUTH_NOTE = ("every path answered alike (HTTP {st}): the host asks for a key before it routes any path, so "
                     "these rows say nothing about the paths; a keyed probe (--intensity 2) can tell more")
UNIFORM_NOTE = ("every path answered alike{st}: this host answers unknown paths the same way, so these rows say "
                "nothing about the paths")


class ListingPathError(ValueError):
    """A `listing_paths` entry (shipped file or overlay) does not validate; the message names it."""


@dataclass(frozen=True)
class ListingPath:
    id: str
    path: str
    base: str = "any"


@dataclass(frozen=True)
class Planned:
    """One listing path that applies to this base: the URL sent and its path as sent."""
    id: str
    path: str
    url: str
    sent: str


@dataclass
class Result:
    cls: str
    status: int | None
    count: int | None = None
    list_key: str | None = None
    id_key: str | None = None
    ids: list[str] = field(default_factory=list)
    model: str | None = None                    # v0.46.0 (L5): `server info` only
    version: str | None = None                  # v0.56.0 (V2): `server info` only


# ---------------------------------------------------------------- validation (G1, M1, m3, m4)

def check_entry(d: Any, where: str) -> ListingPath:
    if not isinstance(d, dict) or set(d) - ENTRY_KEYS or not {"id", "path"} <= set(d):
        raise ListingPathError(f"{where}: an entry holds id, path and optionally base")
    lid, path, base = d.get("id"), d.get("path"), d.get("base", "any")
    if not isinstance(lid, str) or not ID_RE.fullmatch(lid):
        raise ListingPathError(f"{where}: id must be 1-40 of a-z, 0-9, _")
    if not isinstance(path, str) or not PATH_RE.fullmatch(path):
        raise ListingPathError(f"{where} ({lid}): path must start with /, be at most 80 characters of A-Z a-z 0-9 / _ . -")
    segs = path.split("/")[1:]
    if "//" in path or any(s in (".", "..") for s in segs) or not any(segs):
        raise ListingPathError(f"{where} ({lid}): path has an empty, . or .. segment")
    if segs[0] == "models":
        raise ListingPathError(f"{where} ({lid}): paths under /models are the models probe's")
    if base not in BASES:
        raise ListingPathError(f"{where} ({lid}): base must be root or any")
    return ListingPath(lid, path, base)


def _is_one(v: Any) -> bool:
    """v0.43.4 (B4): exactly the integer 1 (YAML `true` and `1.0` compare equal to 1 in Python)."""
    return type(v) is int and v == 1


def validate(raw: Any, where: str = "listing_paths") -> list[ListingPath]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ListingPathError(f"{where}: must be a list")
    out = [check_entry(d, f"{where}[{i}]") for i, d in enumerate(raw)]
    if len({p.id for p in out}) != len(out):
        raise ListingPathError(f"{where}: duplicate ids")
    if len({p.path for p in out}) != len(out):
        raise ListingPathError(f"{where}: duplicate paths")
    if len(out) > MAX_PATHS:
        raise ListingPathError(f"{where}: at most {MAX_PATHS} paths")
    return out


def overlay_path() -> Path:
    """`$MODELLENS_HOME/listing_paths.yaml` (default ~/.modellens); never created."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / OVERLAY_FILE


def _secret_shaped(path: str) -> bool:
    return scrub(path) != path or any(scrub(s) != s for s in path.split("/") if s)


def _read_overlay(p: Path) -> list[ListingPath]:
    import yaml
    try:                                      # the size is checked before anything is read
        with p.open("rb") as fh:
            if os.fstat(fh.fileno()).st_size > OVERLAY_MAX_BYTES:
                raise ListingPathError(f"larger than {OVERLAY_MAX_BYTES} bytes")
            raw = fh.read(OVERLAY_MAX_BYTES + 1)
    except OSError as exc:
        raise ListingPathError(f"cannot read: {type(exc).__name__}") from None
    if len(raw) > OVERLAY_MAX_BYTES:
        raise ListingPathError(f"larger than {OVERLAY_MAX_BYTES} bytes")
    try:
        doc = yaml.safe_load(raw.decode("utf-8"))
    except (UnicodeDecodeError, yaml.YAMLError):
        raise ListingPathError("not valid UTF-8 YAML") from None
    if not isinstance(doc, dict) or set(doc) - {"version", "listing_paths"} \
            or not _is_one(doc.get("version", 1)):         # v0.43.4 (B4): `version: true` is not 1
        raise ListingPathError("top level must hold listing_paths (and version 1) only")
    entries = [check_entry(d, f"listing_paths[{i}]") for i, d in enumerate(doc.get("listing_paths") or [])]
    if (bad := next((e.id for e in entries if _secret_shaped(e.path)), None)) is not None:
        raise ListingPathError(f"listing_paths ({bad}): the path looks like it holds a secret")
    return entries


def load(spec: Any = None) -> tuple[tuple[ListingPath, ...], list[str]]:
    """(paths, warnings): the shipped list (a bad file raises before any request) plus the overlay's additions (an id
    or path already present is skipped; at most MAX_PATHS in all; a bad overlay is one warning and ignored whole).
    Read once per command: the same list feeds the plan, the counts and the send."""
    if spec is None:
        from . import service_probes as sp
        spec = sp.load()
    paths = list(spec.listing_paths)
    up = overlay_path()
    if not up.is_file():
        return tuple(paths), []
    try:
        extra = _read_overlay(up)
    except ListingPathError as exc:
        return tuple(paths), [f"{up}: overlay ignored ({exc}); the shipped listing paths still apply"]
    warnings: list[str] = []
    dropped = 0
    for e in extra:
        if any(e.id == p.id or e.path == p.path for p in paths):
            continue
        if len(paths) >= MAX_PATHS:
            dropped += 1
            continue
        paths.append(e)
    if dropped:
        warnings.append(f"{up}: {dropped} listing path(s) past the limit of {MAX_PATHS} dropped")
    return tuple(paths), warnings


def overlay_status() -> tuple[Path, int | None] | None:
    """For `mll doctor`: None without an overlay, else (file, paths added) or (file, None) when it is ignored."""
    up = overlay_path()
    if not up.is_file():
        return None
    from . import service_probes as sp
    shipped = len(sp.load().listing_paths)
    paths, warnings = load()
    if any("overlay ignored" in w for w in warnings):
        return up, None
    return up, len(paths) - shipped


# ---------------------------------------------------------------- which paths apply (M1)

def applicable(paths, base_url: str, style: str, keep_own: bool = False, root_keyless: bool = False) -> list[Planned]:
    """The listing paths sent to this base, in order: relative to the request base (no query, no user info), `root`
    entries only when the request base has no path (except `root_keyless`, below), an entry starting with the base's own last segment skipped, and
    the URL checked under the base as requests would send it (anything else is never sent and never counted).
    `keep_own` (v0.48.1, backlog 196): under --no-key no models stage runs, so a family's own listing path stays.
    `root_keyless` (v0.56.0): for a base with a path, the `ROOT_KEYLESS` entries go to the origin root instead
    of being skipped; the caller passes it for the keyless part only."""
    from . import families
    from .detectors.endpoint import prepared_under_base, request_base
    fam = families.get(style)
    # v0.48.0 (review m9): the family's models stage sends it (not under --no-key: v0.48.1)
    own = fam.listing_path if fam is not None and not keep_own else None
    try:
        u = urlsplit(request_base(base_url, style))
        netloc = u.netloc.rpartition("@")[2]
    except ValueError:
        return []
    segs = [s for s in u.path.split("/") if s]
    base_path = u.path.rstrip("/")
    base = urlunsplit((u.scheme, netloc, base_path, "", ""))
    out = []
    origin = urlunsplit((u.scheme, netloc, "", "", ""))
    for p in paths:
        if p.base == "root" and segs:
            if root_keyless and ROOT_KEYLESS.get(p.id) == p.path:
                url = urlunsplit((u.scheme, netloc, p.path, "", ""))
                if prepared_under_base(origin, url):
                    out.append(Planned(p.id, p.path, url, p.path))
            continue
        if segs and p.path.strip("/").split("/")[0] == segs[-1]:
            continue
        if own is not None and p.path == own:
            continue
        url = urlunsplit((u.scheme, netloc, base_path + p.path, "", ""))
        if not prepared_under_base(base, url):
            continue
        out.append(Planned(p.id, p.path, url, base_path + p.path))
    return out


def parts(paths, base_url: str, style: str, intensity: int, keyed: bool, no_key: bool = False
          ) -> tuple[list[Planned], list[Planned]]:
    """(keyless part, keyed part): keyless at intensity >= 1 or always under --no-key; keyed at intensity >= 2 with a
    key (never under --no-key)."""
    planned = applicable(paths, base_url, style, keep_own=no_key)
    rooted = applicable(paths, base_url, style, keep_own=no_key, root_keyless=True)    # v0.56.0 (Q3): keyless only
    nokey = rooted if (no_key or intensity >= 1) else []
    key = planned if (not no_key and keyed and intensity >= 2) else []
    return nokey, key


# ---------------------------------------------------------------- classification (G3, m1)

def _clean_id(v: str, keys) -> str | None:
    from .detectors.endpoint import escape_control
    s = escape_control(scrub(v, keys))
    return s if 0 < len(s) <= ID_MAX else None


def _clean_version(v: Any, keys) -> str | None:
    """v0.56.0 (V2): a version string as the server reported it: scrub → escape, then kept only when unchanged by both
    and VERSION_RE matches (≤ 64 characters, no space or control character); anything else None."""
    from .detectors.endpoint import escape_control
    if not isinstance(v, str) or len(v) > 64:
        return None
    s = escape_control(scrub(v, keys))
    return s if s == v and VERSION_RE.fullmatch(s) else None


def _clean_key(v: str | None, keys) -> str | None:
    """Work review M1: a list key is API text too: scrub (the key in use) → escape → cut; empty = None."""
    from .detectors.endpoint import escape_control
    if v is None:
        return None
    s = escape_control(scrub(v, keys))[:ID_MAX]
    return s or None


def _items(data: Any) -> tuple[list | None, str | None]:
    """The container of a listing: a top-level list of objects, or the one key of a dict whose value is a list of
    objects (error keys excluded). (None, None) otherwise."""
    if isinstance(data, list):
        return (data, None) if all(isinstance(x, dict) for x in data) else (None, None)
    if not isinstance(data, dict):
        return None, None
    cands = [k for k, v in data.items() if isinstance(k, str) and k not in NOT_LIST_KEYS and isinstance(v, list)
             and all(isinstance(x, dict) for x in v)]
    if len(cands) != 1:
        return None, None
    return data[cands[0]], cands[0]


def _paged(data: Any) -> bool:
    if not isinstance(data, dict):
        return False
    return data.get("has_more") is True or any(data.get(k) not in (None, "", False, [], {}) for k in NEXT_KEYS)


def classify(status: int | None, headers: dict | None, data: Any, key: str | None = None) -> Result:
    """One reply's class by its shape (pure; never raises on any input)."""
    try:
        return _classify(status, headers, data, key)
    except Exception:  # noqa: BLE001 — a classifier never raises; an unreadable reply is an error
        return Result("error", status if isinstance(status, int) else None)


def _classify(status: int | None, headers: dict | None, data: Any, key: str | None) -> Result:
    from .detectors.endpoint import canonical_text, truncated
    if not isinstance(status, int) or isinstance(status, bool):
        return Result("error", None)
    if 300 <= status < 400:
        return Result("redirect", status)
    if status == 429:
        return Result("rate limited", status)
    if status in (401, 403):
        return Result("auth required", status)
    if status == 405:                                       # v0.46.0 (L1): the path may exist; GET is refused
        return Result("method not allowed", status)
    if status in (404, 410):
        return Result("not found", status)
    if 400 <= status < 500:
        text = scrub(canonical_text(data)[:TEXT_SCAN], [key]).lower()
        hdr = " ".join(str(v) for k, v in (headers or {}).items() if str(k).lower() == "www-authenticate").lower()
        return Result("auth required" if hdr or any(w in text for w in AUTH_WORDS) else "other", status)
    if status >= 500:
        return Result("error", status)
    if not 200 <= status < 300:
        return Result("other", status)
    if truncated(data):
        return Result("error", status)
    if isinstance(data, dict) and "_text" in data:       # v0.46.0 (L2): a page that is not JSON is not a fault
        return Result("other", status)
    items, list_key = _items(data)
    if items is None:
        if isinstance(data, dict):
            mk = next((k for k in INFO_KEYS if isinstance(data.get(k), str)), None)
            model = _clean_id(data[mk], [key]) if mk else None
            version = _clean_version(data.get("version"), [key])          # v0.56.0 (V2)
            if model is not None or version is not None:
                return Result("server info", status, id_key=mk if model is not None else None, model=model,
                              version=version)
        return Result("other", status)
    list_key = _clean_key(list_key, [key])
    if not items:
        return Result("listing (empty)", status, count=0, list_key=list_key)
    id_key = next((k for k in ID_KEYS
                   if sum(1 for x in items if isinstance(x.get(k), str)) >= ID_SHARE * len(items)), None)
    if id_key is None:
        return Result("other", status)
    keys = [key]
    ids, seen = [], set()
    for x in items:
        v = x.get(id_key)
        if not isinstance(v, str):
            continue
        c = _clean_id(v, keys)
        if c is None or c in seen:
            continue
        seen.add(c)
        ids.append(c)
        if len(ids) > MAX_MODELS:
            break
    cls = "listing (first page)" if _paged(data) else "listing"
    return Result(cls, status, count=len(items), list_key=list_key, id_key=id_key, ids=ids)


# ---------------------------------------------------------------- the stages (G2) and evidence (G4)

@dataclass
class PartRun:
    auth: str                                   # "none" | "key"
    rows: list[dict] = field(default_factory=list)
    results: list[tuple[Planned, Result]] = field(default_factory=list)
    sent: int = 0
    notes: list[str] = field(default_factory=list)


def run_part(client: Any, planned: list[Planned], keyed: bool) -> PartRun:
    """Send one part: one GET per planned path (no body, no retry, no redirect followed, not timed); replies kept in
    `client.path_replies` only. A 429 ends the part (the rest is not sent, noted). A transport error is class `error`."""
    from . import hooks
    run = PartRun("key" if keyed else "none")
    digests: list[str | None] = []
    for i, pl in enumerate(planned):
        run.sent += 1
        try:
            status, headers, data = client.path_get(pl.sent, pl.url, auth=keyed)
        except (hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
            raise
        except Exception:  # noqa: BLE001 — one failed GET never ends the part
            status, headers, data = None, {}, None
        res = classify(status, headers, data, client.api_key)
        digests.append(_digest(data))
        row: dict[str, Any] = {"path": pl.sent, "auth": run.auth, "status": status, "class": res.cls}
        if res.count is not None:
            row["count"] = res.count
        if res.list_key is not None:
            row["list_key"] = res.list_key
        if res.id_key is not None:
            row["id_key"] = res.id_key
        if res.model is not None:
            row["model"] = res.model
        if res.version is not None:
            row["version"] = res.version
        run.rows.append(row)
        run.results.append((pl, res))
        if res.cls == "rate limited":
            left = len(planned) - i - 1
            if left:
                run.notes.append(f"stopped at HTTP 429 on GET {pl.sent}; {left} path(s) not sent")
            break
    if len(run.rows) == len(planned) and uniform(run.rows, digests):   # a part cut short is not
        for row in run.rows:
            row["uniform"] = True
        run.notes.append(uniform_text(run.rows))
    return run


def _digest(data: Any) -> str | None:
    """v0.46.0 (L3): SHA-256 of a reply's canonical text, compared within one part only and never stored."""
    import hashlib
    from .detectors.endpoint import canonical_text
    try:
        return hashlib.sha256(canonical_text(data).encode("utf-8", "surrogatepass")).hexdigest()
    except Exception:  # noqa: BLE001 — no digest = never uniform
        return None


def uniform(rows: list[dict], digests: list[str | None]) -> bool:
    """v0.46.0 (L3): >= UNIFORM_MIN replies, one status (not 404/410, an honest \"not found\"), one body, no listing."""
    if len(rows) < UNIFORM_MIN or len(digests) != len(rows) or None in digests or len(set(digests)) != 1:
        return False
    statuses = {r.get("status") for r in rows}
    st = next(iter(statuses)) if len(statuses) == 1 else None
    if not isinstance(st, int) or st in UNIFORM_EXEMPT:      # a transport error (no status) is never uniform
        return False
    return not any(r.get("class") in LISTING_CLASSES + ("listing (empty)", "error", "rate limited")
                   or (r.get("class") == "server info" and r.get("model") is not None)
                   for r in rows)    # failures and 429s are never "alike"; v0.56.0 (review M1): a
    #                                  version alone is not a served model, so a catch-all route keeps its note


def uniform_text(rows: list[dict]) -> str:
    st = rows[0].get("status") if rows else None
    if st in (401, 403):                        # 0.46.1 (backlog 184): an auth wall in front of every path
        return UNIFORM_AUTH_NOTE.format(st=st)
    return UNIFORM_NOTE.format(st=f" (HTTP {st})" if isinstance(st, int) else "")


def _model_listed(run: PartRun, model: str | None) -> str | None:
    if not model:
        return None
    return next((pl.sent for pl, r in run.results if pl.id not in LOADED_IDS and model in r.ids), None)


def evidence(runs: list[PartRun], model: str | None, have_models: bool) -> list[Evidence]:
    """`deployment.listing_paths` per part that sent at least one request, and (D3) `deployment.available_models` from
    the first listing (keyed before keyless, then path order) when this run stored no `/models` ids."""
    out: list[Evidence] = []
    for run in runs:
        if not run.sent:
            continue
        notes = list(run.notes)
        if (hit := _model_listed(run, model)) is not None:
            notes.append(f"model under test listed at GET {hit}")
        out.append(Evidence(field=LISTING_PATHS, value=run.rows, confidence=CONFIDENCE,
                            source=LISTING_PATHS_KEY if run.auth == "key" else LISTING_PATHS_NONE,
                            note="; ".join(notes) or None))
    if have_models:
        return out
    for run in sorted(runs, key=lambda r: r.auth != "key"):
        for pl, r in run.results:
            if r.cls in LISTING_CLASSES and r.ids and pl.id not in LOADED_IDS:     # v0.56.0 (review M3)
                part = "key" if run.auth == "key" else "no key"
                src = f"{SOURCE_PREFIX}{pl.sent}"
                note = f"listed at GET {pl.sent} ({part}); below a /models listing"
                out.append(Evidence(field="deployment.available_models", value=r.ids[:MAX_MODELS],
                                    confidence=MODELS_CONFIDENCE, source=src, note=note))
                capped = (f"first {MAX_MODELS} of {r.count} stored" if len(r.ids) > MAX_MODELS
                          else "first page only; the API lists more" if r.cls == "listing (first page)" else None)
                if capped:
                    out.append(Evidence(field="deployment.available_models_capped", value=capped,
                                        confidence=MODELS_CONFIDENCE, source=src, note=note))
                return out
    return out


def has_models(ev: list[Evidence]) -> bool:
    """Whether this run stored `/models` ids (keyed or keyless)."""
    return any(e.field == "deployment.available_models" and e.source in MODELS_SOURCES and e.value for e in ev)


def models_source(source: str) -> bool:
    """A `catalogue:<path>` source (ids from a listing path)."""
    return source.startswith(SOURCE_PREFIX + "/")


def _part_source(e: Evidence) -> str:
    return LISTING_PATHS_KEY if "(key)" in (e.note or "") else LISTING_PATHS_NONE


def replaced(e: Evidence, new_sources: set[str]) -> bool:
    """Revision M4: whether a run with evidence sources `new_sources` replaces the earlier `catalogue:*` item `e`.
    Rows: only by a run that sent the same part. `catalogue:<path>` ids: by a run that stored `/models` ids, or one that
    sent the part they came from."""
    if not e.source.startswith(SOURCE_PREFIX):
        return False
    if e.source in (LISTING_PATHS_NONE, LISTING_PATHS_KEY):
        return e.source in new_sources
    if models_source(e.source):
        return bool(MODELS_SOURCES & new_sources) or _part_source(e) in new_sources
    return e.source in new_sources


def line(row: dict) -> str:
    """`GET /foundation-models (no key): auth required (HTTP 403)`; escaped."""
    from .detectors.endpoint import escape_control as esc
    part = "key" if row.get("auth") == "key" else "no key"
    cls = str(row.get("class"))
    st = row.get("status")
    text = f"GET {row.get('path')} ({part}): {cls}"
    if cls in LISTING_CLASSES and isinstance(row.get("count"), int):
        n = row["count"]
        where = ".".join(str(x) for x in (row.get("list_key"), row.get("id_key")) if x)
        text += f", {n} item{'' if n == 1 else 's'}" + (f" under {where}" if where else "")
    elif cls == "listing (empty)" and row.get("list_key"):
        text += f" under {row['list_key']}"
    elif cls == "server info" and (isinstance(row.get("model"), str) or isinstance(row.get("version"), str)):
        if isinstance(row.get("model"), str):
            text += f", serves {row['model']}"
        if isinstance(row.get("version"), str):       # v0.56.0 (V3)
            text += f", version {row['version']}"
    elif st is not None:
        text += f" (HTTP {st})"
    return esc(text)
