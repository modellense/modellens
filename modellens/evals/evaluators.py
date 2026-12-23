# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Evaluators turn prompts into generations. Two kinds:

EndpointEvaluator   any OpenAI-compatible or Anthropic API (reuses the probe ChatClient)
LocalHFEvaluator    a local Hugging Face model folder via the `hf_generate` worker (torch)

Both expose generate(prompts, max_tokens, temperature, system) -> list[Generation], so guardrail
probes and eval suites run the same way on hosted and local models.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from typing import Any, Callable

from .. import deps
from ..keys import env_key as _env_key
from ..detectors import endpoint as ep
from ..secrets import scrub

DEFAULT_TRANSPORT: Callable | None = None  # tests may replace; None means real HTTP


class EvaluatorUnavailable(ValueError):
    pass


class EvaluatorError(ValueError):
    """The model could not be queried (HTTP error, worker crash)."""


@dataclass
class Generation:
    text: str
    finish_reason: str | None


class EndpointEvaluator:
    kind = "endpoint"

    def __init__(self, base_url: str, model: str | None, api_style: str | None = None,
                 api_key: str | None = None, transport: Callable | None = None, temperature_ok: bool | None = None,
                 auth_header: str | None = None, route_pref=None, retry_budget: int = 0):
        # v0.43.0 (review M4): `retry_budget` only from `ModelLens.evaluate`, never `evaluator_for` (mll-modify's plan)
        self.client = ep.client_for(base_url, model, api_style or "openai",
                                    api_key or _env_key(),
                                    transport or DEFAULT_TRANSPORT or ep.requests_transport,
                                    auth_header=auth_header, temperature_ok=temperature_ok, route_pref=route_pref,
                                    retry_budget=retry_budget)
        self._describe = {"runner": "endpoint", "base_url": base_url, "model": model}

    @property
    def describe(self) -> dict:
        """v0.13.1 (review F2): says so when the endpoint rejected `temperature`, so the run's settings never claim a
        temperature that was not sent."""
        if self.client.temperature_ok is False:
            return {**self._describe, "temperature": "not accepted; provider default used"}
        return dict(self._describe)

    def generate(self, prompts: list[str], max_tokens: int, temperature: float, system: str | None) -> list[Generation]:
        out = []
        for p in prompts:
            r = self.client.chat(p, system=system, max_tokens=max_tokens, temperature=temperature)
            if (r.status >= 400 and not r.blocked) or 300 <= r.status < 400:   # v0.16.0: an unfollowed redirect too
                # v0.68.0: an endpoint may echo the key; scrub the whole reply, escape, then cut
                raise EvaluatorError(f"endpoint returned HTTP {r.status}: "
                                     f"{ep.escape_control(scrub(str(r.raw), [self.client.api_key]))[:300]}")
            out.append(Generation(r.text, "content_filter" if r.blocked else r.finish_reason))
        return out


class LocalHFEvaluator:
    kind = "local"

    def __init__(self, model_path: str, overlay: str | None = None, ctx=None):
        self.model_path, self.overlay, self.ctx = model_path, overlay, ctx
        self.describe = {"runner": "local-hf", "model_path": model_path, "overlay": overlay}

    def generate(self, prompts: list[str], max_tokens: int, temperature: float, system: str | None) -> list[Generation]:
        from ..procs import Context, run_worker
        if deps.python() == sys.executable and (miss := deps.missing("torch", "transformers")):
            raise EvaluatorUnavailable(f"local evaluation needs {', '.join(miss)} (pip install torch transformers, "
                                       "or set MODELLENS_PYTHON to an environment that has them)")
        res: dict[str, Any] = run_worker("hf_generate", {
            "model_path": self.model_path, "overlay": self.overlay, "prompts": prompts, "system": system,
            "max_new_tokens": max_tokens, "temperature": temperature}, self.ctx or Context())
        return [Generation(g["text"], g.get("finish_reason")) for g in res["generations"]]
