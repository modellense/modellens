# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The exporter's own structural check (plan v0.25.0 §4, revisions M2, m3, m9): only what the exporter writes, run on
every bundle before it is returned; a failure refuses the export. The full schema validation (the OASIS STIX 2.1
schemas and mll's extension schema) lives in the tests; the OASIS files are test data and are not shipped."""
from __future__ import annotations

import re
from datetime import datetime

from . import ids

UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"
ID_RE = re.compile(rf"^([a-z][a-z0-9-]+[a-z0-9])--({UUID})$")
TS_RE = re.compile(r"^\d{4}-(0[1-9]|1[012])-(0[1-9]|[12]\d|3[01])T([01]\d|2[0-3]):[0-5]\d:([0-5]\d|60)\.\d{3,}Z$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{2,249}$")
TIME_KEYS = ("created", "modified", "first_observed", "last_observed")

COMMON = {"type", "spec_version", "id"}
SDO = COMMON | {"created", "modified", "created_by_ref"}
# type -> (allowed keys, required keys)
TYPES = {
    "identity": (COMMON | {"created", "modified", "name", "identity_class", "description"},
                 COMMON | {"created", "modified", "name", "identity_class"}),
    "extension-definition": (SDO | {"name", "description", "schema", "version", "extension_types"},
                             SDO | {"name", "schema", "version", "extension_types"}),
    "software": (COMMON | {"name", "vendor", "version", "extensions"}, COMMON | {"name", "extensions"}),
    "url": (COMMON | {"value"}, COMMON | {"value"}),
    "infrastructure": (SDO | {"name", "description", "extensions"}, SDO | {"name", "extensions"}),
    "relationship": (SDO | {"relationship_type", "source_ref", "target_ref", "description"},
                     SDO | {"relationship_type", "source_ref", "target_ref"}),
    "observed-data": (SDO | {"first_observed", "last_observed", "number_observed", "object_refs", "extensions"},
                      SDO | {"first_observed", "last_observed", "number_observed", "object_refs", "extensions"}),
    "note": (SDO | {"abstract", "content", "object_refs", "confidence"}, SDO | {"abstract", "content", "object_refs"}),
}
PAYLOADS = {"software": {"mll_model"}, "infrastructure": {"mll_deployment"}, "observed-data": {"mll_profile", "mll_drift"}}
SCOS = ("software", "url")
# every property name the exporter writes, at any depth (STIX properties and mll payload keys)
PAYLOAD_KEYS = {
    "extension_type", "mll_model", "mll_profile", "mll_deployment", "mll_drift",
    "profile_id", "target_kind", "file_name", "host_class",
    "api_style", "name_source", "name_status", "url_path_dropped", "url_omitted_reason", "created_at", "updated_at",
    "timestamps_adjusted", "refinement_rounds", "producer", "plugin", "plugin_version", "core", "core_version",
    "fields", "field", "kind", "stix_confidence", "confidence_status", "mll_confidence", "sources", "value_json",
    "alternatives_json", "path_reduced", "guardrails", "discrepancy_count", "discrepancy_categories", "lineage",
    "parent_id", "parent_status", "children", "base_profile", "base_profile_status", "cycle", "drift_checks",
    "history_rows_ignored", "experimental_note", "auth_header_used", "keyless_only", "changes_json",
    "model_status_json"}
ALLOWED_KEYS = {k for allowed, _ in TYPES.values() for k in allowed} | PAYLOAD_KEYS | {"objects"}

# RFC 3986 §3 `URI`, ASCII only (revision M2); the tests hold an independent copy
_UNRESERVED = r"A-Za-z0-9\-._~"
_SUB = r"!$&'()*+,;="
_PCT = r"%[0-9A-Fa-f]{2}"
_PCHAR = rf"(?:[{_UNRESERVED}{_SUB}:@]|{_PCT})"
_H16 = r"[0-9A-Fa-f]{1,4}"
_DEC = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
_IPV4 = rf"{_DEC}\.{_DEC}\.{_DEC}\.{_DEC}"
_LS32 = rf"(?:{_H16}:{_H16}|{_IPV4})"
_IPV6 = "(?:" + "|".join([
    rf"(?:{_H16}:){{6}}{_LS32}", rf"::(?:{_H16}:){{5}}{_LS32}", rf"(?:{_H16})?::(?:{_H16}:){{4}}{_LS32}",
    rf"(?:(?:{_H16}:){{0,1}}{_H16})?::(?:{_H16}:){{3}}{_LS32}", rf"(?:(?:{_H16}:){{0,2}}{_H16})?::(?:{_H16}:){{2}}{_LS32}",
    rf"(?:(?:{_H16}:){{0,3}}{_H16})?::{_H16}:{_LS32}", rf"(?:(?:{_H16}:){{0,4}}{_H16})?::{_LS32}",
    rf"(?:(?:{_H16}:){{0,5}}{_H16})?::{_H16}", rf"(?:(?:{_H16}:){{0,6}}{_H16})?::"]) + ")"
_HOST = rf"(?:\[(?:{_IPV6}|v[0-9A-Fa-f]+\.[{_UNRESERVED}{_SUB}:]+)\]|(?:[{_UNRESERVED}{_SUB}]|{_PCT})*)"
_AUTHORITY = rf"(?:(?:[{_UNRESERVED}{_SUB}:]|{_PCT})*@)?{_HOST}(?::[0-9]*)?"
_HIER = rf"(?://{_AUTHORITY}(?:/{_PCHAR}*)*|/(?:{_PCHAR}+(?:/{_PCHAR}*)*)?|{_PCHAR}+(?:/{_PCHAR}*)*|)"
URI_RE = re.compile(rf"[A-Za-z][A-Za-z0-9+\-.]*:{_HIER}(?:\?(?:{_PCHAR}|[/?])*)?(?:#(?:{_PCHAR}|[/?])*)?")
# what mll writes: scheme://host[:port]/path, no user info, query or fragment
MLL_URL_RE = re.compile(r"^[a-z][a-z0-9+.-]*://[^/@?#]+(/[^?#]*)?$")


def is_uri(value) -> bool:
    return isinstance(value, str) and value.isascii() and URI_RE.fullmatch(value) is not None


def _ts(value):
    if not isinstance(value, str) or not TS_RE.match(value):
        return None
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return None


def _no_null_or_empty(where: str, value, errors: list[str]) -> None:
    """STIX §2.3/§2.12 (m3): no null, no empty list and no empty dict, anywhere."""
    if value is None:
        errors.append(f"{where} is null")
    elif isinstance(value, dict):
        if not value:
            errors.append(f"{where} is an empty dictionary")
        for k, v in value.items():
            _no_null_or_empty(f"{where}.{k}", v, errors)
    elif isinstance(value, list):
        if not value:
            errors.append(f"{where} is an empty list")
        for i, v in enumerate(value):
            _no_null_or_empty(f"{where}[{i}]", v, errors)
    elif isinstance(value, float) and value != value:
        errors.append(f"{where} is NaN")


def _payload_names(where: str, value, errors: list[str]) -> None:
    """§7.3.2, m3: every key inside an mll payload is `^[a-z][a-z0-9_]{2,249}$`, never `_hex`/`_bin`."""
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str) or not NAME_RE.match(k) or k.endswith(("_hex", "_bin")):
                errors.append(f"{where}: property name {k!r} is not a STIX extension property name")
            elif k not in PAYLOAD_KEYS:
                errors.append(f"{where}: property name {k!r} is never written by the exporter")
            _payload_names(f"{where}.{k}", v, errors)
    elif isinstance(value, list):
        for i, v in enumerate(value):
            _payload_names(f"{where}[{i}]", v, errors)


def _refs(where: str, obj: dict, known: set, errors: list[str]) -> None:
    for k, v in obj.items():
        if k.endswith("_ref"):
            if v not in known:
                errors.append(f"{where}.{k} {v!r} does not resolve inside the bundle")
        elif k.endswith("_refs"):
            for r in v if isinstance(v, list) else [v]:
                if r not in known:
                    errors.append(f"{where}.{k} {r!r} does not resolve inside the bundle")


def _object(where: str, o, types: dict, errors: list[str]) -> None:
    if not isinstance(o, dict):
        errors.append(f"{where} is not an object")
        return
    typ = o.get("type")
    if typ not in TYPES:
        errors.append(f"{where}.type {typ!r} is not a type the exporter writes")
        return
    allowed, required = TYPES[typ]
    extra = sorted(set(o) - allowed)
    if extra:
        errors.append(f"{where} ({typ}) has keys the exporter never writes: {', '.join(extra)}")
    missing = sorted(required - set(o))
    if missing:
        errors.append(f"{where} ({typ}) misses required {', '.join(missing)}")
    if o.get("spec_version") != "2.1":
        errors.append(f"{where}.spec_version is not 2.1")
    m = ID_RE.match(str(o.get("id")))
    if not m or m.group(1) != typ:
        errors.append(f"{where}.id {o.get('id')!r} is not {typ}--<uuid>")
    elif o["id"] != ids.EXTENSION_ID and m.group(2)[14] != "5":
        errors.append(f"{where}.id is not a UUIDv5")
    for k in TIME_KEYS:
        if k in o and _ts(o[k]) is None:
            errors.append(f"{where}.{k} {o[k]!r} is not a STIX timestamp (UTC, at least milliseconds)")
    c, md = _ts(o.get("created")), _ts(o.get("modified"))
    if c and md and md < c:
        errors.append(f"{where}: modified is before created")
    f, la = _ts(o.get("first_observed")), _ts(o.get("last_observed"))
    if f and la and la < f:
        errors.append(f"{where}: last_observed is before first_observed")
    for k in ("name", "description", "value", "abstract", "content", "vendor", "version", "schema"):
        if k in o and not isinstance(o[k], str):
            errors.append(f"{where}.{k} is not a string")
    if "confidence" in o and (type(o["confidence"]) is not int or not 0 <= o["confidence"] <= 100):
        errors.append(f"{where}.confidence is not an integer 0-100")
    if typ == "url" and not (is_uri(o.get("value")) and MLL_URL_RE.match(o["value"])):
        errors.append(f"{where}.value is not an RFC 3986 URI of the form scheme://host[:port]/path")
    if typ == "observed-data":
        if o.get("number_observed") != 1:
            errors.append(f"{where}.number_observed is not 1")
        refs = o.get("object_refs") if isinstance(o.get("object_refs"), list) else []
        if not any(types.get(r) in SCOS for r in refs) or any(types.get(r) not in SCOS for r in refs):
            errors.append(f"{where}.object_refs must name SCOs only, at least one")
    if typ == "relationship":
        rt, s, t = o.get("relationship_type"), types.get(o.get("source_ref")), types.get(o.get("target_ref"))
        if rt == "derived-from":
            if s is None or s != t:
                errors.append(f"{where}: derived-from joins objects of different types")
        elif rt == "consists-of":
            if s != "infrastructure" or t not in SCOS:
                errors.append(f"{where}: consists-of must go from infrastructure to an SCO")
        else:
            errors.append(f"{where}.relationship_type {rt!r} is not one the exporter writes")
    if "extensions" in o:
        exts = o["extensions"]
        if not isinstance(exts, dict) or set(exts) != {ids.EXTENSION_ID}:
            errors.append(f"{where}.extensions must hold exactly mll's extension definition")
        else:
            e = exts[ids.EXTENSION_ID]
            if types.get(ids.EXTENSION_ID) != "extension-definition":
                errors.append(f"{where}.extensions names {ids.EXTENSION_ID}, which is not an object in the bundle")
            if not isinstance(e, dict) or e.get("extension_type") != "property-extension" or len(e) != 2 \
                    or not (set(e) - {"extension_type"}) <= PAYLOADS.get(typ, set()):
                errors.append(f"{where}.extensions: a property extension with one mll payload for {typ}")
            else:
                _payload_names(f"{where}.extensions", e, errors)


def structure(bundle) -> list[str]:
    """Problems with the bundle's structure; [] when it passes."""
    errors: list[str] = []
    if not isinstance(bundle, dict) or set(bundle) != {"type", "id", "objects"}:
        return ["the bundle must be exactly {type, id, objects}"]
    if bundle["type"] != "bundle":
        errors.append("type is not bundle")
    m = ID_RE.match(str(bundle["id"]))
    if not m or m.group(1) != "bundle" or m.group(2)[14] != "5":
        errors.append("id is not bundle--<uuid5>")
    objects = bundle["objects"]
    if not isinstance(objects, list) or not objects:
        return errors + ["objects must be a non-empty list"]
    _no_null_or_empty("bundle", bundle, errors)
    types: dict = {}
    for i, o in enumerate(objects):
        if isinstance(o, dict):
            if o.get("id") in types:
                errors.append(f"objects[{i}].id {o.get('id')!r} appears twice")
            types[o.get("id")] = o.get("type")
    for i, o in enumerate(objects):
        _object(f"objects[{i}]", o, types, errors)
        if isinstance(o, dict):
            _refs(f"objects[{i}]", o, set(types), errors)
    return errors
