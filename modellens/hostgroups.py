# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.66.0 (plan): what kind of host answers at a base URL, for grouping saved models: a lab that sells its own
models, a cloud platform, an inference host, or a router. A row may name two groups. A host without a row has no group and is shown
as such: nothing is inferred here. A sorting aid, never evidence, never stored in a profile, and nothing is sent.

`host_groups.yaml` (shipped) and the user's `$MODELLENS_HOME/host_groups.yaml` share one format; a match in the user's file wins.
Both are validated before use; a bad user file is ignored whole with one warning. Reading creates nothing.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import re
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit

import yaml

from .secrets import scrub

FILE = Path(__file__).resolve().parent / "host_groups.yaml"
USER_FILE = "host_groups.yaml"
MAX_FILE = 256 * 1024
MAX_ROWS = 2000
MAX_NEST = 8
NAME_CHARS = 60
WHY_CHARS = 120
GROUPS = (
    ("lab", "Labs", "Sells models it makes itself, such as Anthropic, Google or DeepSeek"),
    ("cloud", "Cloud platforms", "A computing cloud that also serves models, such as Amazon Bedrock or OVHcloud"),
    ("inference", "Inference hosts", "Runs mostly open models itself or on its own network, such as DeepInfra or Novita"),
    ("router", "Routers", "Passes your request on to other hosts, such as OpenRouter or Hugging Face"),
)
IDS = tuple(g[0] for g in GROUPS)
BASES = ("page", "listing", "known")
KEYS = {"name", "domains", "groups", "basis", "why"}
LABEL_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-*")
LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".internal", ".home.arpa")


class HostGroupsError(ValueError):
    """A host groups file is malformed."""


def _fail(msg: str):
    raise HostGroupsError(msg)


def _text(where: str, key: str, v: Any, most: int) -> str:
    if not isinstance(v, str) or not v.strip() or len(v) > most or not v.isprintable():
        _fail(f"{where}: {key} must be a text of 1-{most} printable characters")
    if scrub(v) != v:
        _fail(f"{where}: {key} looks like it holds a key")
    return v


def _is_domain(v: Any) -> bool:
    """A lower-case host name of 2 or more labels; `*` only before the last two."""
    if not isinstance(v, str) or len(v) > 253:
        return False
    labels = v.split(".")
    return len(labels) >= 2 and all(0 < len(x) <= 63 and LABEL_CHARS.issuperset(x) for x in labels) and "*" not in "".join(labels[-2:])


def _row(d: Any, i: int) -> dict:
    w = f"hosts[{i}]"
    if not isinstance(d, dict) or not all(isinstance(k, str) for k in d) or set(d) - KEYS:
        _fail(f"{w}: must hold only {', '.join(sorted(KEYS))}")
    name = _text(w, "name", d.get("name"), NAME_CHARS)
    domains, groups = d.get("domains"), d.get("groups")
    if not isinstance(domains, list) or not domains or not all(map(_is_domain, domains)):
        _fail(f"{w}: domains must be a list of lower-case host names (no scheme, port or path; `*` only before the last two labels)")
    if any(scrub(x) != x for x in domains):
        _fail(f"{w}: a domain looks like it holds a key")
    if not isinstance(groups, list) or not 1 <= len(groups) <= 2 or not all(isinstance(g, str) and g in IDS for g in groups) \
            or len(set(groups)) != len(groups):
        _fail(f"{w}: groups must be one or two of {', '.join(IDS)}")
    basis = d.get("basis")
    if basis is not None and basis not in BASES:
        _fail(f"{w}: basis must be one of {', '.join(BASES)}")
    why = _text(w, "why", d["why"], WHY_CHARS) if "why" in d else None
    return {"name": name, "domains": domains, "groups": [g for g in IDS if g in groups], "basis": basis, "why": why}


def validate(doc: Any) -> dict[str, dict]:
    """{domain: row} of a parsed file."""
    if not isinstance(doc, dict) or set(doc) - {"version", "read", "hosts"} or type(doc.get("version")) is not int or doc["version"] != 1:
        _fail("top level must hold version: 1, hosts and optionally read")
    if "read" in doc:
        _text("top level", "read", doc["read"], 10)
    rows = doc.get("hosts")
    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        _fail(f"hosts must be a list of at most {MAX_ROWS} rows")
    out: dict[str, dict] = {}
    for i, d in enumerate(rows):
        r = _row(d, i)
        for dom in r["domains"]:
            if dom in out:
                _fail(f"hosts[{i}]: {dom} is listed twice")
            out[dom] = r
    return out


def read_file(path: Path) -> tuple[dict[str, dict], str]:
    """({domain: row}, digest of the bytes); HostGroupsError on anything malformed."""
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_FILE + 1)
    except OSError as exc:
        _fail(f"cannot read: {exc.strerror}")
    if len(raw) > MAX_FILE:
        _fail(f"over {MAX_FILE // 1024} KB")
    try:
        text = raw.decode("utf-8")
        depth = 0
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None) is not None:
                _fail("YAML anchors and aliases are not allowed")
            if getattr(ev, "tag", None) is not None:  # PyYAML raises anything on a wrongly tagged value
                _fail("YAML tags are not allowed")
            depth += isinstance(ev, yaml.CollectionStartEvent) - isinstance(ev, yaml.CollectionEndEvent)
            if depth > MAX_NEST:                      # before the parser's slow deep nesting
                _fail("nested too deep")
        doc = yaml.safe_load(text)
    except (UnicodeDecodeError, yaml.YAMLError, RecursionError, ValueError) as exc:
        if isinstance(exc, HostGroupsError):
            raise
        _fail("not valid UTF-8 YAML")                 # never the parser's text: it quotes the file
    return validate(doc), hashlib.sha256(raw).hexdigest()


def user_path() -> Path:
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / USER_FILE


_CACHE: dict[str, tuple] = {}                         # path -> (stat stamp, rows, digest, warning)


def _load(path: Path, *, optional: bool) -> tuple[dict, str, str | None]:
    try:
        st = os.stat(path)
        stamp = (st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    except OSError:
        stamp = None
    if stamp is None and optional:
        return {}, "", None
    hit = _CACHE.get(str(path))
    if hit is None or hit[0] != stamp:
        try:
            rows, digest = read_file(path)
            hit = (stamp, rows, digest, None)
        except HostGroupsError as exc:
            hit = (stamp, {}, f"bad:{stamp}", f"{path.name} is ignored: {exc}")
        _CACHE[str(path)] = hit
    return hit[1:]


def _host(location: Any) -> str | None:
    if not isinstance(location, str) or "://" not in location:
        return None
    try:
        return (urlsplit(location).hostname or "").lower().rstrip(".") or None
    except ValueError:
        return None


def is_local(host: str) -> bool:
    """This machine or a private network, read from the name alone (no DNS): loopback and non-global addresses in any
    spelling, names without a dot, and the usual private suffixes."""
    if host == "localhost" or host.endswith(LOCAL_SUFFIXES):
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    if re.fullmatch(r"(0x[0-9a-f]{1,8}|[0-9]{1,12})(\.(0x[0-9a-f]{1,8}|[0-9]{1,12})){0,3}", host):   # 127.1, 0x7f000001
        import socket
        try:
            return not ipaddress.ip_address(socket.inet_aton(host)).is_global
        except (OSError, ValueError):
            return False
    return "." not in host and ":" not in host


def _like(pattern: str, label: str) -> bool:
    """`*` = any characters inside this one label; linear in the label (no regex built from a file)."""
    parts = pattern.split("*")
    if len(parts) == 1:
        return pattern == label
    if len(label) < len(parts[0]) + len(parts[-1]) or not label.startswith(parts[0]) or not label.endswith(parts[-1]):
        return False
    at, end = len(parts[0]), len(label) - len(parts[-1])
    for mid in parts[1:-1]:
        at = label.find(mid, at, end)
        if at < 0:
            return False
        at += len(mid)
    return True


def match(host: str, rows: dict[str, dict]) -> dict | None:
    """The row of the longest listed domain (most labels, a plain one before a `*` one) that `host` is or sits under."""
    if len(host) > 253:
        return None
    labels = host.split(".")
    wild = [(d.split("."), r) for d, r in rows.items() if "*" in d]
    for i in range(len(labels)):
        tail = labels[i:]
        if (r := rows.get(".".join(tail))) is not None:
            return r
        for pat, r in wild:
            if len(pat) == len(tail) and all(map(_like, pat, tail)):
                return r
    return None


def lookup(locations: Iterable) -> dict:
    """`plugin_api.host_groups`'s document."""
    shipped, d1, w1 = _load(FILE, optional=False)
    user, d2, w2 = _load(user_path(), optional=True)
    hosts: dict = {}
    for loc in locations:
        host = _host(loc)
        out = {"groups": [], "local": False, "name": None, "why": None, "basis": None, "source": None}
        if host:
            r, source = match(host, user), "user"
            if r is None:
                r, source = match(host, shipped), "shipped"
            if r is not None:
                out.update(groups=list(r["groups"]), name=r["name"], why=r["why"], basis=r["basis"], source=source)
            else:
                out["local"] = is_local(host)
        hosts[loc] = out
    return {"groups": [{"id": i, "label": label, "help": text} for i, label, text in GROUPS], "hosts": hosts,
            "digest": hashlib.sha256(f"{d1}|{d2}".encode()).hexdigest()[:12], "warnings": [w for w in (w1, w2) if w]}
