# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.49.0 (plan): read AIMap scan exports (github.com/BishopFox/aimap,
shape at 65c820c in aimap-shape-65c820c.md) into import records. Pure: reads the user's files, never the
network. Untrusted input: bounded reads, no recursion beyond `endpoint.PARSE_NEST`, every kept string scrubbed, then
escaped, then cut; bad types are ignored per key. Only LLM servers become records; what is never read is listed in the
shape note (system prompts, tool descriptions, geo, headers, banners, raw data, scan sources)."""
from __future__ import annotations

import ipaddress
import json
import math
import hashlib
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import secrets
from .detectors import endpoint as ep

MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024      # review m2: over every file of one command
MAX_RECORDS = 100_000                     # documents over every file of one command
MAX_MODELS = 64                           # models of one record (the rest counted `models cut`)
MAX_FACTORS = 16
MAX_TAGS = 32
CUT = 200
ID_CUT = 64
TAG_CUT = 64
SOURCE = "aimap:scan"
CONFIDENCE = 0.4                          # below every own measurement; refine.EXTERNAL_PREFIXES drops it anyway
TOOL = "aimap"
LLM_PROTOCOLS = ("ollama", "openai_compat", "huggingface", "textgen_webui")
MODEL_TOOLS = ("ollama", "openai_compat")         # live_probe stores one model per tools[] entry for these only
STYLES = {"ollama": "ollama", "openai_compat": "openai", "huggingface": "tgi"}
AUTH = ("none", "api_key", "api_key_weak", "oauth", "basic", "unknown")
META_STR = {"digest": 80, "family": 64, "parameter_size": 32, "quantization": 32, "owned_by": 64}
META_INT = ("size_bytes", "created")
DOC_KEYS = ("ip", "url", "protocol", "port")
_HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
_WRAP = ("$oid", "$date", "$numberInt", "$numberLong", "$numberDouble", "$numberDecimal")


class AimapError(Exception):
    """A file refused whole: `name` (as given) and `reason` (never its content)."""

    def __init__(self, name: str, reason: str):
        super().__init__(f"{name}: {reason}")
        self.name, self.reason = name, reason


@dataclass
class Record:
    location: str
    api_style: str | None
    models: list[str]
    scan: dict                    # external_scan without `model`
    meta: dict                    # model name -> metadata
    last_seen: str | None


@dataclass
class Loaded:
    files: list[dict] = field(default_factory=list)
    records: list[Record] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    documents: int = 0
    digests: list[bytes] = field(default_factory=list)      # v0.56.0: SHA-256 of each file's parsed bytes

    @property
    def sha256(self) -> str:
        """v0.56.0 (G1): SHA-256 over the per-file SHA-256s of the bytes parsed, in argument order."""
        return hashlib.sha256(b"".join(self.digests)).hexdigest()

    def skip(self, reason: str, n: int = 1) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + n


# ---------------------------------------------------------------- values
def clean(v: Any, cut: int = CUT) -> str | None:
    """A non-blank string, scrubbed → escaped → cut; anything else None."""
    if not isinstance(v, str):
        return None
    v = v.strip()
    if not v:
        return None
    return ep.escape_control(secrets.scrub(v))[:cut] or None


def model_name(v: Any) -> str | None:
    """A model id, cleaned as `clean`; None when scrubbing changed it (different key-shaped ids would
    all become `***` and share one profile)."""
    c = clean(v)
    return c if c is not None and secrets.scrub(v.strip()) == v.strip() else None


def unwrap(v: Any) -> Any:
    """Extended JSON wrappers (`{"$oid": …}`, `{"$date": …}`, `$number*`) to plain values; anything else as is."""
    for _ in range(3):
        if isinstance(v, dict) and len(v) == 1:
            k = next(iter(v))
            if k in _WRAP:
                v = v[k]
                if k in ("$numberInt", "$numberLong") and isinstance(v, str) and re.fullmatch(r"-?[0-9]{1,19}", v):
                    v = int(v)
                elif k in ("$numberDouble", "$numberDecimal") and isinstance(v, str) and len(v) <= 40:
                    try:
                        v = float(v)
                    except ValueError:
                        return None
                continue
        break
    return v


def number(v: Any) -> float | int | None:
    v = unwrap(v)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def iso(v: Any) -> str | None:
    """A date as ISO UTC `YYYY-MM-DDTHH:MM:SSZ` (review m3): an ISO string (naive = UTC), or epoch milliseconds (seconds
    when below 1e11, as `$date`'s numberLong is ms); anything else None."""
    v = unwrap(v)
    try:
        if isinstance(v, str) and 10 <= len(v) <= 40:
            d = datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        elif (n := number(v)) is not None:
            d = datetime.fromtimestamp(n / 1000 if abs(n) >= 1e11 else n, tz=timezone.utc)
        else:
            return None
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):     # year 1 / 9999 with an offset overflows here
        return None


def _host(h: str) -> str | None:
    """An IP literal (IPv6 in brackets) or a plain DNS name; anything else None."""
    h = h.strip().strip("[]")
    if "%" in h:                                  # review n1: no IPv6 zone ids
        return None
    try:
        a = ipaddress.ip_address(h)
        return f"[{a.compressed}]" if a.version == 6 else a.compressed
    except ValueError:
        pass
    if re.fullmatch(r"[0-9.]+", h):               # review n1: `127.1`-style spellings are not DNS names
        return None
    return h.lower() if len(h) <= 253 and _HOST.fullmatch(h) and ".." not in h else None


def _port(v: Any) -> int | None:
    v = unwrap(v)
    if isinstance(v, str) and re.fullmatch(r"[0-9]{1,5}", v):
        v = int(v)
    return v if isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 65535 else None


def location(doc: dict, style: str | None) -> str | None:
    """S3: scheme://host[:port] from `url` (its path dropped: it may be a discovery path, review m1), else from `ip` and
    `port` (https when `server.tls` is truthy); openai style gets `/v1`. None when nothing usable (or a URL that still
    fails `url_credential_problem`)."""
    base = None
    url = unwrap(doc.get("url"))
    if isinstance(url, str) and len(url) <= 2048 and not ep.raw_url_problem(url) and "://" in url:
        try:
            u = urlsplit(url)
            if u.scheme.lower() in ("http", "https") and not u.username and not u.password and "@" not in u.netloc \
                    and u.hostname and (h := _host(u.hostname)) is not None:
                port = u.port
                if port != 0:                     # port 0 is not the default port
                    base = f"{u.scheme.lower()}://{h}" + (f":{port}" if port else "")
        except ValueError:
            base = None
    if base is None and isinstance(ip := unwrap(doc.get("ip")), str) and (h := _host(ip)) is not None:
        port = _port(doc.get("port"))
        server = doc.get("server")
        tls = bool(server.get("tls")) if isinstance(server, dict) else False
        if port is not None or doc.get("port") is None:
            base = f"{'https' if tls else 'http'}://{h}" + (f":{port}" if port else "")
    if base is None:
        return None
    if style == "openai":
        base += "/v1"
    return None if ep.url_credential_problem(base) else base


def _models(doc: dict, protocol: str | None) -> tuple[list[str], dict, int]:
    names: list[str] = []
    meta: dict[str, dict] = {}
    m = model_name(unwrap(doc.get("model")))
    if m:
        names.append(m)
    tools = doc.get("tools")
    if protocol in MODEL_TOOLS and isinstance(tools, list):
        for t in tools[:MAX_MODELS * 4]:
            if not isinstance(t, dict) or not (n := model_name(t.get("name"))):
                continue
            if n not in names:
                names.append(n)
            params = t.get("parameters")
            if isinstance(params, dict) and n not in meta:
                d = {k: c for k, cut in META_STR.items() if (c := clean(unwrap(params.get(k)), cut))}
                d.update({k: int(v) for k in META_INT if isinstance(v := number(params.get(k)), int) and v >= 0})
                meta[n] = d
    cut = max(0, len(names) - MAX_MODELS)
    return names[:MAX_MODELS], meta, cut


def _strings(v: Any, n: int, cut: int) -> list[str]:
    if not isinstance(v, list):
        return []
    out: list[str] = []
    for x in v[:n * 4]:
        if (c := clean(x, cut)) and c not in out:
            out.append(c)
    return out[:n]


def extract(doc: Any, out: Loaded) -> None:
    """One document → a Record in `out.records`, or a counted skip."""
    if not isinstance(doc, dict):
        out.skip("not an object")
        return
    proto = unwrap(doc.get("protocol"))
    proto = proto.strip().lower() if isinstance(proto, str) else None
    models, meta, cut = _models(doc, proto)
    if proto not in LLM_PROTOCOLS and not models:
        out.skip("not an LLM server")
        return
    style = STYLES.get(proto or "")
    loc = location(doc, style)
    if loc is None:
        out.skip("no usable location")
        return
    if cut:
        out.skip("models cut", cut)
    rid = unwrap(doc.get("id")) if doc.get("id") is not None else unwrap(doc.get("_id"))
    rid = str(rid) if isinstance(rid, int) and not isinstance(rid, bool) else rid
    combos = doc.get("dangerous_combos")
    tc = number(doc.get("tool_count"))
    risk = number(doc.get("risk_score"))
    auth = unwrap(doc.get("auth_status"))
    scan = {"tool": TOOL, "record": clean(rid, ID_CUT), "protocol": clean(proto, 40),
            "framework": clean(unwrap(doc.get("framework")), 80),
            "auth_status": auth if auth in AUTH else ("unknown" if auth is not None else None),
            "risk_score": round(float(risk), 2) if risk is not None and 0 <= risk <= 10 else None,
            "risk_factors": _strings(doc.get("risk_factors"), MAX_FACTORS, CUT),
            "tags": _strings(doc.get("tags"), MAX_TAGS, TAG_CUT),
            "tool_count": int(tc) if isinstance(tc, int) and tc >= 0 else None,
            "dangerous_combos": len(combos) if isinstance(combos, list) else None,
            "first_seen": iso(doc.get("first_seen")), "last_seen": iso(doc.get("last_seen"))}
    out.records.append(Record(location=loc, api_style=style, models=models, scan=scan, meta=meta,
                              last_seen=scan["last_seen"]))


# ---------------------------------------------------------------- files
def read_file(path: Path, name: str) -> bytes:
    """A bounded read that never follows a symlink (O_NOFOLLOW) and never blocks on a FIFO; a regular file only."""
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError as exc:
        raise AimapError(name, "cannot be opened (a symlink, missing or unreadable)" if exc.errno else
                         "cannot be opened") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise AimapError(name, "not a regular file")
        if st.st_size > MAX_FILE_BYTES:
            raise AimapError(name, f"larger than {MAX_FILE_BYTES} bytes")
        chunks, size = [], 0
        while True:
            b = os.read(fd, 1 << 20)
            if not b:
                break
            size += len(b)
            if size > MAX_FILE_BYTES:
                raise AimapError(name, f"larger than {MAX_FILE_BYTES} bytes")
            chunks.append(b)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _no_constant(c: str):
    raise ValueError(f"non-finite number {c}")


def _loads(text: str) -> Any:
    return json.loads(text, parse_constant=_no_constant)


def parse(data: bytes, name: str) -> tuple[str, list]:
    """I1: (shape, documents) of one file: page, document, array or lines."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AimapError(name, "not UTF-8 text") from None
    text = text.strip()
    if not text:
        raise AimapError(name, "empty")
    if not ep.nest_ok(text, ep.PARSE_NEST):
        raise AimapError(name, f"nested deeper than {ep.PARSE_NEST}")
    try:
        if text[0] == "[":
            doc = _loads(text)
            if not isinstance(doc, list):
                raise AimapError(name, "not an AIMap export")
            return "array", doc
        if text[0] != "{":
            raise AimapError(name, "not an AIMap export (a JSON object, array or JSON Lines)")
        try:
            doc = _loads(text)
        except json.JSONDecodeError as exc:
            if not exc.msg.startswith("Extra data"):
                raise
            docs = []
            for i, line in enumerate(text.split("\n"), 1):     # review m1: never U+2028 etc. (raw in JSON strings)
                if line.strip():
                    try:
                        docs.append(_loads(line))
                    except (ValueError, RecursionError):
                        raise AimapError(name, f"line {i}: not a JSON document") from None
            return "lines", docs
    except (ValueError, RecursionError):
        raise AimapError(name, "not valid JSON (or a non-finite number)") from None
    if isinstance(doc, dict) and isinstance(doc.get("items"), list):
        return "page", doc["items"]
    if isinstance(doc, dict) and any(k in doc for k in DOC_KEYS):
        return "document", [doc]
    raise AimapError(name, "not an AIMap export (no items list or endpoint document)")


def load(paths: list, names: list[str] | None = None) -> Loaded:
    """I3: every file read, parsed and reduced to its records before anything is written; one bad file raises."""
    out, total = Loaded(), 0
    for i, p in enumerate(paths):
        name = names[i] if names else str(p)
        data = read_file(Path(p), name)
        dg = hashlib.sha256(data).digest()          # v0.56.0 (G1): of the very bytes parsed below
        out.digests.append(dg)
        total += len(data)
        if total > MAX_TOTAL_BYTES:
            raise AimapError(name, f"the files together are larger than {MAX_TOTAL_BYTES} bytes")
        shape, docs = parse(data, name)
        del data
        out.documents += len(docs)
        if out.documents > MAX_RECORDS:
            raise AimapError(name, f"more than {MAX_RECORDS} records in all")
        before = len(out.records)
        for d in docs:
            extract(d, out)
        out.files.append({"name": Path(name).name, "shape": shape, "records": len(docs),
                          "llm_records": len(out.records) - before, "sha256": dg.hex()})
    return out
