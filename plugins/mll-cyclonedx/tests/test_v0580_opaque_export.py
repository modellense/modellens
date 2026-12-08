# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.58.0 (review 6): an opaque file profile from a real scan exports with its `file.*` fields
presence-only (`mll:plugin-field:`: the exporter's CORE_NAMESPACES lack `file`), no size or hash value, and no path
beyond the last component. Made-up files only."""
import json
import os

from test_cyclonedx import export, lens  # noqa: F401  (fixture)


def test_opaque_profile_exports_presence_only(lens, tmp_path):
    d = tmp_path / "secret-dir" / "models"
    d.mkdir(parents=True)
    (d / "face.bytenn").write_bytes(b"BM\x00\x04" + os.urandom(20 * 1024))
    (p,) = lens.scan(str(d))
    sha = p.get("file.sha256")
    text = export(lens, p.id)
    assert sha not in text and "secret-dir" not in text and str(tmp_path) not in text
    names = {pr["name"]: pr["value"] for pr in json.loads(text)["metadata"]["component"]["properties"]}
    for f in ("file.opaque", "file.size_bytes", "file.sha256", "file.entropy"):
        assert names.get(f"mll:plugin-field:{f}") == "present", f
