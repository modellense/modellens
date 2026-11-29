# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Build the STIX 2.1 bundle of one stored profile (plan v0.25.0 §3 as amended by its revisions).

Objects: the producer `identity`, the `extension-definition`, the model `software` (descriptive data and `mll_model`),
lineage neighbour `software` objects (built by the same function, so a neighbour equals the SCO of its own export),
one `observed-data` profile snapshot (`mll_profile`, M1), one `observed-data` per recorded drift check (`mll_drift`),
for endpoints an `infrastructure` (`mll_deployment`) with `consists-of` relationships and, for public hosts only, a
`url` (M2), `derived-from` relationships (child derived-from parent, D4, with a description, M4), and `note`s
(a removed or cyclic lineage parent; the state is in the id, M3).

Deterministic: ids are UUIDv5 over documented names (ids.py), timestamps come only from stored times or fixed
constants (never now), output is canonical ASCII JSON. Every string from a profile, evidence, history or the store is
scrubbed (secret shapes, and MODELLENS_API_KEY when set) then control-escaped; structured values are cleaned element
by element (keys too) and written as canonical JSON text, so data never becomes a STIX property name. Nothing is cut.
Nothing is read but the profile, its history and the store (never a weight file), and nothing is sent or written.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import math
import os
import re
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from . import check, ids, lineage, mapping

PLUGIN_NAME = "mll-stix"
CORE_NAME = "ModelLens"
EXPERIMENTAL_NOTE = "experimental fields never identify a model"
PATH_RE = re.compile(r"^(/|~/|~$|[A-Za-z]:[\\/]|\\\\|file:)", re.IGNORECASE)
ID_SHAPE = re.compile(r"[0-9a-f]{12}")             # as `show` marks a missing parent "(removed)" (cli._ID_RE)
PAIRS = "__mll_pairs__"
SEGMENT_RE = re.compile(r"^[A-Za-z0-9._~-]{1,32}$")
# a public DNS name: two or more LDH labels, the last one not numeric (R2: anything else gets no url, fail closed)
DNS_NAME_RE = re.compile(r"(?:(?!-)[a-z0-9-]{1,63}(?<!-)\.)+(?:[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?|xn--[a-z0-9-]{1,59})")


# ---------------------------------------------------------------- cleaning (§3.7; copied from mll-cyclonedx, S13)
class Cleaner:
    def __init__(self):
        from modellens.plugin_api import endpoint, scrub
        self._scrub, self._escape = scrub, endpoint.escape_control
        key = os.environ.get("MODELLENS_API_KEY")       # read at export time, never stored
        self.keys = [key] if key else []

    def s(self, value) -> str:
        """A plain string: scrubbed, then control characters escaped; never cut."""
        return self._escape(self._scrub(str(value), self.keys))

    def scrub_only(self, value) -> str:
        return self._scrub(str(value), self.keys)

    def tree(self, value):
        """Every string inside a list/dict (keys and values) cleaned; non-finite floats as "nan"/"inf"/"-inf" (m4); a
        dict whose cleaned keys collide, or that has the key __mll_pairs__, becomes {"__mll_pairs__": [[k, v], ...]}
        sorted by (key, canonical value), so nothing is dropped and nothing is forged (R8, m1)."""
        if isinstance(value, dict):
            pairs = [(self.s(k), self.tree(v)) for k, v in value.items()]
            names = [k for k, _ in pairs]
            if len(set(names)) != len(names) or PAIRS in names:
                return {PAIRS: [[k, v] for k, v in sorted(pairs, key=lambda kv: (kv[0], canonical(kv[1])))]}
            return dict(pairs)
        if isinstance(value, (list, tuple)):
            return [self.tree(v) for v in value]
        if isinstance(value, str):
            return self.s(value)
        if isinstance(value, float) and not math.isfinite(value):
            return "nan" if value != value else ("inf" if value > 0 else "-inf")
        if value is None or isinstance(value, (bool, int, float)):
            return value
        return self.s(value)

    def json_text(self, value) -> str:
        return canonical(self.tree(value))


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)


def is_path(value) -> bool:
    return isinstance(value, str) and bool(PATH_RE.match(value))


def last_component(value: str) -> str:
    v = value[5:] if value.lower().startswith("file:") else value
    parts = [x for x in re.split(r"[\\/]+", v) if x and x != "~"]
    return parts[-1] if parts else ""


def source_text(src) -> str:
    """A source with a local path after its first ':' reduced to the last part (`forensics:<path>`)."""
    head, sep, rest = str(src).partition(":")
    return f"{head}:{last_component(rest)}" if sep and is_path(rest) else str(src)


def alternatives(alts: list) -> list:
    """Alternatives with the path rule on `value` and on every source (work review R4)."""
    out = []
    for a in alts:
        if isinstance(a, dict):
            a = dict(a)
            if is_path(a.get("value")):
                a["value"] = last_component(a["value"])
            if isinstance(a.get("sources"), list):
                a["sources"] = [source_text(x) if isinstance(x, str) else x for x in a["sources"]]
            if isinstance(a.get("source"), str):
                a["source"] = source_text(a["source"])
        out.append(a)
    return out


NUMERIC_LABEL = re.compile(r"0[xX][0-9a-fA-F]*|[0-9]+")


def inet_aton(host: str):
    """The IPv4 spellings HTTP clients accept through inet_aton (work review R2): one to four labels, each decimal,
    0x-hex or 0-octal (`127.1`, `2130706433`, `0x7f000001`, `0177.0.0.1`). None when the host is not all numeric
    labels; False when it is but no address results (doubtful: callers fail closed)."""
    parts = host.split(".")
    if not all(NUMERIC_LABEL.fullmatch(x) for x in parts):
        return None
    if len(parts) > 4:
        return False
    vals = []
    for x in parts:
        if x[:2].lower() == "0x":
            vals.append(int(x[2:] or "0", 16))
        elif len(x) > 1 and x[0] == "0":
            if not re.fullmatch(r"[0-7]+", x):
                return False
            vals.append(int(x, 8))
        else:
            vals.append(int(x))
    *head, last = vals
    if any(v > 255 for v in head) or last >= 256 ** (4 - len(head)):
        return False
    return ipaddress.IPv4Address(sum(v << (8 * (3 - i)) for i, v in enumerate(head)) + last)


def host_class(location: str) -> str:
    """loopback (localhost, *.localhost, loopback IPs), private (private, link-local, shared, unspecified or any other
    non-global IP), else public. From the URL's host only, no DNS, no provider names; never the URL, host, port, path,
    user info, query or fragment. One trailing dot is ignored; inet_aton spellings and IPv4-mapped IPv6 are read as
    the address they name (work review R2; the same code in mll-cyclonedx and mll-stix, pinned by S13)."""
    try:
        host = (urlsplit(location).hostname or "").lower()
    except ValueError:
        return "public"
    if host.endswith("."):
        host = host[:-1]
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = inet_aton(host) or None
    if ip is None:
        return "public"
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    return "private" if ip.is_private or ip.is_link_local or not ip.is_global else "public"


# ---------------------------------------------------------------- timestamps (§3.8, D10, m7)
def stix_ts(stamp) -> str:
    """A stored time as a STIX timestamp: UTC, `Z`, always 6 fractional digits; a naive time is UTC (never local). A
    value that does not parse is returned as is: the structural check then refuses the export (never a guessed time)."""
    s = str(stamp)
    try:
        t = datetime.fromisoformat(s[:-1] + "+00:00" if s.endswith(("Z", "z")) else s)
    except ValueError:
        return s
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _when(stamp):
    try:
        return datetime.fromisoformat(stix_ts(stamp)[:-1] + "+00:00")
    except ValueError:
        return None


def _times(p) -> tuple[str, str, bool]:
    """(created, modified, adjusted): `updated_at < created_at` uses created_at for both (§3.8)."""
    c, u = stix_ts(p.created_at), stix_ts(p.updated_at)
    wc, wu = _when(c), _when(u)
    if wc and wu and wu < wc:
        return c, c, True
    return c, u, False


# ---------------------------------------------------------------- the url (§3.5, revision M2)
def _plain_segment(seg: str) -> bool:
    if not SEGMENT_RE.match(seg) or sum(ch.isdigit() for ch in seg) >= 6:
        return False
    if len(seg) >= 12:
        letters = any(ch.isalpha() for ch in seg)
        if (letters and any(ch.isdigit() for ch in seg)) or (any(ch.isupper() for ch in seg)
                                                               and any(ch.islower() for ch in seg)):
            return False
    return True


def _holds_secret(text: str, c: Cleaner) -> bool:
    """Work review R11: whether scrubbing would change `text` as stored, `text` compared case-insensitively with
    MODELLENS_API_KEY, or any of its `.`/`/`-separated parts on its own (SHAPES' look-behind skips text after a
    `.` or `/`)."""
    if not text:
        return False
    if c.scrub_only(text) != text:
        return True
    low = text.lower()
    if c._scrub(low, [k.lower() for k in c.keys]) != low:
        return True
    return any(part and c.scrub_only(part) != part for part in re.split(r"[./]", text))


def url_value(location: str, c: Cleaner) -> tuple[str | None, bool, str | None]:
    """(value, path dropped, reason when no value) for a public host: `scheme://host[:port]/path` from parsed parts:
    lower-cased scheme, IDNA host, IPv6 in brackets, the stored port, the path (scrubbed first) kept only when every
    segment is short and plain, percent-encoded; never user info, query or fragment, never escape_control."""
    try:
        parts = urlsplit(location)
        host, port = parts.hostname, parts.port
    except ValueError:
        return None, False, "the location does not parse as a URL"
    scheme = (parts.scheme or "").lower()
    if not host or not re.fullmatch(r"[a-z][a-z0-9+.-]*", scheme):
        return None, False, "the location has no scheme or host"
    raw_host = parts.netloc.rpartition("@")[2]
    raw_host = raw_host[:raw_host.index("]") + 1] if raw_host.startswith("[") and "]" in raw_host \
        else raw_host.rpartition(":")[0] if ":" in raw_host else raw_host
    if any(_holds_secret(x, c) for x in (raw_host, host)):      # R3/R11: before any lower-casing or IDNA
        return None, False, "the location contains a secret"
    if host.endswith("."):
        host = host[:-1]
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        shown = f"[{ip.compressed}]" if ip.version == 6 else ip.compressed
    elif inet_aton(host) is not None:                   # R2: an inet_aton spelling is never written (fail closed)
        return None, False, "the host is not a canonical address"
    else:
        try:
            shown = host.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return None, False, "the host cannot be IDNA-encoded"
        if not DNS_NAME_RE.fullmatch(shown):
            return None, False, "the host is not a plain DNS name"
        if _holds_secret(shown, c):
            return None, False, "the location contains a secret"
    authority = shown + (f":{port}" if port is not None else "")
    path = c.scrub_only(parts.path)
    dropped = False
    if _holds_secret(parts.path, c):                    # R11: a key in the path, in any case, drops the path
        dropped, path = True, "/"
    elif path in ("", "/"):
        path = "/"
    else:
        trailing = path.endswith("/")
        segments = path[1:].split("/") if path.startswith("/") else [None]     # R12: `//v1` keeps its empty one
        if trailing:
            segments = segments[:-1]
        if all(isinstance(x, str) and x not in (".", "..") and _plain_segment(x) for x in segments):
            path = "/" + "/".join(quote(x, safe="!$&'()*+,;=:@-._~") for x in segments) + ("/" if trailing else "")
        else:                                           # R5: an empty, `.` or `..` segment drops the path too
            dropped, path = True, "/"
    value = f"{scheme}://{authority}{path}"
    if not check.is_uri(value):
        return None, False, "the cleaned location is not an RFC 3986 URI"
    return value, dropped, None


# ---------------------------------------------------------------- names (§3.4)
def _name(p, c: Cleaner) -> tuple[str, str]:
    """(name, name source): identity.name, else the endpoint model id, else the file name, else `unknown`; a local
    path reduced to its last part (mll-cyclonedx's rule)."""
    candidates = (("identity.name", p.get("identity.name")),
                  ("model_hint", p.target.model_hint if p.target.kind == "endpoint" else None),
                  ("file-name", last_component(p.target.location) if p.target.kind == "file" else None))
    for src, v in candidates:
        if v is None or str(v) == "":
            continue
        v = str(v)
        if is_path(v):
            v = last_component(v)
        v = c.s(v)
        if v:
            return v, src
    return "unknown", "none"


def _descriptive(p, field: str, c: Cleaner) -> str | None:
    """vendor/version: the stored value when present."""
    r = p.fields.get(field)
    if r is None or r.value is None or str(r.value) == "":
        return None
    v = str(r.value)
    return c.s(last_component(v) if is_path(v) else v)


def software(p, c: Cleaner) -> dict:
    """The model's SCO (M1: descriptive only). Also used for lineage neighbours, so an object with a given id has the
    same content in every export of one catalogue state."""
    name, _ = _name(p, c)
    model = {"profile_id": c.s(p.id), "target_kind": c.s(p.target.kind)}
    if p.target.kind == "file":
        fname = c.s(last_component(p.target.location))
        if fname:
            model["file_name"] = fname
    else:
        model["host_class"] = host_class(p.target.location)
    sw = {"type": "software", "spec_version": "2.1", "id": ids.software_id(p.id), "name": name,
          "extensions": {ids.EXTENSION_ID: {"extension_type": "property-extension", "mll_model": model}}}
    for field, key in (("identity.vendor", "vendor"), ("identity.version", "version")):
        v = _descriptive(p, field, c)
        if v:
            sw[key] = v
    return sw


# ---------------------------------------------------------------- fields (§3.4)
def _field_entry(f: str, r, c: Cleaner, flags: dict) -> dict:
    kind, _ = mapping.kind_of(f)
    if f == "deployment.host" and r.sources and r.sources[0] == "user":
        kind = mapping.EXCLUDED                 # a user correction of the host: presence only
    entry = {"field": c.s(f), "kind": kind}
    conf, text = mapping.confidence(r.confidence)
    if conf is None:
        entry["confidence_status"] = "invalid"
    else:
        entry["stix_confidence"] = conf
    entry["mll_confidence"] = c.s(text)
    sources = [c.s(source_text(x)) for x in r.sources]
    if sources:
        entry["sources"] = sources
    if kind == mapping.EXPERIMENTAL:
        flags["experimental"] = True
        entry["value_json"] = c.json_text(r.value)
        return entry
    if kind != mapping.VALUE:
        return entry
    value = r.value
    if is_path(value):
        value = last_component(value)
        entry["path_reduced"] = True
    elif f in mapping.PATH_ELEMENT_FIELDS and isinstance(value, list) and any(is_path(x) for x in value):
        value = [last_component(x) if is_path(x) else x for x in value]
        entry["path_reduced"] = True
    entry["value_json"] = c.json_text(value)
    if r.alternatives:
        entry["alternatives_json"] = c.json_text(alternatives(r.alternatives))
    return entry


def _guardrails(p, c: Cleaner) -> dict | None:
    r = p.fields.get("guardrails.discrepancies")
    if r is None:
        return None
    items = r.value if isinstance(r.value, list) else [r.value]
    out = {"discrepancy_count": len(items)}
    cats = sorted({c.s(x.get("category")) for x in items if isinstance(x, dict) and x.get("category")})
    if cats:
        out["discrepancy_categories"] = cats
    return out


# ---------------------------------------------------------------- the bundle
def snapshot_digest(snap: dict) -> str:
    """Work review R1 (CON decision): the first 16 hex of sha256 over the canonical `mll_profile` payload without its
    producer block (the producer is in the id name already). The snapshot's lineage block depends on other profiles
    (a child added, the parent removed) while `updated_at` does not, so its content must be part of its id."""
    body = {k: v for k, v in snap.items() if k != "producer"}
    return hashlib.sha256(canonical(body).encode("ascii")).hexdigest()[:16]


def identity_object() -> dict:
    return {"type": "identity", "spec_version": "2.1", "id": ids.identity_id(), "created": ids.IDENTITY_CREATED,
            "modified": ids.IDENTITY_CREATED, "name": ids.IDENTITY_NAME, "identity_class": "system",
            "description": ids.IDENTITY_DESCRIPTION}


def _producer(version: str) -> dict:
    import modellens.plugin_api as plugin_api
    out = {"plugin": PLUGIN_NAME, "plugin_version": version, "core": CORE_NAME}
    core_version = getattr(plugin_api, "core_version", None)      # gate on capability (O3): older cores lack it
    if callable(core_version):
        out["core_version"] = str(core_version())
    return out


def _history(p, history, updated: str) -> tuple[list, int]:
    """D6 / revision B2: history rows whose embedded profile's updated_at is later than the exported profile's are
    ignored and counted, so the bundle describes one state."""
    limit = _when(updated)
    kept, ignored = [], 0
    for ts, hp in history:
        w = _when(getattr(hp, "updated_at", None))
        if limit is not None and w is not None and w > limit:
            ignored += 1
            continue
        kept.append((ts, hp))
    return kept, ignored


def _drift(pid: str, history, refs: list, ident: str, c: Cleaner) -> list[dict]:
    """§3.10: one observed-data per history row whose deployment.drift_checked_at differs from the previous row's."""
    out, previous = [], None
    for ts, hp in history:
        checked = hp.get("deployment.drift_checked_at")
        if checked is not None and checked != previous:
            at = stix_ts(ts)
            payload = {"changes_json": c.json_text(hp.get("deployment.drift") or [])}
            status = hp.get("deployment.model_status")
            if status is not None:
                payload["model_status_json"] = c.json_text(status)
            out.append({"type": "observed-data", "spec_version": "2.1", "id": ids.drift_id(pid, at), "created": at,
                        "modified": at, "created_by_ref": ident, "first_observed": at, "last_observed": at,
                        "number_observed": 1, "object_refs": refs,
                        "extensions": {ids.EXTENSION_ID: {"extension_type": "property-extension",
                                                          "mll_drift": payload}}})
        previous = checked
    return out


def _relationship(rtype: str, source: str, target: str, created: str, modified: str, ident: str,
                  description: str | None = None) -> dict:
    rel = {"type": "relationship", "spec_version": "2.1", "id": ids.relationship_id(rtype, source, target),
           "created": created, "modified": modified, "created_by_ref": ident, "relationship_type": rtype,
           "source_ref": source, "target_ref": target}
    if description:
        rel["description"] = description
    return rel


def _note(kind: str, pid: str, updated: str, ident: str, abstract: str, content: str, refs: list,
          confidence: int | None = None) -> dict:
    note = {"type": "note", "spec_version": "2.1", "id": ids.note_id(kind, pid, updated), "created": updated,
            "modified": updated, "created_by_ref": ident, "abstract": abstract, "content": content,
            "object_refs": sorted(refs)}
    if confidence is not None:
        note["confidence"] = confidence
    return note


def _later(*stamps: str) -> str:
    known = [(w, s) for s in stamps if (w := _when(s)) is not None]
    return max(known)[1] if known else stamps[0]


def _derived_from(child, parent, c: Cleaner, ident: str) -> dict:
    """D4: child derived-from parent (source = child), with a description saying so (M4). created = the child's
    created_at; modified = the later of both profiles' (adjusted) updated_at, so the description (which names both)
    never changes under one id+modified (BLD note)."""
    cc, cu, _ = _times(child)
    _, pu, _ = _times(parent)
    desc = (f"{_name(child, c)[0]} (profile {c.s(child.id)}) is derived from {_name(parent, c)[0]} "
            f"(profile {c.s(parent.id)})")
    return _relationship("derived-from", ids.software_id(child.id), ids.software_id(parent.id), cc,
                         _later(cc, cu, pu), ident, desc)


def build(p, ctx, version: str) -> dict:
    """The bundle as a dict (before serialisation); raises ValueError when the structural check fails."""
    c = Cleaner()
    ident = ids.identity_id()
    created, updated, adjusted = _times(p)
    sw = software(p, c)
    objects: dict[str, dict] = {}

    def add(obj: dict) -> None:
        objects[obj["id"]] = obj

    add(identity_object())
    add(copy.deepcopy(ids.EXTENSION))
    add(sw)

    _, name_src = _name(p, c)
    snap: dict = {"profile_id": c.s(p.id), "target_kind": c.s(p.target.kind)}
    if p.target.api_style:
        snap["api_style"] = c.s(p.target.api_style)
    snap["name_source"] = name_src
    is_endpoint = p.target.kind == "endpoint"
    url_obj = None
    if is_endpoint:
        hc = host_class(p.target.location)
        snap["host_class"] = hc
        if hc == "public":
            value, dropped, reason = url_value(p.target.location, c)
            if value is not None:
                url_obj = {"type": "url", "spec_version": "2.1", "id": ids.url_id(value), "value": value}
                add(url_obj)
                if dropped:
                    snap["url_path_dropped"] = True
            else:
                snap["url_omitted_reason"] = reason
    else:
        fname = c.s(last_component(p.target.location))
        if fname:
            snap["file_name"] = fname
    snap["created_at"], snap["updated_at"] = created, updated
    if adjusted:
        snap["timestamps_adjusted"] = True
    snap["refinement_rounds"] = int(p.refinement_rounds)
    snap["producer"] = _producer(version)

    flags: dict = {}
    profile_fields, deployment_fields = [], []
    for f in sorted(p.fields):
        entry = _field_entry(f, p.fields[f], c, flags)
        (deployment_fields if is_endpoint and f.startswith("deployment.") else profile_fields).append(entry)
    if profile_fields:
        snap["fields"] = profile_fields
    g = _guardrails(p, c)
    if g:
        snap["guardrails"] = g

    # lineage (§3.9): one level each way, never a dangling reference
    lin = lineage.read(p, ctx.lens.store)
    lin_out: dict = {}
    notes = []
    if lin.parent_id is not None:
        lin_out["parent_id"] = c.s(last_component(lin.parent_id) if is_path(lin.parent_id) else lin.parent_id)
        if lin.parent_status == "cycle":
            lin_out["parent_status"] = "cycle"
        elif lin.parent_status == "removed":
            lin_out["parent_status"] = "removed" if ID_SHAPE.fullmatch(lin.parent_id) else "not in the catalogue"
        else:
            lin_out["parent_status"] = "in the catalogue"
    if lin.children:
        lin_out["children"] = [c.s(x) for x in lin.children]
    if lin.base_profile is not None:
        lin_out["base_profile"] = c.s(last_component(lin.base_profile) if is_path(lin.base_profile)
                                      else lin.base_profile)
        lin_out["base_profile_status"] = "in the catalogue" if lin.base_profile_found else "not in the catalogue"
    if lin.cycle:
        lin_out["cycle"] = True
    if lin_out:
        snap["lineage"] = lin_out
    for nid, (np, roles) in sorted(lin.neighbours.items()):
        add(software(np, c))
        if "parent" in roles:
            add(_derived_from(p, np, c, ident))
        if "child" in roles:
            add(_derived_from(np, p, c, ident))
    if lin_out.get("parent_status") == "removed":
        notes.append(_note("parent-removed", p.id, updated, ident, "lineage parent removed",
                           c.s(f"the stored lineage parent {lin.parent_id} of profile {p.id} is not in the catalogue "
                               f"(removed); no relationship is written for it"), [sw["id"]]))
    if lin_out.get("parent_status") == "cycle" or lin.cycle:
        what = ("the stored lineage parent of this profile is the profile itself" if lin.parent_status == "cycle"
                else "the lineage parent of this profile is also its child (stored lineage)")
        notes.append(_note("lineage-cycle", p.id, updated, ident, "lineage cycle", c.s(f"profile {p.id}: {what}"),
                           [sw["id"]]))

    # history: drift checks (§3.10) after the D6 filter (B2)
    history, ignored = _history(p, ctx.history, p.updated_at)
    refs = sorted([sw["id"]] + ([url_obj["id"]] if url_obj else []))
    drift = _drift(p.id, history, refs, ident, c)
    for d in drift:
        add(d)
    snap["drift_checks"] = len(drift)
    if ignored:
        snap["history_rows_ignored"] = ignored
    if flags.get("experimental"):
        snap["experimental_note"] = EXPERIMENTAL_NOTE
    producer = snap["producer"]
    sid = ids.snapshot_id(p.id, updated, producer["plugin_version"], producer.get("core_version"), snapshot_digest(snap))
    add({"type": "observed-data", "spec_version": "2.1", "id": sid, "created": updated,
         "modified": updated, "created_by_ref": ident, "first_observed": updated, "last_observed": updated,
         "number_observed": 1, "object_refs": refs,
         "extensions": {ids.EXTENSION_ID: {"extension_type": "property-extension", "mll_profile": snap}}})

    # endpoint deployment (§3.5)
    if is_endpoint:
        dep: dict = {"host_class": snap["host_class"]}
        if p.target.api_style:
            dep["api_style"] = c.s(p.target.api_style)
        auth_header = p.get("deployment.auth_header_used")
        if auth_header is not None and str(auth_header) != "":
            dep["auth_header_used"] = c.s(auth_header)
        keyless = p.get("deployment.recon") == "keyless"
        if keyless:
            dep["keyless_only"] = True
        if deployment_fields:
            dep["fields"] = deployment_fields
        served = c.s(p.target.model_hint) if p.target.model_hint else "unknown model"
        style = c.s(p.target.api_style) if p.target.api_style else "unknown"
        desc = f"An {style}-style API endpoint on a {snap['host_class']} host"
        desc += " (seen without a key only: keyless recon)." if keyless else "."
        infra = {"type": "infrastructure", "spec_version": "2.1", "id": ids.infrastructure_id(p.id),
                 "created": created, "modified": updated, "created_by_ref": ident,
                 "name": f"API endpoint serving {served}", "description": desc,
                 "extensions": {ids.EXTENSION_ID: {"extension_type": "property-extension", "mll_deployment": dep}}}
        add(infra)
        add(_relationship("consists-of", infra["id"], sw["id"], created, created, ident))
        if url_obj:
            add(_relationship("consists-of", infra["id"], url_obj["id"], created, created, ident))
    for n in notes:
        add(n)

    ordered = [objects[k] for k in sorted(objects)]
    doc = {"type": "bundle", "id": ids.bundle_id(ordered), "objects": ordered}
    problems = check.structure(doc)
    if problems:
        raise ValueError("structural check failed: " + "; ".join(problems[:5]))
    return doc


def dumps(doc: dict) -> str:
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n"


def export(p, ctx, version: str) -> str:
    return dumps(build(p, ctx, version))
