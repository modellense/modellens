# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Reference data sources (v0.31.0,; `RefSource`/`RefRows` are plugin_api 2 additions).

A source is `RefSource(name, licence, attribution, redistributable, fetch, load, requests, url)`:
- `fetch(client)`: a network source sends its GETs through `client.get(url) -> (status, data)` (the core's own client:
  no credential, no redirect followed, no retry, the decoded body capped at MAX_REFDATA_BYTES, inside the command's
  request scope; `data` is the parsed JSON body as `endpoint.parse_body` gives it) and returns what `load` reads; a
  local source ignores the client. `requests`: how many GETs `fetch` sends at most (0 for a local source; every
  source's count goes into one plan, at most REQUEST_CAP in all). `url`: the first URL it fetches (the plan's host).
- `load(raw) -> RefRows`: the rows; the core validates them afterwards (validate.check_rows), so a plugin cannot
  bypass validation.
- `redistributable`: the source's own declaration (the core cannot check it). False keeps every row inside
  refdata.sqlite: never profile evidence, never the snapshot; only `refdata show/status/diff` print them.

Core 0.31.1 (all defaulted, nothing changes for a source without them):
- `credential = (header, ENV_VAR)`: the core reads the variable at send time and sends `header: <value>` only to the
  source's own `url` (same scheme, host, port, path), never stores it and scrubs it from every note. Allowed only on an
  https URL, or http to a loopback host (a local stub); the URL has no user info, query or fragment. Variable unset:
  the source is skipped ("key not set"), 0 requests.
- `min_requests`: the fewest GETs `fetch` sends (default `requests`); the plan's stage is `min_requests–requests`.
- `labels`: {"facts": "... v{version} ...", "speeds": "... {statistic} ..."}, the headings `refdata show` prints over the
  source's facts and speeds (plain text; `{version}`/`{statistic}` replaced by the escaped values).
`fetch` gets its own client per source, bound to that source's `requests` and its `url`; a GET beyond either raises
`RequestBudget` and the source stores nothing.

Built-ins: `creators` (modellens/refdata/creators.yaml, 0 requests) and `models.dev` (one GET). A plugin method
`refdata_sources` returns a list of RefSource; names `[a-z][a-z0-9.-]{0,31}`, `creators` and `models.dev` reserved,
a name claimed by two plugins is withdrawn from both (as exporters, D1 of v0.24.0).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import SOURCE_REQUEST_CAP
from .validate import RefRows, SourceSkipped, creator_keys, creators_rows, modelsdev_rows

HERE = Path(__file__).resolve().parent
CREATORS_PATH = HERE / "creators.yaml"
MODELSDEV_URL = "https://models.dev/api.json"
NAME_RE = re.compile(r"[a-z][a-z0-9.-]{0,31}")
HEADER_RE = re.compile(r"[a-z][a-z0-9-]{0,63}")                      # 0.31.1: a credential header name (lowercase)
ENV_RE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")                         # 0.31.1: the variable holding the key
FORBIDDEN_HEADERS = ("host", "content-type", "content-length", "connection", "transfer-encoding", "cookie")
LOOPBACK = ("127.0.0.1", "::1", "localhost")
RESERVED = ("creators", "models.dev")
MODELSDEV_NOTICE = "Copyright (c) 2025 models.dev"


@dataclass(frozen=True)
class RefSource:
    name: str
    licence: str
    attribution: str
    redistributable: bool
    fetch: Callable[[Any], Any]
    load: Callable[[Any], RefRows]
    requests: int = 0
    url: str | None = None
    credential: tuple | None = None      # 0.31.1: (header, ENV_VAR)
    min_requests: int | None = None      # 0.31.1: default `requests`
    labels: dict | None = None           # 0.31.1: headings for `refdata show` ("facts", "speeds")

    @property
    def fewest(self) -> int:
        return self.requests if self.min_requests is None else self.min_requests


def key_allowed(url: str) -> str | None:
    """0.31.1: None when a key may be sent to `url` (https, or http to a loopback host; no user info,
    query or fragment), else why not."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(str(url))
        host = (u.hostname or "").lower()
        u.port
    except ValueError:
        return "not a valid URL"
    if u.username or u.password or u.query or u.fragment:
        return "a keyed source's URL has no user info, query or fragment"
    if not host:
        return "a keyed source's URL names a host"
    if u.scheme == "https" or (u.scheme == "http" and host in LOOPBACK):
        return None
    return "a key is sent only over https (or http to a loopback host)"


def key_of(s: RefSource) -> str | None:
    """The key of a keyed source, read now from its variable (None when unset or empty)."""
    if not s.credential:
        return None
    return os.environ.get(s.credential[1]) or None


def read_creators_doc(path: Path | None = None) -> Any:
    import yaml
    return yaml.safe_load((path or CREATORS_PATH).read_text(encoding="utf-8"))


def creators_loaded() -> RefRows:
    return creators_rows(read_creators_doc())


def modelsdev_url() -> str:
    """models.dev's URL; `MODELLENS_REFDATA_MODELSDEV_URL` overrides it for the test server (dev/trials only).
    0.43.7 (F4, review M2): the override follows the free overrides' rule (loopback http(s), no user info, query,
    fragment, whitespace or control character), ValueError before any request."""
    raw = os.environ.get("MODELLENS_REFDATA_MODELSDEV_URL")
    if not raw:
        return MODELSDEV_URL
    from ..free.sources import check_override
    return check_override("MODELLENS_REFDATA_MODELSDEV_URL", raw)


def _fetch_modelsdev(client) -> Any:
    status, data = client.get(modelsdev_url())
    if status != 200:
        raise SourceSkipped(f"models.dev: HTTP {status}; nothing read")
    return data


def load_modelsdev(raw: Any) -> RefRows:
    return modelsdev_rows(raw, creator_keys(creators_loaded()))


def builtin() -> list[RefSource]:
    return [RefSource("creators", "Apache-2.0", "ModelLens creators.yaml (each row cites the creator's pricing page)",
                      True, lambda client: read_creators_doc(), creators_rows, 0, None),
            RefSource("models.dev", "MIT", f"models.dev, {MODELSDEV_NOTICE}", True, _fetch_modelsdev,
                      load_modelsdev, 1, modelsdev_url())]


# ---------------------------------------------------------------- plugin sources
def validated(obj) -> tuple[list[RefSource], str | None]:
    """A plugin's `refdata_sources()`: (sources, None) or ([], why the plugin is refused). Called once at discovery."""
    try:
        got = obj.refdata_sources()
    except Exception as exc:  # noqa: BLE001 — a broken plugin never breaks the core
        return [], f"refdata_sources() failed: {type(exc).__name__}: {exc}"
    if not isinstance(got, (list, tuple)):
        return [], "refdata_sources() must return a list of plugin_api.RefSource"
    names = set()
    for s in got:
        if not isinstance(s, RefSource):
            return [], "refdata_sources(): not a plugin_api.RefSource"
        if not isinstance(s.name, str) or not NAME_RE.fullmatch(s.name):
            return [], f"refdata source name {s.name!r} invalid (lowercase letters, digits, '.', '-'; up to 32)"
        if s.name in RESERVED:
            return [], f"refdata source name {s.name!r} is reserved by the core"
        if s.name in names:
            return [], f"refdata source {s.name!r} listed twice"
        names.add(s.name)
        if not all(isinstance(x, str) and x.strip() for x in (s.licence, s.attribution)):
            return [], f"refdata source {s.name}: licence and attribution are required"
        if not isinstance(s.redistributable, bool):
            return [], f"refdata source {s.name}: redistributable must be True or False"
        if not callable(s.fetch) or not callable(s.load):
            return [], f"refdata source {s.name}: fetch and load must be callable"
        if type(s.requests) is not int or not 0 <= s.requests <= SOURCE_REQUEST_CAP:
            return [], f"refdata source {s.name}: requests must be an int 0-{SOURCE_REQUEST_CAP}"
        if s.requests and (not isinstance(s.url, str) or not s.url.startswith(("https://", "http://"))):
            return [], f"refdata source {s.name}: a network source names its URL"
        if s.min_requests is not None and (type(s.min_requests) is not int or not 0 <= s.min_requests <= s.requests):
            return [], f"refdata source {s.name}: min_requests must be an int 0-requests"
        if s.credential is not None:
            c = s.credential
            if not (isinstance(c, tuple) and len(c) == 2 and all(isinstance(x, str) for x in c)):
                return [], f"refdata source {s.name}: credential must be (header, ENV_VAR)"
            if not HEADER_RE.fullmatch(c[0]) or c[0] in FORBIDDEN_HEADERS:
                return [], f"refdata source {s.name}: credential header {c[0][:40]!r} invalid (lowercase letters, " \
                           "digits, '-')"
            if not ENV_RE.fullmatch(c[1]):
                return [], f"refdata source {s.name}: credential variable {c[1][:40]!r} invalid (A-Z, 0-9, '_')"
            if not s.requests:
                return [], f"refdata source {s.name}: a credential needs a network source"
            if (why := key_allowed(s.url)) is not None:
                return [], f"refdata source {s.name}: {why}"
        if s.labels is not None and (not isinstance(s.labels, dict) or set(s.labels) - {"facts", "speeds"} or not all(
                isinstance(v, str) and 0 < len(v) <= 80 for v in s.labels.values())):
            return [], f"refdata source {s.name}: labels must be {{'facts'|'speeds': text up to 80}}"
    return list(got), None


def plugin_sources() -> tuple[dict[str, tuple[str, RefSource]], dict[str, list[str]]]:
    """({name: (plugin name, RefSource)} in use, {name: [plugins]} withdrawn because two plugins claim it)."""
    from .. import plugins
    claims: dict[str, list] = {}
    for p in plugins.active():
        if getattr(p, "api", None) != 2:
            continue
        for s in plugins.refdata_sources_of(p):
            claims.setdefault(s.name, []).append((p.name, s))
    use = {n: c[0] for n, c in sorted(claims.items()) if len(c) == 1}
    withdrawn = {n: [pn for pn, _ in c] for n, c in sorted(claims.items()) if len(c) > 1}
    return use, withdrawn


def all_sources() -> list[RefSource]:
    return builtin() + [s for _, s in plugin_sources()[0].values()]
