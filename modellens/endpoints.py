# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Known endpoints (v0.21.0).

`endpoints.yaml` (shipped) names known API endpoints: base URL, API style, the auth header each expects, region and
the provider's API reference. A user file at `$MODELLENS_HOME/endpoints.yaml` adds entries; a user entry whose name a
shipped entry already has is refused alone, with one warning (no silent shadowing). Both files are validated before
use: no keys, no prices, no unknown keys, no YAML anchors, at most 64 KB. Reading creates nothing.

Names never look like a profile-ID prefix (4-12 hex characters), so `mll probe NAME` can never be read as one.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from .secrets import scrub

FILE = Path(__file__).resolve().parent / "endpoints.yaml"
USER_FILE = "endpoints.yaml"
MAX_FILE = 64 * 1024
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,39}$")
HEX_RE = re.compile(r"^[0-9a-f]{4,12}$")
KEYS = {"name", "base_url", "api_style", "auth", "region", "docs", "local", "kind"}
KINDS = ("storefront", "router")        # v0.27.0: what a provider link from this entry says (default storefront)
REQUIRED = ("name", "base_url", "api_style", "auth")     # v0.41.0: `docs` optional, checked when present
from .families import STYLES  # noqa: E402  (v0.48.0: the one table)
AUTHS = ("bearer", "x-api-key", "none")
LOCAL_HOSTS = ("127.0.0.1", "localhost")
REGION_CHARS = 40


class EndpointFileError(ValueError):
    """An endpoints file is malformed; nothing was sent."""


@dataclass(frozen=True)
class Endpoint:
    name: str
    base_url: str
    api_style: str
    auth: str
    docs: str | None = None           # v0.41.0: optional (the owner's list of 2026-11-29 gives base URLs only)
    region: str | None = None
    local: bool = False
    origin: str = "shipped"           # shipped | user
    kind: str = "storefront"          # v0.27.0: storefront | router

    def row(self) -> dict:
        return asdict(self)


def _fail(where: str, msg: str):
    raise EndpointFileError(f"{where}: {msg}")


def _anchors(text: str, where: str) -> None:
    """No anchors or aliases (a billion-laughs file is refused before it is built)."""
    try:
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None) is not None:
                _fail(where, "YAML anchors and aliases are not allowed")
    except yaml.YAMLError as exc:
        _fail(where, f"not valid YAML: {exc}")


def _url(where: str, url: Any, local: bool) -> str:
    if not isinstance(url, str) or not url or len(url) > 300 or any(ord(c) < 33 or ord(c) == 127 for c in url):
        _fail(where, "base_url must be a URL without spaces or control characters")
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        _fail(where, f"base_url {url!r} is not a valid URL")
    if u.username is not None or u.password is not None or "@" in u.netloc:
        _fail(where, "base_url may not hold a user name or password")
    if u.query or u.fragment or "?" in url or "#" in url:
        _fail(where, "base_url may not hold a query or a fragment (a key could hide there)")
    host = (u.hostname or "").lower()
    if local:
        if u.scheme not in ("http", "https") or host not in LOCAL_HOSTS:
            _fail(where, "a local entry's base_url is http://127.0.0.1:<port>/… or http://localhost:<port>/…")
    elif u.scheme != "https" or not host or host in LOCAL_HOSTS:
        _fail(where, "base_url must be https (only local entries may be http on 127.0.0.1 or localhost)")
    del port
    return url


def _entry(d: Any, i: int, where: str) -> Endpoint:
    w = f"{where}: endpoints[{i}]"
    if not isinstance(d, dict):
        _fail(w, "must be a mapping")
    if isinstance(d.get("name"), str):
        w = f"{where}: endpoint {d['name'][:40]!r}"
    unknown = sorted(str(k) for k in d if k not in KEYS)
    if unknown:
        _fail(w, f"unknown key(s) {', '.join(unknown)} (allowed: {', '.join(sorted(KEYS))}; no keys or prices)")
    for k in REQUIRED:
        if not isinstance(d.get(k), str) or not d[k]:
            _fail(w, f"needs a string `{k}`")
    for k, v in d.items():
        if isinstance(v, str) and scrub(v) != v:
            _fail(w, f"`{k}` looks like it holds a key; endpoints files never hold keys")
    name = d["name"]
    if not NAME_RE.fullmatch(name):
        _fail(w, "name must be 2-40 characters: a lower-case letter, then lower-case letters, digits or -")
    if HEX_RE.fullmatch(name):
        _fail(w, "a name of 4-12 hex characters could be read as a profile ID prefix")
    local = d.get("local", False)
    if not isinstance(local, bool):
        _fail(w, "local must be true or false")
    if d["api_style"] not in STYLES:
        _fail(w, f"api_style must be one of {', '.join(STYLES)}")
    if d["auth"] not in AUTHS:
        _fail(w, f"auth must be one of {', '.join(AUTHS)}")
    region = d.get("region")
    if region is not None and (not isinstance(region, str) or not region or len(region) > REGION_CHARS
                               or any(ord(c) < 32 for c in region)):
        _fail(w, f"region must be a short text of at most {REGION_CHARS} characters")
    docs = d.get("docs")
    if docs is not None:
        try:
            du = urlsplit(docs) if isinstance(docs, str) else None
        except ValueError:
            du = None
        if du is None or du.scheme != "https" or not du.hostname or du.username or du.password or len(docs) > 300:
            _fail(w, "docs must be an https URL")
    kind = d.get("kind", "storefront")
    if kind not in KINDS:
        _fail(w, f"kind must be one of {', '.join(KINDS)}")
    return Endpoint(name=name, base_url=_url(w, d["base_url"], local), api_style=d["api_style"], auth=d["auth"],
                    docs=docs, region=region, local=local, kind=kind)


def validate(doc: Any, where: str) -> list[Endpoint]:
    if not isinstance(doc, dict) or set(doc) - {"version", "endpoints"}:
        _fail(where, "top level must hold version and endpoints only")
    if type(doc.get("version")) is not int or doc.get("version") != 1:          # v0.43.4 (B4): not `true`
        _fail(where, "version must be 1")
    raw = doc.get("endpoints")
    if not isinstance(raw, list):
        _fail(where, "endpoints must be a list")
    out = [_entry(d, i, where) for i, d in enumerate(raw)]
    names = [e.name for e in out]
    dup = sorted({n for n in names if names.count(n) > 1})
    if dup:
        _fail(where, f"duplicate name(s) {', '.join(dup)}")
    return out


def read_file(path: Path) -> list[Endpoint]:
    where = str(path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        _fail(where, f"cannot read: {exc}")
    if len(raw) > MAX_FILE:
        _fail(where, f"over {MAX_FILE // 1024} KB")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        _fail(where, "not UTF-8")
    _anchors(text, where)
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        _fail(where, f"not valid YAML: {exc}")
    return validate(doc, where)


def user_path() -> Path:
    """`$MODELLENS_HOME/endpoints.yaml` (default ~/.modellens); never created."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / USER_FILE


def load(user: bool = True) -> tuple[list[Endpoint], list[str]]:
    """(the shipped entries plus the user's, warnings). A user entry with a shipped name is refused alone (m9)."""
    shipped = read_file(FILE)
    warnings: list[str] = []
    if not user:
        return shipped, warnings
    p = user_path()
    if not p.is_file():
        return shipped, warnings
    names = {e.name for e in shipped}
    out = list(shipped)
    for e in read_file(p):
        if e.name in names:
            warnings.append(f"{p}: endpoint {e.name!r} is a shipped name; the user entry is ignored")
            continue
        out.append(Endpoint(**{**e.row(), "origin": "user"}))
    return out, warnings


def find(name: str) -> tuple[Endpoint | None, list[str]]:
    eps, warnings = load()
    return next((e for e in eps if e.name == name), None), warnings


# ---------------------------------------------------------------- v0.60.0: save endpoints you probed

ADD_HEADER = ("# Your own known endpoints (ModelLens). `mll endpoints add` appends entries here; you may edit the file.\n"
              "version: 1\nendpoints:\n")


def _q(v: str) -> str:
    return "'" + v.replace("'", "''") + "'"


def entry_text(e: dict) -> str:
    """One entry as block YAML (single-quoted strings), appended under `endpoints:`."""
    # re-check 2 m1: the name quoted too (`no`/`on`/`null` stay strings)
    lines = [f"  - name: {_q(e['name'])}", f"    base_url: {_q(e['base_url'])}", f"    api_style: {e['api_style']}",
             f"    auth: {e['auth']}"]
    if e.get("local"):
        lines.append("    local: true")
    return "\n".join(lines) + "\n"


def suggest_name(url: str, taken: set) -> str | None:
    """A NAME_RE name from the host (`api.kilo.ai` → `kilo`, a local port → `local-8080`), unique against `taken`."""
    try:
        u = urlsplit(url)
        host, port = (u.hostname or "").lower(), u.port
    except ValueError:
        return None
    if host in LOCAL_HOSTS:
        base = f"local-{port or 80}"
    else:
        labels = [x for x in host.split(".") if x]
        core = [x for x in labels[:-1] if x not in ("api", "www", "inference", "gateway", "llm")] or labels[:1]
        base = re.sub(r"[^a-z0-9-]+", "-", "-".join(core[-2:])).strip("-")
    if not base or not base[0].isalpha():
        base = "ep-" + base
    base = base[:36].rstrip("-")
    name, n = base, 2
    while name in taken or not NAME_RE.fullmatch(name) or HEX_RE.fullmatch(name):
        name = f"{base}-{n}"
        n += 1
        if n > 99:
            return None
    return name


def entry_for_profile(p: Any, taken: set) -> dict:
    """The entry a stored endpoint profile suggests: its location (credentials refused), style, auth header (stored
    `none`, else the style's header) and a suggested name; `problem` says why it cannot be saved (never a key)."""
    from .detectors import endpoint as ep
    loc = str(p.target.location or "")
    loc = ep.base_of(loc)                                          # save the base, never a full chat URL (= base_key)
    style = ep.style_for(loc, p.target.api_style)
    hdr = ep.stored_auth_header(p)
    auth = "none" if hdr == ep.NO_AUTH else (hdr if hdr in AUTHS else ("x-api-key" if style == "anthropic" else "bearer"))
    try:
        host = (urlsplit(loc).hostname or "").lower()
    except ValueError:
        host = ""
    e = {"name": suggest_name(loc, taken), "base_url": loc, "api_style": style, "auth": auth,
         "local": host in LOCAL_HOSTS}
    e["problem"] = check_entry(e)
    return e


def check_entry(e: dict) -> str | None:
    """The validator's verdict on one entry (None = valid); never echoes a value it refuses."""
    from .detectors import endpoint as ep
    if ep.url_credential_problem(str(e.get("base_url") or "")):
        return "the URL holds user info, a query or a fragment: not saved"
    try:
        _entry({k: v for k, v in e.items() if k in KEYS and v not in (None, False)}, 0, "entry")
    except EndpointFileError as exc:
        return str(exc).split(": ", 2)[-1]
    return None


def unnamed(profiles: list) -> list[dict]:
    """Stored endpoint profiles whose location no known endpoint (shipped or user) names, one per `location_key`
    (the newest profile decides style and auth), each with a suggested entry."""
    from .detectors import endpoint as ep
    eps, _ = load()
    named = {ep.base_key(e.base_url) for e in eps}
    taken = {e.name for e in eps}
    seen: dict = {}
    for p in sorted(profiles, key=lambda x: str(getattr(x, "updated_at", "")), reverse=True):
        if p.target.kind != "endpoint":
            continue
        k = ep.base_key(str(p.target.location or ""))   # a full chat URL counts as its base
        if not k or k in named or k in seen:
            continue
        e = entry_for_profile(p, taken)
        if e["name"]:
            taken.add(e["name"])
        seen[k] = {**e, "location_key": k}
    return list(seen.values())


def unnamed_in(store) -> list[dict]:
    """`unnamed` over a store's endpoint profiles (read only)."""
    rows = [r for r in store.list() if r.get("kind") == "endpoint"]
    return unnamed([p for r in rows if (p := store.get(r["id"])) is not None])


def add(entries: list[dict], *, dry_run: bool = False) -> list[dict]:
    """Append entries to the user file: every entry checked first (validator rules, no credential URL, names unique
    against shipped and user entries, a location no entry names yet); the new text is validated whole before an atomic
    replace (temp file 0600 + os.replace); comments and existing entries are kept byte for byte. Returns the entries."""
    from .detectors import endpoint as ep
    from .paths import mll_home
    eps, _ = load()
    names = {e.name for e in eps}
    keys_ = {ep.base_key(e.base_url) for e in eps}
    out = []
    for e in entries:
        e = {k: e.get(k) for k in ("name", "base_url", "api_style", "auth", "local")}
        e["local"] = bool(e.get("local"))
        why = check_entry(e)
        if why:
            raise ValueError(f"endpoint {str(e.get('name'))[:40]!r}: {why}")
        if e["name"] in names:
            raise ValueError(f"endpoint {e['name']!r}: the name is already known (shipped or in your endpoints.yaml)")
        k = ep.base_key(e["base_url"])   # `…/v1/chat/completions` is the endpoint `…/v1` names
        if k in keys_:
            raise ValueError(f"endpoint {e['name']!r}: an endpoint already names this URL")
        names.add(e["name"])
        keys_.add(k)
        out.append(e)
    if dry_run or not out:
        return out
    p = user_path()
    if p.is_symlink():                                           # re-check 2 m4: never replace a link with a file
        raise ValueError(f"{p} is a symbolic link; add the entries by hand")
    try:
        if p.resolve() == FILE.resolve() or (p.exists() and os.path.samefile(p, FILE)):
            raise ValueError(f"{p} is the shipped endpoints file; set MODELLENS_HOME elsewhere")     # re-check 2 m2
    except OSError:
        pass
    old = p.read_text(encoding="utf-8") if p.is_file() else ""
    if old and not old.endswith("\n"):
        old += "\n"
    text = (old or ADD_HEADER) + "".join(entry_text(e) for e in out)
    if len(text.encode("utf-8")) > MAX_FILE:
        raise ValueError(f"{p} would be over {MAX_FILE // 1024} KB")
    try:
        _anchors(text, str(p))
        got = validate(yaml.safe_load(text), str(p))
    except (EndpointFileError, yaml.YAMLError) as exc:
        raise ValueError(f"{p} cannot be appended to as it is (edit it by hand): {exc}") from None
    before = len(read_file(p)) if old else 0
    if len(got) != before + len(out) or [g.name for g in got[before:]] != [e["name"] for e in out]:
        raise ValueError(f"{p}: the `endpoints:` list is not the last block of the file; add the entries by hand")
    mll_home()
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return out
