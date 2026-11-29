# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""A standard-library validator for the JSON Schema draft-07 keywords the CycloneDX 1.7 schema uses (plan v0.24.0
revision O2). Test code only; not shipped, no dependency.

Implemented: type, enum, const, required, properties, additionalProperties, patternProperties, items (schema or
list), minItems, maxItems, uniqueItems, pattern, minLength, maxLength, minimum, maximum, exclusiveMinimum,
exclusiveMaximum, oneOf, anyOf, allOf, not, if/then/else, $ref (local `#/...` pointers and the sibling files in the
schema folder), format (see FORMATS). Annotations are ignored (ANNOTATIONS). Any other keyword met on a path the
document visits raises Unimplemented: the validator never passes silently.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

SCHEMA_DIR = Path(__file__).parent / "schema"
ANNOTATIONS = frozenset({"$schema", "$id", "$comment", "title", "description", "examples", "default", "deprecated",
                         "meta:enum", "definitions", "readOnly", "writeOnly"})
IMPLEMENTED = frozenset({"type", "enum", "const", "required", "properties", "additionalProperties",
                         "patternProperties", "items", "minItems", "maxItems", "uniqueItems", "pattern", "minLength",
                         "maxLength", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "oneOf", "anyOf",
                         "allOf", "not", "if", "then", "else", "$ref", "format"})
# formats: checked (date-time, date, a loose idn-email, iri-reference/uri: no whitespace or control characters)
FORMATS_CHECKED = ("date-time", "date", "idn-email", "iri-reference", "uri")
DATE_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}:\d{2}(\.\d+)?([Zz]|[+-]\d{2}:\d{2})$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Unimplemented(Exception):
    """The schema uses a keyword (or format) this validator does not implement, on a visited path."""


class Validator:
    def __init__(self, schema_dir: Path = SCHEMA_DIR, root: str = "bom-1.7.schema.json"):
        self.dir = Path(schema_dir)
        self.docs: dict[str, dict] = {}
        self.root_name = root
        self.root = self._doc(root)
        self.formats_seen: set[str] = set()
        self.keywords_seen: set[str] = set()

    def _doc(self, name: str) -> dict:
        if name not in self.docs:
            self.docs[name] = json.loads((self.dir / name).read_text(encoding="utf-8"))
        return self.docs[name]

    def _resolve(self, ref: str, base: str) -> tuple[dict, str]:
        file, _, pointer = ref.partition("#")
        name = file or base
        node = self._doc(name)
        for part in [p for p in pointer.split("/") if p]:
            part = part.replace("~1", "/").replace("~0", "~")
            node = node[part]
        return node, name

    def errors(self, doc) -> list[str]:
        return self._check(doc, self.root, "$", self.root_name)

    def _check(self, value, schema, path: str, base: str) -> list[str]:
        if schema is True:
            return []
        if schema is False:
            return [f"{path}: no value is allowed here"]
        unknown = set(schema) - IMPLEMENTED - ANNOTATIONS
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
            if not _format_ok(fmt, value):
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

    def _object(self, value: dict, schema, path: str, base: str) -> list[str]:
        out = [f"{path}: missing required {k!r}" for k in schema.get("required", []) if k not in value]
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

    def _array(self, value: list, schema, path: str, base: str) -> list[str]:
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
        if isinstance(items, dict) or isinstance(items, bool):
            for i, v in enumerate(value):
                out += self._check(v, items, f"{path}[{i}]", base)
        elif isinstance(items, list):
            for i, (v, sub) in enumerate(zip(value, items)):
                out += self._check(v, sub, f"{path}[{i}]", base)
        return out


def _is_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _same(a, b) -> bool:
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    return a == b


def _format_ok(fmt: str, value: str) -> bool:
    if fmt == "date-time":
        if not DATE_TIME_RE.match(value):
            return False
        try:
            datetime.fromisoformat(re.sub(r"[Zz]$", "+00:00", value).replace("t", "T"))
        except ValueError:
            return False
        return True
    if fmt == "date":
        try:
            return bool(DATE_RE.match(value)) and datetime.strptime(value, "%Y-%m-%d") is not None
        except ValueError:
            return False
    if fmt == "idn-email":
        return value.count("@") == 1 and all(value.split("@"))
    return not re.search(r"[\s\x00-\x1f\x7f]", value)      # iri-reference, uri (loose)


def validate(doc) -> list[str]:
    return Validator().errors(doc)
