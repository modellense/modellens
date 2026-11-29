# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The test-only draft 2020-12 subset validator (plan v0.25.0 §4, revisions B1, M2): known-good and known-bad objects,
the stub rule for unstaged object schemas, the strict RFC 3986 `uri` format, and a loud failure on anything it does
not implement."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pytest

import schemacheck as sc

SCHEMA = Path(__file__).parent / "schema"
IDENT = "identity--5d8e1fd9-2c0a-5c3e-9a1e-0b8f3d6a4c21"
SOFT = "software--0b9a6f4e-3c2d-5e1f-8a7b-6c5d4e3f2a10"


def test_staged_files_match_their_provenance_and_are_untouched():
    text = (SCHEMA / "PROVENANCE.md").read_text()
    rows = re.findall(r"\| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|", text)
    assert len(rows) == 43
    for name, size, sha in rows:
        data = (SCHEMA / name).read_bytes()
        assert len(data) == int(size) and hashlib.sha256(data).hexdigest() == sha, name
    assert "c4f8d589acf2bdb3783655c89e0ffb6e150006ae" in text


def test_known_good_objects_pass():
    v = sc.Validator()
    assert v.object_errors({"type": "software", "spec_version": "2.1", "id": SOFT, "name": "m"}) == []
    assert v.object_errors({"type": "identity", "spec_version": "2.1", "id": IDENT, "name": "ModelLens",
                            "identity_class": "system", "created": "2026-11-25T00:00:00.000Z",
                            "modified": "2026-11-25T00:00:00.000Z"}) == []
    assert v.object_errors({"type": "url", "spec_version": "2.1", "id": "url--0b9a6f4e-3c2d-5e1f-8a7b-6c5d4e3f2a10",
                            "value": "https://h.example:8443/v1"}) == []


@pytest.mark.parametrize("obj,needle", [
    ({"type": "software", "spec_version": "2.1", "id": SOFT}, "missing required 'name'"),
    ({"type": "software", "spec_version": "2.1", "id": "software--not-a-uuid", "name": "m"}, "does not match"),
    ({"type": "software", "spec_version": "2.1", "id": SOFT, "name": "m", "Bad-Key": 1}, "additional property"),
    ({"type": "software", "spec_version": "2.1", "id": SOFT, "name": "m", "languages": []}, "fewer than 1 items"),
    ({"type": "software", "spec_version": "2.1", "id": SOFT, "name": "m", "extensions": {}}, "fewer than 1 properties"),
    ({"type": "identity", "spec_version": "2.1", "id": IDENT, "name": "x", "created": "2026-11-25T00:00:00Z",
      "modified": "2026-11-25T00:00:00.000Z"}, "does not match"),
    ({"type": "identity", "spec_version": "2.1", "id": IDENT, "name": "x", "created": "2026-11-25T00:00:00.000Z",
      "modified": "2026-11-25T00:00:00.000Z", "confidence": 101}, "above maximum"),
])
def test_known_bad_objects_fail(obj, needle):
    errors = sc.Validator().object_errors(obj)
    assert any(needle in e for e in errors), errors


@pytest.mark.parametrize("value,ok", [
    ("https://h.example:8443/v1", True), ("https://h.example/", True), ("http://[2001:db8::1]:8080/v1", True),
    ("https://xn--bcher-kva.example/v1", True), ("https://h/a%20b", True),
    ("https://h/v1/‮", False), ("https://h/a b", False), ("https://h/a\\b", False), ("https://h/bücher", False),
    ("https://h/%zz", False), ("https://bücher.example/", False), ("https://h/\\u202e", False),
    ("not a uri", False), ("https://[::1/v1", False), ("https://h/v1\n", False)])
def test_uri_format_is_strict_rfc3986(value, ok):
    assert sc.format_ok("uri", value) is ok


def test_unstaged_object_schema_resolves_to_a_type_stub():
    v = sc.Validator()
    assert v.errors({"type": "malware"}, "sdos/malware.json") == []
    assert v.errors({"type": "tool"}, "sdos/malware.json")
    assert "malware" in v.stubbed


def test_unstaged_common_schema_is_an_error(tmp_path):
    (tmp_path / "common").mkdir()
    (tmp_path / "common" / "a.json").write_text(json.dumps({"$ref": "missing.json"}))
    with pytest.raises(FileNotFoundError):
        sc.Validator(tmp_path).errors(1, "common/a.json")


def test_remote_ref_is_never_fetched(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps({"$ref": "https://example.com/s.json"}))
    with pytest.raises(sc.Unimplemented, match="never fetched"):
        sc.Validator(tmp_path).errors(1, "s.json")


def test_unimplemented_keyword_and_format_fail_loudly(tmp_path):
    (tmp_path / "k.json").write_text(json.dumps({"type": "object", "dependentRequired": {"a": ["b"]}}))
    with pytest.raises(sc.Unimplemented, match="dependentRequired"):
        sc.Validator(tmp_path).errors({"a": 1}, "k.json")
    (tmp_path / "f.json").write_text(json.dumps({"type": "string", "format": "hostname"}))
    with pytest.raises(sc.Unimplemented, match="hostname"):
        sc.Validator(tmp_path).errors("x", "f.json")


def test_contains_min_properties_property_names(tmp_path):
    (tmp_path / "s.json").write_text(json.dumps({
        "type": "object", "minProperties": 1, "propertyNames": {"pattern": "^[a-z]+$"},
        "properties": {"l": {"type": "array", "contains": {"const": 2}}}}))
    v = sc.Validator(tmp_path)
    assert v.errors({"l": [1, 2]}, "s.json") == []
    assert v.errors({"l": [1]}, "s.json") and v.errors({}, "s.json") and v.errors({"B": 1}, "s.json")


def test_relative_refs_follow_the_referring_file(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "x.json").write_text(json.dumps({"$ref": "../b/y.json#/definitions/n"}))
    (tmp_path / "b" / "y.json").write_text(json.dumps({"definitions": {"n": {"$ref": "z.json"}}}))
    (tmp_path / "b" / "z.json").write_text(json.dumps({"type": "integer", "minimum": 2}))
    v = sc.Validator(tmp_path)
    assert v.errors(3, "a/x.json") == [] and v.errors(1, "a/x.json")
