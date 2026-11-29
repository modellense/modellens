# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A standard-library validator for the JSON Schema draft 2020-12 subset the staged OASIS STIX 2.1 schemas and mll's
extension schema use (plan v0.25.0 §4, revision B1). Test code only; not shipped, no dependency. A copy of
mll-cyclonedx's draft-07 subset validator (that one is not changed), extended:

- keywords `contains`, `minProperties`, `propertyNames`; `definitions` and `$defs` are JSON-pointer containers;
- `$ref` resolved relative to the referring file's path (`../common/core.json`, `#/definitions/x`); `$id` URLs are
  never fetched (a `$ref` with a scheme raises Unimplemented);
- a `$ref` to an object schema that was not staged (`../sdos/attack-pattern.json`) resolves to a stub that only checks
  `type` equals the file's type name, so `bundle.json`'s `oneOf` counts stay exact for the types mll emits (PROVENANCE);
- formats: `email` and `idn-hostname` loosely, `uri` strictly (RFC 3986 `URI`, ASCII only).

Any other keyword or format met on a path the document visits raises Unimplemented: the validator never passes
silently.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

STAGED = Path(__file__).parent / "schema" / "schemas"
ANNOTATIONS = frozenset({"$schema", "$id", "$comment", "title", "description", "examples", "default", "deprecated",
                         "definitions", "$defs", "readOnly", "writeOnly"})
IMPLEMENTED = frozenset({"type", "enum", "const", "required", "properties", "additionalProperties",
                         "patternProperties", "items", "minItems", "maxItems", "uniqueItems", "pattern", "minLength",
                         "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "oneOf", "anyOf",
                         "allOf", "not", "if", "then", "else", "$ref", "format", "contains", "minProperties",
                         "propertyNames"})
FORMATS_CHECKED = ("email", "idn-hostname", "uri")
STUB_DIRS = ("sdos", "sros", "observables")
TYPE_FILES = {"bundle": "common/bundle.json", "extension-definition": "common/extension-definition.json",
              "identity": "sdos/identity.json", "infrastructure": "sdos/infrastructure.json", "note": "sdos/note.json",
              "observed-data": "sdos/observed-data.json", "grouping": "sdos/grouping.json",
              "relationship": "sros/relationship.json", "software": "observables/software.json",
              "url": "observables/url.json", "file": "observables/file.json"}

# RFC 3986 §3 `URI = scheme ":" hier-part [ "?" query ] [ "#" fragment ]`, ASCII only (an independent copy of the
# exporter's rule: tests must not take the regex they check from the code they check)
_UNRESERVED = r"A-Za-z0-9\-._~"
_SUB = r"!$&'()*+,;="
_PCT = r"%[0-9A-Fa-f]{2}"
_PCHAR = rf"(?:[{_UNRESERVED}{_SUB}:@]|{_PCT})"
_H16 = r"[0-9A-Fa-f]{1,4}"
_DEC = r"(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
_IPV4 = rf"{_DEC}\.{_DEC}\.{_DEC}\.{_DEC}"
_LS32 = rf"(?:{_H16}:{_H16}|{_IPV4})"
_IPV6 = ("(?:" + "|".join([
    rf"(?:{_H16}:){{6}}{_LS32}", rf"::(?:{_H16}:){{5}}{_LS32}", rf"(?:{_H16})?::(?:{_H16}:){{4}}{_LS32}",
    rf"(?:(?:{_H16}:){{0,1}}{_H16})?::(?:{_H16}:){{3}}{_LS32}", rf"(?:(?:{_H16}:){{0,2}}{_H16})?::(?:{_H16}:){{2}}{_LS32}",
    rf"(?:(?:{_H16}:){{0,3}}{_H16})?::{_H16}:{_LS32}", rf"(?:(?:{_H16}:){{0,4}}{_H16})?::{_LS32}",
    rf"(?:(?:{_H16}:){{0,5}}{_H16})?::{_H16}", rf"(?:(?:{_H16}:){{0,6}}{_H16})?::"]) + ")")
_IPFUTURE = rf"v[0-9A-Fa-f]+\.[{_UNRESERVED}{_SUB}:]+"
_HOST = rf"(?:\[(?:{_IPV6}|{_IPFUTURE})\]|(?:[{_UNRESERVED}{_SUB}]|{_PCT})*)"
_AUTHORITY = rf"(?:(?:[{_UNRESERVED}{_SUB}:]|{_PCT})*@)?{_HOST}(?::[0-9]*)?"
_HIER = (rf"(?://{_AUTHORITY}(?:/{_PCHAR}*)*|/(?:{_PCHAR}+(?:/{_PCHAR}*)*)?|{_PCHAR}+(?:/{_PCHAR}*)*|)")
URI_RE = re.compile(rf"[A-Za-z][A-Za-z0-9+\-.]*:{_HIER}(?:\?(?:{_PCHAR}|[/?])*)?(?:#(?:{_PCHAR}|[/?])*)?")


class Unimplemented(Exception):
    """The schema uses a keyword (or format) this validator does not implement, on a visited path."""


class Validator:
    def __init__(self, staged: Path = STAGED, extra_annotations: frozenset = frozenset()):
        self.dir = Path(staged).resolve()
        self.docs: dict[Path, dict] = {}
        self.stubbed: set[str] = set()
        self.formats_seen: set[str] = set()
        self.keywords_seen: set[str] = set()
        self.annotations = ANNOTATIONS | frozenset(extra_annotations)

    # ---- documents and references
    def _doc(self, path: Path):
        path = path.resolve()
        if path not in self.docs:
            if not path.exists():
                rel = path.relative_to(self.dir) if path.is_relative_to(self.dir) else None
                if rel is None or len(rel.parts) != 2 or rel.parts[0] not in STUB_DIRS:
                    raise FileNotFoundError(f"$ref to a schema that is not staged: {path}")
                self.stubbed.add(rel.stem)
                self.docs[path] = {"required": ["type"], "properties": {"type": {"const": rel.stem}}}
            else:
                self.docs[path] = json.loads(path.read_text(encoding="utf-8"))
        return self.docs[path]

    def _resolve(self, ref: str, base: Path):
        if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", ref):
            raise Unimplemented(f"remote $ref {ref!r} is never fetched")
        file, _, pointer = ref.partition("#")
        path = (base.parent / file).resolve() if file else base
        node = self._doc(path)
        for part in [p for p in pointer.split("/") if p]:
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return node, path

    # ---- entry points
    def errors(self, doc, schema_file) -> list[str]:
        """`doc` against the schema in `schema_file` (a Path, or a path relative to the staged folder)."""
        path = Path(schema_file)
        path = path if path.is_absolute() else self.dir / path
        return self._check(doc, self._doc(path), "$", path.resolve())

    def object_errors(self, obj) -> list[str]:
        """One STIX object against its own type's schema."""
        return self.errors(obj, TYPE_FILES[obj["type"]])

    def bundle_errors(self, bundle) -> list[str]:
        return self.errors(bundle, TYPE_FILES["bundle"])

    # ---- the keywords
    def _check(self, value, schema, path: str, base: Path) -> list[str]:
        if schema is True:
            return []
        if schema is False:
            return [f"{path}: no value is allowed here"]
        unknown = set(schema) - IMPLEMENTED - self.annotations
        if unknown:
            raise Unimplemented(f"{path}: keyword(s) not implemented: {', '.join(sorted(unknown))}")
        self.keywords_seen |= set(schema) & IMPLEMENTED
        out: list[str] = []
        if "$ref" in schema:
            target, tbase = self._resolve(schema["$ref"], base)
            out += self._check(value, target, path, tbase)
        if "type" in schema and not self._type_ok(value, schema["type"]):
            return out + [f"{path}: expected type {schema['type']}, got {type(value).__name__}"]
        if "enum" in schema and not any(_same(value, e) for e in schema["enum"]):
            out.append(f"{path}: {value!r} not in enum")
        if "const" in schema and not _same(value, schema["const"]):
            out.append(f"{path}: {value!r} is not {schema['const']!r}")
        if isinstance(value, str):
            out += self._string(value, schema, path)
        if _is_number(value):
            out += self._number(value, schema, path)
        if isinstance(value, dict):
            out += self._object(value, schema, path, base)
        if isinstance(value, list):
            out += self._array(value, schema, path, base)
        for i, sub in enumerate(schema.get("allOf", [])):
            out += self._check(value, sub, f"{path}(allOf {i})", base)
        if "anyOf" in schema:
            if not any(not self._check(value, sub, path, base) for sub in schema["anyOf"]):
                out.append(f"{path}: matches none of anyOf")
        if "oneOf" in schema:
            n = sum(1 for sub in schema["oneOf"] if not self._check(value, sub, path, base))
            if n != 1:
                out.append(f"{path}: matches {n} of oneOf (exactly 1 required)")
        if "not" in schema and not self._check(value, schema["not"], path, base):
            out.append(f"{path}: matches a 'not' schema")
        if "if" in schema:
            if not self._check(value, schema["if"], path, base):
                if "then" in schema:
                    out += self._check(value, schema["then"], path, base)
            elif "else" in schema:
                out += self._check(value, schema["else"], path, base)
        return out

    @staticmethod
    def _type_ok(value, t) -> bool:
        if isinstance(t, list):
            return any(Validator._type_ok(value, x) for x in t)
        return {"object": isinstance(value, dict), "array": isinstance(value, list), "string": isinstance(value, str),
                "integer": isinstance(value, int) and not isinstance(value, bool),
                "number": _is_number(value), "boolean": isinstance(value, bool), "null": value is None}[t]

    def _string(self, value: str, schema, path: str) -> list[str]:
        out = []
        if "pattern" in schema and not re.search(schema["pattern"], value):
            out.append(f"{path}: {value!r} does not match {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            out.append(f"{path}: shorter than {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            out.append(f"{path}: longer than {schema['maxLength']}")
        if "format" in schema:
            fmt = schema["format"]
            self.formats_seen.add(fmt)
            if fmt not in FORMATS_CHECKED:
                raise Unimplemented(f"{path}: format {fmt!r} not implemented")
            if not format_ok(fmt, value):
                out.append(f"{path}: {value!r} is not a valid {fmt}")
        return out

    @staticmethod
    def _number(value, schema, path: str) -> list[str]:
        out = []
        if "minimum" in schema and value < schema["minimum"]:
            out.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            out.append(f"{path}: above maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            out.append(f"{path}: not above {schema['exclusiveMinimum']}")
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            out.append(f"{path}: not below {schema['exclusiveMaximum']}")
        return out

    def _object(self, value: dict, schema, path: str, base: Path) -> list[str]:
        out = [f"{path}: missing required {k!r}" for k in schema.get("required", []) if k not in value]
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            out.append(f"{path}: fewer than {schema['minProperties']} properties")
        if "propertyNames" in schema:
            for k in value:
                out += self._check(k, schema["propertyNames"], f"{path}<name {k!r}>", base)
        props = schema.get("properties", {})
        patterns = schema.get("patternProperties", {})
        for k, v in value.items():
            matched = False
            if k in props:
                matched = True
                out += self._check(v, props[k], f"{path}.{k}", base)
            for rx, sub in patterns.items():
                if re.search(rx, k):
                    matched = True
                    out += self._check(v, sub, f"{path}.{k}", base)
            if not matched and "additionalProperties" in schema:
                ap = schema["additionalProperties"]
                if ap is False:
                    out.append(f"{path}: additional property {k!r} not allowed")
                elif isinstance(ap, dict):
                    out += self._check(v, ap, f"{path}.{k}", base)
        return out

    def _array(self, value: list, schema, path: str, base: Path) -> list[str]:
        out = []
        if "minItems" in schema and len(value) < schema["minItems"]:
            out.append(f"{path}: fewer than {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append(f"{path}: more than {schema['maxItems']} items")
        if schema.get("uniqueItems"):
            seen = [json.dumps(v, sort_keys=True) for v in value]
            if len(seen) != len(set(seen)):
                out.append(f"{path}: items are not unique")
        items = schema.get("items")
        if isinstance(items, (dict, bool)):
            for i, v in enumerate(value):
                out += self._check(v, items, f"{path}[{i}]", base)
        elif isinstance(items, list):
            for i, (v, sub) in enumerate(zip(value, items)):
                out += self._check(v, sub, f"{path}[{i}]", base)
        if "contains" in schema and not any(not self._check(v, schema["contains"], path, base) for v in value):
            out.append(f"{path}: no item matches 'contains'")
        return out


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same(a, b) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    return a == b


def format_ok(fmt: str, value: str) -> bool:
    if fmt == "uri":
        return value.isascii() and URI_RE.fullmatch(value) is not None
    if fmt == "email":                                    # loose: one @, both sides non-empty, no whitespace
        return value.count("@") == 1 and all(value.split("@")) and not re.search(r"\s", value)
    return bool(value) and not re.search(r"[\s/@:]", value)      # idn-hostname, loose


def mll_schema_validator(schema_path: Path) -> "MllSchema":
    return MllSchema(schema_path)


class MllSchema:
    """mll's extension schema (draft 2020-12, shipped as package data): its root carries a `version` annotation."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.v = Validator(staged=self.path.parent, extra_annotations=frozenset({"version"}))

    def errors(self, extension_value) -> list[str]:
        return self.v.errors(extension_value, self.path)
