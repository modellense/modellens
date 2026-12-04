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
