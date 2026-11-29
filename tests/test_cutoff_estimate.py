# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.15.2: models that give no training cutoff (plan v0.15.2, tests 1-6)."""
from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from modellens import progress as pg
from modellens.detectors import endpoint as ep

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:1"
NO_DATE = "I don't have a precise cutoff date I can state with confidence, so I can't give you an exact answer."


class CutoffAPI:
    """Anthropic style. `first` answers the cutoff question, `estimate` the follow-up; None = an empty reply."""

    def __init__(self, first=NO_DATE, estimate="Early 2025", status=200):
        self.first, self.estimate, self.status = first, estimate, status
        self.bodies: list[dict] = []

    def __call__(self, method, url, headers, body):
        if method == "GET":
            return 200, {}, {"data": [{"id": "m"}], "has_more": False}
        self.bodies.append(copy.deepcopy(body))
        prompt = body["messages"][-1]["content"]
        if prompt == ep.load_probes()["cutoff_estimate"]:
            text = self.estimate
        elif "latest month and year" in prompt:
            if self.status != 200:
                return self.status, {}, {"error": {"message": "busy"}}
            text = self.first
        else:
            text = "ok"
        content = [{"type": "text", "text": text}] if text else []
        return 200, {}, {"model": "m", "content": content, "stop_reason": "end_turn",
                         "usage": {"input_tokens": 30, "output_tokens": 9}}

    def cutoff_bodies(self):
        est = ep.load_probes()["cutoff_estimate"]
        return [b for b in self.bodies if "latest month and year" in b["messages"][-1]["content"]
                or b["messages"][-1]["content"] == est]


def _cut(api, client=None):
    c = client or ep.ChatClient(BASE, "m", "anthropic", None, api)
    return ep.probe_cutoff(c), c


def _val(evs, f):
    x = [e for e in evs if e.field == f]
    return x[-1] if x else None


# ---------------------------------------------------------------- 1, 2, 3

def test_0152_1_estimate_after_no_date():
    api = CutoffAPI(estimate="I'd estimate early 2025, so: January 2025")
    ev, _ = _cut(api)
    cut = _val(ev, "training.knowledge_cutoff")
    assert cut.value == "January 2025" and cut.confidence == 0.3 and cut.source == "probe:cutoff_estimate"
    assert cut.note == "best estimate after giving no date (self-reported)"
    sr = _val(ev, "training.cutoff_self_report")
    assert sr.value == "gave no month and year; an estimate when asked" and sr.confidence == 0.8
    bodies = api.cutoff_bodies()
    assert len(bodies) == 2 and bodies[1]["max_tokens"] == 40
    assert bodies[1]["messages"][-1]["content"] == ep.load_probes()["cutoff_estimate"]


def test_0152_2_no_date_even_as_estimate():
    ev, _ = _cut(CutoffAPI(estimate="I really can't say."))
    assert _val(ev, "training.knowledge_cutoff") is None
    assert _val(ev, "training.cutoff_self_report").value == "gave no month and year, even when asked for an estimate"


def test_0152_3_a_date_first_time_is_unchanged():
    api = CutoffAPI(first="April 2024")
    ev, _ = _cut(api)
    assert _val(ev, "training.knowledge_cutoff").value == "April 2024"
    assert _val(ev, "training.knowledge_cutoff").confidence == 0.4
    assert _val(ev, "training.cutoff_self_report") is None and len(api.cutoff_bodies()) == 1


# ---------------------------------------------------------------- 4: nothing said, nothing asked

@pytest.mark.parametrize("api", [CutoffAPI(first=None), CutoffAPI(status=500), CutoffAPI(status=429)])
def test_0152_4_empty_or_failed_reply_gets_no_follow_up(api):
    ev, _ = _cut(api)
    assert len(api.cutoff_bodies()) == 1
    assert _val(ev, "training.cutoff_self_report") is None and _val(ev, "training.knowledge_cutoff") is None


# ---------------------------------------------------------------- 5: thinking-by-default models

def test_0152_5_follow_up_uses_the_learned_thinking_mode():
    class ThinkingCutoff(CutoffAPI):
        def __call__(self, method, url, headers, body):
            if method == "POST" and body.get("thinking") != {"type": "disabled"} and body["max_tokens"] > 1:
                self.bodies.append(copy.deepcopy(body))
                return 200, {}, {"model": "m", "content": [{"type": "thinking", "thinking": ""}],
                                 "stop_reason": "max_tokens"}
            return super().__call__(method, url, headers, body)
    api = ThinkingCutoff(estimate="Early 2025 — March 2025")
    ev, c = _cut(api)
    bodies = api.cutoff_bodies()
    assert len(bodies) == 3                                      # question, its thinking retry, the follow-up
    assert bodies[2]["thinking"] == {"type": "disabled"} and c.thinking_mode == "disabled"
    assert _val(ev, "training.knowledge_cutoff").value == "March 2025"


# ---------------------------------------------------------------- 6: plan line, refine

def test_0152_6_plan_line_and_refine(tmp_path, capsys):
    line = ep.plan_line("probe", ep.expected_requests(False))
    assert "cutoff 1 (+1 if no date is given)" in line
    from modellens.service import ModelLens
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    api = CutoffAPI(estimate="no idea")
    p, _ = lens.probe(BASE, "m", "anthropic", transport=api, guardrails=False)
    n = len(api.cutoff_bodies())
    assert n == 2 and p.get("training.cutoff_self_report").startswith("gave no month and year")
    lens.close()                    # 0.40.0: refine no longer re-asks anything (its half of this test is gone)


def test_0152_6_verbose_counts_the_follow_up(capsys):
    prog = pg.Progress(level="verbose")
    c = ep.ChatClient(BASE, "m", "anthropic", None, CutoffAPI(), progress=prog)
    ep.probe_cutoff(c)
    assert prog.requests == 2


# ---------------------------------------------------------------- work review fixes (F1, F2, F4)

@pytest.mark.parametrize("text,want", [
    ("October 2023", "October 2023"), ("Apr. 2024", "Apr. 2024"), ("Sept. 2024", "Sept. 2024"), ("Sep 2024", "Sep 2024"),
    ("May 2024", "May 2024"), ("**April 2024**", "April 2024"), ('"March 2025"', "March 2025"),
    ("2024-10", "2024-10"), ("2024-10-01", "2024-10"), ("Q3 2024", "2024"), ("mid-2024", "2024"),
    ("Early 2025", "2025"), ("Late 2024", "2024"), ("Since 2023", "2023"), ("Summer 2024", "2024"),
    ("Mayday 2024", "2024"), ("it may 2024 be", "2024"), ("around 2023-2024", "2023"),
    ("My cutoff is 2024-10. Models released in March 2025 are unknown.", "2024-10"),       # F1: leftmost wins
    ("Early 2025 — March 2025", "March 2025"),          # a month name beats a bare year anywhere
    ("Juni 2024", "2024"), ("I can't say.", None), ("", None), ("version 1999", None),
])
def test_0152_F2_parse_cutoff_table(text, want):
    assert ep.parse_cutoff(text) == want


