# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The shipped snapshot (v0.31.0): creators.yaml plus models.dev's creator-provider rows (models,
their own aliases, creator prices; 0.54.0: input/output modalities) from a recorded body, with models.dev's MIT notice. Redistributable sources only:
`build` refuses any other. Written by `scripts/refdata_snapshot.py <record>` (no fetch); read when no refdata.sqlite
exists."""
from __future__ import annotations

import json

from .validate import RefRows, check_rows, norm, vendor_of

FORMAT = 1
MIT_TEXT = """MIT License

Copyright (c) 2025 models.dev

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


class NotRedistributable(Exception):
    """A source whose rows may not leave refdata.sqlite was given to the snapshot."""


def creator_only(rows: RefRows) -> RefRows:
    """The creator-provider part of a source's rows: models, their own aliases, prices sold by the ref_id's vendor."""
    return RefRows(models=list(rows.models), aliases=[a for a in rows.aliases if a.get("kind") != "seller"],
                   prices=[p for p in rows.prices if p["seller"] == vendor_of(p["ref_id"])], notes=list(rows.notes),
                   modalities=list(rows.modalities))


def build(parts: list[tuple], meta: dict) -> dict:
    """`parts`: [(RefSource, RefRows already validated, last_ok_at, retrieved date)]; `meta`: record facts. Refuses a
    source that is not redistributable."""
    doc = {"format": FORMAT, **meta, "notices": {"models.dev": MIT_TEXT}, "sources": [], "models": [], "aliases": [],
           "prices": [], "modalities": []}
    for s, rows, last_ok, day in parts:
        if s.redistributable is not True:
            raise NotRedistributable(f"source {s.name} is not redistributable: it cannot go into the snapshot")
        rows = check_rows(creator_only(rows), s.name)
        doc["sources"].append({"name": s.name, "licence": s.licence, "attribution": s.attribution,
                               "redistributable": True, "last_ok_at": last_ok})
        doc["models"] += [{"source": s.name, **m, "retrieved_at": day} for m in rows.models]
        doc["aliases"] += [{"source": s.name, "ref_id": a["ref_id"], "alias": a["alias"], "norm": norm(a["alias"]),
                            "kind": a["kind"]} for a in rows.aliases]
        doc["prices"] += [{"source": s.name, **p, "retrieved_at": p.get("retrieved_at") or day} for p in rows.prices]
        doc["modalities"] += [{"source": s.name, "ref_id": x["ref_id"], "side": x["side"], "kind": x["kind"]}
                              for x in rows.modalities]
    return doc


def dumps(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n"
