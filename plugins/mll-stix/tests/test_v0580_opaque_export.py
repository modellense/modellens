# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Core 0.58.0 (review 6): an opaque file profile from a real scan exports with no size or hash value
and no path beyond the last component; its `file.*` fields are named as present only. Made-up files only."""
import os

from test_stix import export, lens  # noqa: F401  (fixture)


def test_opaque_profile_exports_presence_only(lens, tmp_path):
    d = tmp_path / "secret-dir" / "models"
    d.mkdir(parents=True)
    (d / "face.bytenn").write_bytes(b"BM\x00\x04" + os.urandom(20 * 1024))
    (p,) = lens.scan(str(d))
    text = export(lens, p.id)
    assert p.get("file.sha256") not in text and "secret-dir" not in text and str(tmp_path) not in text
    for f in ("file.opaque", "file.size_bytes", "file.sha256", "file.entropy"):
        assert f in text, f
