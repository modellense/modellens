# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Evaluation suites: JSONL files of {id, prompt, answer, kind}.

Also accepts GSM8K-style rows {question, answer: "... #### 42"}. Built-in suites live in
modellens/evals/data/ and are addressed by name (e.g. "arith-smoke").
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

DATA = Path(__file__).with_name("data")
KINDS = {"numeric", "exact", "contains", "choice"}


@dataclass(frozen=True)
class Item:
    id: str
    prompt: str
    answer: str
    kind: str = "numeric"
    match_text: str = ""  # the question as written, without added instructions (overlap guard)


@dataclass
class Suite:
    name: str
    path: str
    sha256: str
    items: list[Item]


def key(suite: "Suite") -> str:
    """Short, portable name for evidence fields: built-in name, or file stem + content hash."""
    if suite.name in builtin():
        return suite.name
    stem = re.sub(r"[^a-z0-9]+", "-", Path(suite.path).stem.lower()).strip("-") or "suite"
    return f"{stem}-{suite.sha256[:6]}"


def builtin() -> list[str]:
    return sorted(p.stem for p in DATA.glob("*.jsonl"))


def resolve(name_or_path: str) -> Path:
    p = DATA / f"{name_or_path}.jsonl"
    if p.exists():
        return p
    p = Path(name_or_path).expanduser()
    if p.exists():
        return p
    raise FileNotFoundError(f"suite {name_or_path!r} is neither built in ({', '.join(builtin())}) nor a file")


def load(name_or_path: str, limit: int | None = None) -> Suite:
    path = resolve(name_or_path)
    raw = path.read_bytes()
    items = []
    for i, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        if "question" in r and "prompt" not in r:  # GSM8K
            ans = str(r["answer"])
            m = re.search(r"####\s*(.+)$", ans.strip())
            items.append(Item(str(r.get("id", f"q{i}")), r["question"] + "\nGive the final answer after ####.",
                              (m.group(1) if m else ans).strip().replace(",", ""), "numeric", r["question"]))
            continue
        kind = r.get("kind", "numeric")
        if kind not in KINDS:
            raise ValueError(f"{path.name} line {i}: kind must be one of {sorted(KINDS)}")
        items.append(Item(str(r.get("id", f"q{i}")), r["prompt"], str(r["answer"]), kind,
                          r.get("question", r["prompt"])))
    if not items:
        raise ValueError(f"suite {path} is empty")
    seen: set[str] = set()
    for it in items:
        if it.id in seen:
            raise ValueError(f"suite {path.name}: duplicate item id {it.id!r} (ids pair child and parent answers)")
        seen.add(it.id)
    if limit:
        items = items[:limit]
    name = path.stem if path.parent == DATA else str(path)
    return Suite(name=name, path=str(path), sha256=hashlib.sha256(raw).hexdigest()[:16], items=items)
