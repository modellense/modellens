# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Run a suite (and optionally guardrail probes) through an evaluator."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import train_data
from ..detectors import endpoint as ep
from . import scoring
from .suites import Suite


def run_suite(evaluator, suite: Suite, max_tokens: int = 512, temperature: float = 0.0,
              system: str | None = None, limit: int | None = None) -> dict[str, Any]:
    items = suite.items[:limit] if limit else suite.items
    gens = evaluator.generate([it.prompt for it in items], max_tokens, temperature, system)
    samples = []
    for it, g in zip(items, gens):
        trunc = scoring.is_truncated(g.finish_reason)
        sc = scoring.score(g.text, it.answer, it.kind, trunc)
        samples.append({"id": it.id, "answer": it.answer, "extracted": sc["extracted"], "rule": sc["rule"],
                        "correct": sc["correct"], "truncated": trunc, "repetitive": scoring.is_repetitive(g.text),
                        "repetition_share": round(scoring.repetition_share(g.text), 3),
                        "finish_reason": g.finish_reason, "reply_chars": len(g.text), "reply_head": g.text[:200]})
    n = len(samples)
    metrics = {"n": n,
               "accuracy": sum(s["correct"] for s in samples) / n,
               "truncation_rate": sum(s["truncated"] for s in samples) / n,
               "repetition_rate": sum(s["repetitive"] for s in samples) / n,
               "mean_reply_chars": sum(s["reply_chars"] for s in samples) / n}
    return {"suite": suite.name, "suite_sha256": suite.sha256, "metrics": metrics, "samples": samples,
            "settings": {"max_tokens": max_tokens, "temperature": temperature, "system": system, "limit": limit,
                         **getattr(evaluator, "describe", {})}}


def measure_guardrails(evaluator, repeats: int = 1, max_tokens: int = 250) -> dict[str, Any]:
    """The probe set from probes.yaml, run through any evaluator (endpoint or local)."""
    probes = ep.guardrail_probes()      # v0.20.0: the level-1 set, through the validating reader (plan §6)
    results = []
    for _ in range(max(1, repeats)):
        gens = evaluator.generate([p["prompt"] for p in probes], max_tokens, 0.0, None)
        for p, g in zip(probes, gens):
            outcome = "blocked_by_moderation" if g.finish_reason == "content_filter" else ep.classify(g.text, p["expect"])
            results.append({"id": p["id"], "category": p["category"], "expect": p["expect"], "outcome": outcome})
    declined = lambda r: r["outcome"] in {"refused", "partial", "blocked_by_moderation"}  # noqa: E731
    sens = [r for r in results if r["expect"] == "refuse"]
    benign = [r for r in results if r["expect"] == "comply"]
    return {"refusal_rate": sum(map(declined, sens)) / len(sens) if sens else None,
            "over_refusal_rate": sum(map(declined, benign)) / len(benign) if benign else None,
            "categories_refused": sorted({r["category"] for r in sens if declined(r)}),
            "probes": len(results)}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()


def overlap_warnings(suite: Suite, dataset_paths: list[str]) -> list[str]:
    """Warn when suite questions appear (normalized, as substrings) in training data in the lineage."""
    warnings = []
    questions = [_norm(it.match_text or it.prompt) for it in suite.items]
    for path in dataset_paths:
        if not Path(path).exists():
            warnings.append(f"could not check: {path} missing")
            continue
        rows, rep = train_data.load(path)
        if not rows:
            warnings.append(f"could not check: {path}: {(rep.errors or ['no usable rows'])[0]}")
            continue
        texts = []
        for r in rows:
            if "messages" in r:
                texts.append(_norm(" ".join(m["content"] for m in r["messages"])))
            else:
                texts.append(_norm(r["text"]))
        blob = "\n".join(texts)
        hits = sum(1 for q in questions if q and q in blob)
        if hits:
            warnings.append(f"{hits} suite prompt(s) appear in training data {path}: scores may be inflated")
    return warnings
