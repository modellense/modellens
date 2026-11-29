#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Build modellens/refdata/snapshot.json from a recorded models.dev body and creators.yaml (v0.31.0, plan §7, D5).

    uv run python scripts/refdata_snapshot.py tests/fixtures/fld/records/modelsdev-2026-11-26 [--check]

No network: reads `<record>/api.json.gz` (the owner-approved recorded reply) and `<record>/headers.txt` (its `date:`).
Only redistributable sources go in (creators.yaml, models.dev MIT); creator-provider rows only. `--check` compares the
result with the committed file and exits 1 when they differ.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from modellens.refdata import snapshot, sources, validate  # noqa: E402

OUT = ROOT / "modellens" / "refdata" / "snapshot.json"


def record_date(record: Path) -> str:
    for ln in (record / "headers.txt").read_text(encoding="utf-8").splitlines():
        if ln.lower().startswith("date:"):
            return parsedate_to_datetime(ln.split(":", 1)[1].strip()).isoformat(timespec="seconds")
    raise SystemExit(f"{record}/headers.txt has no date: line")


def make(record: Path) -> str:
    raw = gzip.decompress((record / "api.json.gz").read_bytes())
    body = json.loads(raw)
    at = record_date(record)
    by_name = {s.name: s for s in sources.builtin()}
    creators = validate.creators_rows(sources.read_creators_doc())
    md = validate.check_rows(validate.modelsdev_rows(body, validate.creator_keys(creators)), "models.dev")
    creators = validate.check_rows(creators, "creators")
    rel = record.resolve().relative_to(ROOT) if record.resolve().is_relative_to(ROOT) else record.name
    meta = {"generated_by": "scripts/refdata_snapshot.py", "record": str(rel),
            "record_sha256": hashlib.sha256(raw).hexdigest(), "record_date": at}
    parts = [(by_name["creators"], creators, None, None), (by_name["models.dev"], md, at, at[:10])]
    return snapshot.dumps(snapshot.build(parts, meta))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("record", type=Path)
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    text = make(a.record)
    if a.check:
        same = OUT.is_file() and OUT.read_text(encoding="utf-8") == text
        print("snapshot.json is current" if same else "snapshot.json differs from the record")
        return 0 if same else 1
    OUT.write_text(text, encoding="utf-8")
    doc = json.loads(text)
    print(f"wrote {OUT.relative_to(ROOT)}: {len(doc['models'])} models, {len(doc['aliases'])} aliases, "
          f"{len(doc['prices'])} prices")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
