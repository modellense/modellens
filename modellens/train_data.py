# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Training-data loading, validation and conversion (pure Python).

Accepted JSONL record shapes (auto-detected per file):
  chat         {"messages": [{"role": "system|user|assistant", "content": "..."}, ...]}
  prompt       {"prompt": "...", "completion": "..."}
  instruction  {"instruction": "...", "input": "...", "output": "..."}   (Alpaca)
  text         {"text": "..."}                                           (plain language modelling)
Everything is normalised to chat messages, except "text" which stays raw.
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROLES = {"system", "user", "assistant", "tool"}


@dataclass
class Report:
    path: str
    format: str | None = None
    examples: int = 0
    approx_tokens: int = 0
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.examples > 0 and not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "format": self.format, "examples": self.examples,
                "approx_tokens": self.approx_tokens, "ok": self.ok,
                "errors": self.errors[:20], "warnings": self.warnings[:20]}


def detect_format(rec: dict) -> str | None:
    if isinstance(rec.get("messages"), list):
        return "chat"
    if "prompt" in rec and "completion" in rec:
        return "prompt"
    if "instruction" in rec and "output" in rec:
        return "instruction"
    if isinstance(rec.get("text"), str):
        return "text"
    return None


def normalise(rec: dict, fmt: str) -> dict:
    """Return {"messages": [...]} or {"text": "..."}."""
    if fmt == "chat":
        return {"messages": [{"role": m["role"], "content": m["content"]} for m in rec["messages"]]}
    if fmt == "prompt":
        return {"messages": [{"role": "user", "content": rec["prompt"]},
                             {"role": "assistant", "content": rec["completion"]}]}
    if fmt == "instruction":
        user = rec["instruction"] + (f"\n\n{rec['input']}" if rec.get("input") else "")
        msgs = [{"role": "user", "content": user}, {"role": "assistant", "content": rec["output"]}]
        if rec.get("system"):
            msgs.insert(0, {"role": "system", "content": rec["system"]})
        return {"messages": msgs}
    return {"text": rec["text"]}


def _check(rec: dict, fmt: str, line: int, rep: Report) -> bool:
    if fmt == "chat":
        msgs = rec["messages"]
        if not msgs:
            rep.errors.append(f"line {line}: empty messages")
            return False
        for m in msgs:
            if not isinstance(m, dict) or m.get("role") not in ROLES or not isinstance(m.get("content"), str):
                rep.errors.append(f"line {line}: each message needs a role in {sorted(ROLES)} and string content")
                return False
        if msgs[-1]["role"] != "assistant":
            rep.errors.append(f"line {line}: last message must be from the assistant (it is what gets learned)")
            return False
        if not any(m["content"].strip() for m in msgs if m["role"] == "assistant"):
            rep.errors.append(f"line {line}: assistant reply is empty")
            return False
    elif fmt in ("prompt", "instruction"):
        target = rec.get("completion") if fmt == "prompt" else rec.get("output")
        if not isinstance(target, str) or not target.strip():
            rep.errors.append(f"line {line}: empty {'completion' if fmt == 'prompt' else 'output'}")
            return False
    elif not rec["text"].strip():
        rep.errors.append(f"line {line}: empty text")
        return False
    return True


def load(path: str | Path, max_errors: int = 50) -> tuple[list[dict], Report]:
    path = Path(path)
    rep = Report(path=str(path))
    if not path.exists():
        rep.errors.append("file not found")
        return [], rep
    rows: list[dict] = []
    seen: set[str] = set()
    dupes = 0
    with open(path, encoding="utf-8") as f:
        for i, raw in enumerate(f, 1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except json.JSONDecodeError as exc:
                rep.errors.append(f"line {i}: invalid JSON ({exc.msg})")
                if len(rep.errors) >= max_errors:
                    break
                continue
            fmt = detect_format(rec) if isinstance(rec, dict) else None
            if fmt is None:
                rep.errors.append(f"line {i}: unrecognised record (need messages, prompt/completion, "
                                  "instruction/output or text)")
                continue
            if rep.format is None:
                rep.format = fmt
            elif fmt != rep.format:
                rep.errors.append(f"line {i}: format '{fmt}' differs from the file's '{rep.format}'")
                continue
            if not _check(rec, fmt, i, rep):
                continue
            norm = normalise(rec, fmt)
            key = json.dumps(norm, sort_keys=True)
            if key in seen:
                dupes += 1
                continue
            seen.add(key)
            rows.append(norm)
            rep.approx_tokens += len(key) // 4
    rep.examples = len(rows)
    if dupes:
        rep.warnings.append(f"{dupes} duplicate example(s) dropped")
    if 0 < rep.examples < 10:
        rep.warnings.append("fewer than 10 examples: expect little effect")
    return rows, rep


def split(rows: list[dict], validation: float, seed: int = 0) -> tuple[list[dict], list[dict]]:
    if not validation or len(rows) < 10:
        return rows, []
    rows = rows[:]
    random.Random(seed).shuffle(rows)
    n_val = max(1, int(len(rows) * validation))
    return rows[n_val:], rows[:n_val]


def write_jsonl(rows: list[dict], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return path


def to_provider_chat(rows: list[dict]) -> list[dict]:
    """Provider fine-tuning APIs want chat records; wrap plain text as a continuation task."""
    out = []
    for r in rows:
        if "messages" in r:
            out.append(r)
        else:
            t = r["text"]
            cut = max(1, len(t) // 3)
            out.append({"messages": [{"role": "user", "content": t[:cut]},
                                     {"role": "assistant", "content": t[cut:]}]})
    return out
