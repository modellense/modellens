# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.56.0: `mll import aimap --json` reports `sha256` over the bytes it parsed and `--expect-sha256 HEX`
refuses (exit 2, nothing written) when the files changed since the dry run. Offline, temporary home."""
from __future__ import annotations

import hashlib
import json

import pytest

from test_v0490_aimap import home, mll, no_network, shapes, write          # noqa: F401 (fixtures)


def digest(*blobs: bytes) -> str:
    return hashlib.sha256(b"".join(hashlib.sha256(b).digest() for b in blobs)).hexdigest()


def test_g1_dry_run_reports_the_digest_of_the_parsed_bytes(tmp_path, home):    # noqa: F811
    a = write(tmp_path, "a.json", shapes()["page.json"])
    b = write(tmp_path, "b.jsonl", shapes()["lines.jsonl"])
    r = mll(tmp_path, "import", "aimap", "--dry-run", "--json", str(a), str(b))
    assert r.exit_code == 0, r.output
    doc = json.loads(r.output)
    assert doc["sha256"] == digest(a.read_bytes(), b.read_bytes())
    assert [f["sha256"] for f in doc["files"]] == [hashlib.sha256(x.read_bytes()).hexdigest() for x in (a, b)]


def test_g1_expect_matches_imports_as_a_plain_run(tmp_path, home):    # noqa: F811
    a = write(tmp_path, "a.json", shapes()["page.json"])
    want = json.loads(mll(tmp_path, "import", "aimap", "--dry-run", "--json", str(a)).output)["sha256"]
    r = mll(tmp_path, "import", "aimap", "--json", "--expect-sha256", want, str(a))
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["counts"]["new"] == 5


def test_g1_a_changed_file_exits_2_and_writes_nothing(tmp_path, home):    # noqa: F811
    a = write(tmp_path, "a.json", shapes()["page.json"])
    want = json.loads(mll(tmp_path, "import", "aimap", "--dry-run", "--json", str(a)).output)["sha256"]
    mll(tmp_path, "list")
    before = (tmp_path / "db.sqlite").read_bytes()
    write(tmp_path, "a.json", shapes()["array.json"])                     # same records, other bytes
    r = mll(tmp_path, "import", "aimap", "--expect-sha256", want, str(a))
    assert r.exit_code == 2 and "changed since the dry run" in r.output
    assert (tmp_path / "db.sqlite").read_bytes() == before


@pytest.mark.parametrize("bad", ["abc", "G" * 64, "A" * 64, "0" * 63])
def test_g1_a_malformed_digest_is_a_usage_error(tmp_path, home, bad):    # noqa: F811
    a = write(tmp_path, "a.json", shapes()["page.json"])
    assert mll(tmp_path, "import", "aimap", "--expect-sha256", bad, str(a)).exit_code == 2
