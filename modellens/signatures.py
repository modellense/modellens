# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Lookup helpers over signatures.yaml."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .schemas import Evidence

_PATH = Path(__file__).with_name("signatures.yaml")


@lru_cache(maxsize=1)
def load() -> dict[str, Any]:
    return yaml.safe_load(_PATH.read_text())


def family_for_model_type(model_type: str | None) -> tuple[str, str] | None:
    if not model_type:
        return None
    mt = model_type.lower()
    for fam, spec in load()["families"].items():
        if mt in [m.lower() for m in spec.get("model_types", [])]:
            return fam, spec["vendor"]
    return None


def families_in_text(text: str | None) -> list[tuple[str, str]]:
    """All families whose name patterns appear in text, in order of first match."""
    if not text:
        return []
    hits: list[tuple[int, str, str]] = []
    for fam, spec in load()["families"].items():
        for pat in spec.get("name_patterns", []):
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                hits.append((m.start(), fam, spec["vendor"]))
                break
    return [(f, v) for _, f, v in sorted(hits)]


def vocab_hint(vocab_size: int | None) -> list[tuple[str, str]]:
    if not vocab_size:
        return []
    out = []
    for fam, spec in load()["families"].items():
        label = (spec.get("vocab_sizes") or {}).get(int(vocab_size))
        if label:
            out.append((fam, label))
    return out


def arch_from_tensor_names(names: list[str]) -> str | None:
    joined = "\n".join(names[:4000])
    for rule in load()["tensor_patterns"]:
        if re.search(rule["pattern"], joined, re.MULTILINE):
            return rule["arch"]
    return None


def family_evidence(text: str | None, source: str, confidence: float) -> list[Evidence]:
    """Turn a free-text name into family/vendor evidence (first match wins)."""
    fams = families_in_text(text)
    if not fams:
        return []
    fam, vendor = fams[0]
    return [
        Evidence(field="identity.family", value=fam, confidence=confidence, source=source),
        Evidence(field="identity.vendor", value=vendor, confidence=confidence, source=source),
    ]


def version_from_name(name: str | None) -> str | None:
    """Best-effort version pull from ids like 'gpt-4o-2024-08-06' or 'Llama-3.1-8B'."""
    if not name:
        return None
    name = name[:256]      # v0.43.0: API-supplied ids can be megabytes; the search is quadratic on digits
    # dated snapshots first
    m = re.search(r"(\d{4}-\d{2}-\d{2}|20\d{6})", name)
    if m:
        return m.group(1)
    # family-number like llama-3.1 / qwen2.5 / gemma-3 / claude-sonnet-4-5. v0.43.0: a number followed by
    # `.digits` + a size unit is the start of a size, so `lfm-3-1.7b` is 3 (not 3.1) and `tinyllama-1.1b` has none
    m = re.search(r"[a-z](?:[\s\-_]?)(\d+(?:[.\-]\d+)?)(?!\d*(?:\.\d+)?[bmkBMK]\b)", name, re.IGNORECASE)
    if m:
        v = m.group(1)
        return v.replace("-", ".") if len(v) <= 5 else v
    return None


def size_from_name(name: str | None) -> str | None:
    if not name:
        return None
    m = re.search(r"(?<![\w.])(\d+(?:\.\d+)?x?\d*(?:\.\d+)?[bBmM])(?![a-zA-Z])", name[:256])
    return m.group(1).upper() if m else None
