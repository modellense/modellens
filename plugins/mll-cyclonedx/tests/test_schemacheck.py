# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The test-only draft-07 subset validator (plan v0.24.0 revision O2): known-good and known-bad documents, and a loud
failure on any keyword it does not implement."""
from __future__ import annotations

import json

import pytest

import schemacheck as sc

GOOD = {
    "bomFormat": "CycloneDX", "specVersion": "1.7", "version": 1,
    "serialNumber": "urn:uuid:3e671687-395b-41f5-a30f-a58921a69b79",
    "metadata": {"timestamp": "2026-11-20T12:30:00Z",
                 "tools": {"components": [{"type": "application", "name": "t", "version": "1"}]},
                 "component": {"type": "machine-learning-model", "bom-ref": "a", "name": "m",
                               "properties": [{"name": "p", "value": "v"}]}},
    "components": [{"type": "machine-learning-model", "bom-ref": "b", "name": "n"}],
    "dependencies": [{"ref": "a", "dependsOn": ["b"]}, {"ref": "b", "dependsOn": []}],
}


def bad(fn):
    d = json.loads(json.dumps(GOOD))
    fn(d)
    return sc.validate(d)


def test_known_good_document_passes():
    assert sc.validate(GOOD) == []


@pytest.mark.parametrize("fn,needle", [
    (lambda d: d["metadata"]["component"].pop("name"), "missing required 'name'"),
    (lambda d: d["metadata"]["component"].update(colour="red"), "additional property 'colour'"),
    (lambda d: d.update(serialNumber="urn:uuid:XYZ"), "does not match"),
    (lambda d: d["metadata"]["component"].update(type="robot"), "not in enum"),
    (lambda d: d["metadata"]["component"]["properties"].append({"name": "x", "value": 3}), "expected type string"),
    (lambda d: d.update(bomFormat="SPDX"), "not in enum"),
    (lambda d: d.update(version="1"), "expected type integer"),
    (lambda d: d["metadata"].update(timestamp="20 November"), "valid date-time"),
    (lambda d: d["dependencies"][0].update(dependsOn=["b", "b"]), "not unique"),
    (lambda d: d.pop("specVersion"), "missing required 'specVersion'"),
])
def test_known_bad_documents_fail(fn, needle):
    errors = bad(fn)
    assert any(needle in e for e in errors), errors


def test_unimplemented_keyword_fails_loudly(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps({"type": "object", "dependentRequired": {"a": ["b"]}}))
    with pytest.raises(sc.Unimplemented, match="dependentRequired"):
        sc.Validator(tmp_path, "s.json").errors({"a": 1})


def test_unimplemented_format_fails_loudly(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps({"type": "string", "format": "hostname"}))
    with pytest.raises(sc.Unimplemented, match="hostname"):
        sc.Validator(tmp_path, "s.json").errors("x")


def test_refs_into_sibling_files_resolve(tmp_path):
    (tmp_path / "a.json").write_text(json.dumps({"$ref": "b.json#/definitions/n"}))
    (tmp_path / "b.json").write_text(json.dumps({"definitions": {"n": {"type": "integer", "minimum": 2}}}))
    v = sc.Validator(tmp_path, "a.json")
    assert v.errors(3) == [] and v.errors(1) and v.errors("x")


def test_oneof_anyof_not_if_then_else(tmp_path):
    schema = {"oneOf": [{"type": "integer"}, {"type": "string"}], "not": {"const": "no"},
              "if": {"type": "string"}, "then": {"minLength": 2}, "else": {"maximum": 5}}
    (tmp_path / "s.json").write_text(json.dumps(schema))
    v = sc.Validator(tmp_path, "s.json")
    assert v.errors("ok") == [] and v.errors(3) == []
    assert v.errors("no") and v.errors("x") and v.errors(9) and v.errors(1.5)
