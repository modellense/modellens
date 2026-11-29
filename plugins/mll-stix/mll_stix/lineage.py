# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Lineage neighbours of a profile: one level in each direction, read-only. Copied from mll-cyclonedx 0.1.0
(its `lineage.py`, plan v0.24.0 §3.5, revision M10) as plan v0.25.0 §3.9 asks; plugins never import each
other, so the copy is pinned by tests/test_stix.py (S13).

Parent: the profile's `lineage.parent`. Children: `store.removal_children(pid)` filtered to `field == "lineage.parent"`
(a read-only query; `lineage.base_profile` children are not edges in 0.1.0). Neighbours are deduplicated by id; no
recursion, so a stored cycle cannot loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Lineage:
    parent_id: str | None = None
    parent_status: str | None = None          # None (in the catalogue), "removed", "cycle"
    neighbours: dict = field(default_factory=dict)   # id -> (profile, set of roles)
    base_profile: str | None = None
    base_profile_found: bool = False
    cycle: bool = False                       # the parent is also a child (A <-> B)

    @property
    def children(self) -> list[str]:
        return sorted(i for i, (_, roles) in self.neighbours.items() if "child" in roles)


def read(profile, store) -> Lineage:
    out = Lineage()
    pid = profile.id
    parent = profile.get("lineage.parent")
    if isinstance(parent, str) and parent:
        out.parent_id = parent
        if parent == pid:
            out.parent_status = "cycle"
        else:
            got = store.get(parent)
            if got is None:
                out.parent_status = "removed"
            else:
                out.neighbours[parent] = (got, {"parent"})
    for row in store.removal_children(pid):
        if row.get("field") != "lineage.parent" or row.get("id") == pid:
            continue
        cid = row["id"]
        if cid in out.neighbours:
            out.neighbours[cid][1].add("child")
            out.cycle = True
            continue
        got = store.get(cid)
        if got is not None:
            out.neighbours[cid] = (got, {"child"})
    base = profile.get("lineage.base_profile")
    if isinstance(base, str) and base:
        out.base_profile = base
        out.base_profile_found = base != pid and store.get(base) is not None
    return out
