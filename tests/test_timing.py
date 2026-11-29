# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.32.0 (plan v0.32.0 §1-5, acceptance 1-5): probe timing from the chat replies the probe already gets."""
from __future__ import annotations

import copy

import pytest

from modellens import timing
from modellens.detectors import endpoint as ep
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:9/v1"
M = "qwen2.5-0.5b-instruct"


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Timed(FakeAPI):
    """FakeAPI whose chat replies report `tokens(i)` output tokens and take `overhead + tokens/rate` seconds on `clock`."""

    def __init__(self, clock, tokens, overhead=0.5, rate=50.0, **kw):
        super().__init__(**kw)
        self.clock, self.tokens, self.overhead, self.rate, self.i = clock, tokens, overhead, rate, 0
        self.slow = 1.0

    def __call__(self, method, url, headers, body):
        st, h, d = super().__call__(method, url, headers, body)
        if method == "POST" and isinstance(d, dict) and "usage" in d:
            d = copy.deepcopy(d)
            n = self.tokens(self.i)
            self.i += 1
            d["usage"]["completion_tokens"] = n
            self.clock.t += (self.overhead + n / self.rate) * self.slow
        return st, h, d


def client(transport, clock):
    c = ep.ChatClient(URL, M, "openai", None, transport)
    c.clock = clock
    return c


# ---- acceptance 1: medians and the fit
def test_1_fit_recovers_overhead_and_rate():
    samples = [{"ms": 500 + n / 50 * 1000, "output_tokens": n, "note": None} for n in (20, 80, 200, 400)]
    s = timing.summarize(samples, "2026-11-27T00:00:00+00:00")
    assert s["n"] == 4 and s["fitted"] is True
    assert abs(s["overhead_ms"] - 500) <= 50
    assert abs(s["decode_tokens_per_s"] - 50) <= 5
    assert s["latency_ms_median"] == round((500 + 80 * 20 + 500 + 200 * 20) / 2)
    rates = sorted(n / ((500 + n * 20) / 1000) for n in (20, 80, 200, 400))
    assert s["e2e_tokens_per_s_median"] == round((rates[1] + rates[2]) / 2, 1)
    assert s["measured_at"] == "2026-11-27T00:00:00+00:00"


def test_1_theil_sen_shrugs_off_one_slow_reply():
    ns = (20, 60, 100, 150, 200, 300, 400)
    samples = [{"ms": 500 + n * 20 + (4000 if n == 150 else 0), "output_tokens": n} for n in ns]
    s = timing.summarize(samples, "d")
    assert abs(s["overhead_ms"] - 500) <= 50 and abs(s["decode_tokens_per_s"] - 50) <= 5


def test_1_capture_through_the_client_with_a_fake_clock():
    clock = Clock()
    sizes = [20, 80, 200, 400]
    api = Timed(clock, lambda i: sizes[i % 4])
    c = client(api, clock)
    for _ in range(4):
        c.chat("hello", max_tokens=500)
    assert [x["output_tokens"] for x in c.timings] == sizes
    s = timing.summarize(c.timings, "d")
    assert s["fitted"] and abs(s["overhead_ms"] - 500) <= 50 and abs(s["decode_tokens_per_s"] - 50) <= 5


# ---- acceptance 2: no fit, too few, and what is never counted
def test_2_one_length_gives_no_fit_with_reason():
    s = timing.summarize([{"ms": 1000 + i, "output_tokens": 100} for i in range(5)], "d")
    assert s["n"] == 5 and s["fitted"] is False and s["decode_tokens_per_s"] is None and s["overhead_ms"] is None
    assert "not estimated" in s["note"] and s["latency_ms_median"] is not None


def test_2_two_usable_replies_are_not_measured():
    s = timing.summarize([{"ms": 900, "output_tokens": 40}, {"ms": 1900, "output_tokens": 90},
                          {"ms": 300, "output_tokens": 3}], "d")
    assert s["n"] == 2 and s["note"] == "not measured: 2 usable replies"
    assert s["latency_ms_median"] is None and s["e2e_tokens_per_s_median"] is None and s["fitted"] is False


def test_2_non_positive_fit_is_not_estimated():
    # time falls with length: a negative slope (rate) is never reported
    s = timing.summarize([{"ms": 3000 - n, "output_tokens": n} for n in (20, 50, 100, 200)], "d")
    assert s["fitted"] is False and "not estimated" in s["note"] and s["decode_tokens_per_s"] is None


class Odd(FakeAPI):
    """Every chat POST answers with 100 output tokens; `kind` turns one reply into a redirect/non-200/blocked/short."""

    def __init__(self, clock, kind):
        super().__init__()
        self.clock, self.kind, self.n = clock, kind, 0

    def __call__(self, method, url, headers, body):
        self.clock.t += 1.0
        if method == "POST":
            self.n += 1
            if self.kind == "redirect" and "hop" not in url:
                return 307, {"location": url + "?hop=1"}, {}
        st, h, d = super().__call__(method, url.split("?")[0], headers, body)
        if method == "POST" and isinstance(d, dict) and "usage" in d:
            d = copy.deepcopy(d)
            d["usage"]["completion_tokens"] = 5 if self.kind == "short" else 100
            if self.kind == "blocked":
                d["choices"][0]["finish_reason"] = "content_filter"
            if self.kind == "500":
                return 500, {}, {"error": {"message": "boom"}, "usage": d["usage"]}
        return st, h, d


@pytest.mark.parametrize("kind", ["redirect", "500", "blocked", "short"])
def test_2_not_counted(kind):
    clock = Clock()
    c = client(Odd(clock, kind), clock)
    c.chat("hello", max_tokens=200)
    assert timing.usable(c.timings) == []      # a short reply is kept but never usable (MIN_TOKENS)
    assert kind == "short" or c.timings == []


def test_2_counted_control():
    clock = Clock()
    c = client(Odd(clock, "ok"), clock)
    c.chat("hello", max_tokens=200)
    assert c.timings == [{"ms": 1000.0, "output_tokens": 100, "note": None}]


def test_2_gets_and_direct_http_posts_are_never_timed():
    clock = Clock()
    c = client(Odd(clock, "ok"), clock)
    c.list_models()
    c._http("POST", "/chat/completions", {"model": M, "messages": [{"role": "user", "content": "x"}]})  # service probe
    assert c.timings == []


# ---- acceptance 5 (and the evidence of §3): the probe stores the field, requests unchanged
def _probe(tmp_path, transport, **kw):
    from modellens.service import ModelLens
    tmp_path.mkdir(exist_ok=True)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, details = lz.probe(URL, M, transport=transport, **kw)
    return lz, p, details


def test_5_probe_stores_timing_and_sends_what_it_sent_before(tmp_path, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ep, "CLOCK", clock)
    sizes = [20, 60, 120, 250, 400]
    api = Timed(clock, lambda i: sizes[i % 5])
    lz, p, details = _probe(tmp_path, api)
    plain = FakeAPI()
    _, p0, d0 = _probe(tmp_path / "b", plain)
    assert details["calls"] == d0["calls"]
    t = p.get("deployment.timing")
    assert isinstance(t, dict) and t["n"] >= 4 and t["fitted"] is True
    assert set(t) == {"n", "latency_ms_median", "e2e_tokens_per_s_median", "decode_tokens_per_s", "overhead_ms",
                      "fitted", "note", "measured_at"}
    ev = [e for e in p.evidence if e.field == "deployment.timing"]
    assert [(e.source, e.confidence) for e in ev] == [("measure:timing", 0.5)]
    # the FakeAPI's 5-token replies: the field is there, with the note
    assert p0.get("deployment.timing")["note"].startswith("not measured: 0 usable replies")


def test_3_signals_never_read_timing():
    from modellens import drift
    from modellens.schemas import Evidence
    ev = [Evidence(field="deployment.timing", value={"n": 9}, confidence=0.5, source="measure:timing")]
    for stage in drift.STAGES:
        assert drift.signals(stage, ev, M) in ({}, {"service": None})
    assert drift.stage_of("measure:timing") is None


# ---- acceptance 4: show
def _show(p):
    from modellens import cli
    return cli._timing_line(p)


def test_4_show_line_measured_and_not_measured():
    from modellens.schemas import Evidence, ModelProfile, Target
    p = ModelProfile(id="a" * 12, target=Target(kind="endpoint", location=URL, model_hint=M))
    assert _show(p) is None
    p.evidence = [Evidence(field="deployment.timing", confidence=0.5, source="measure:timing", value={
        "n": 9, "latency_ms_median": 1800, "e2e_tokens_per_s_median": 42.0, "decode_tokens_per_s": 61.3,
        "overhead_ms": 900, "fitted": True, "note": None, "measured_at": "2026-11-27T10:00:00+00:00"})]
    from modellens.refine import rebuild
    rebuild(p)
    assert _show(p) == ("  timing (this network, evidence only): latency 1.8 s median, 42 tok/s end-to-end, "
                        "~61 tok/s decode, ~0.9 s overhead (n=9, 2026-11-27)")
    p.evidence = [Evidence(field="deployment.timing", confidence=0.5, source="measure:timing", value={
        "n": 5, "latency_ms_median": 1200, "e2e_tokens_per_s_median": 80.0, "decode_tokens_per_s": None,
        "overhead_ms": None, "fitted": False, "note": "decode not estimated: all replies of one length",
        "measured_at": "2026-11-27T10:00:00+00:00"})]
    rebuild(p)
    assert _show(p) == ("  timing (this network, evidence only): latency 1.2 s median, 80 tok/s end-to-end, "
                        "decode not estimated: all replies of one length (n=5, 2026-11-27)")
    p.evidence = [Evidence(field="deployment.timing", confidence=0.5, source="measure:timing", value={
        "n": 2, "latency_ms_median": None, "e2e_tokens_per_s_median": None, "decode_tokens_per_s": None,
        "overhead_ms": None, "fitted": False, "note": "not measured: 2 usable replies",
        "measured_at": "2026-11-27T10:00:00+00:00"})]
    rebuild(p)
    assert _show(p) == "  timing (this network, evidence only): not measured: 2 usable replies (2026-11-27)"


def test_4_timing_is_kept_out_of_the_generic_table():
    from modellens import cli
    assert ("deployment", "timing") in cli.SKIP_IN_TABLE
    from modellens import refine
    assert "deployment.timing" in refine.LATEST_WINS


def test_M3_zero_and_tiny_durations_stay_finite():
    import json
    import math
    s = timing.summarize([{"ms": 0.0, "output_tokens": 50}] * 3 + [{"ms": float("nan"), "output_tokens": 50}], "d")
    assert s["n"] == 0 and s["note"] == "not measured: 0 usable replies"
    s = timing.summarize([{"ms": 1e-9 * (i + 1), "output_tokens": 20 * (i + 1) ** 2} for i in range(5)], "d")
    json.dumps(s, allow_nan=False)
    assert all(v is None or math.isfinite(v) for k, v in s.items() if k.endswith(("_median", "_per_s", "_ms")))
