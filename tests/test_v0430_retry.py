# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.0 C; review M3, M4, m4-m7: a bounded retry after a 429 with a short Retry-After."""
from __future__ import annotations

import io
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, drift, hooks
from modellens import parallel as par
from modellens.detectors import endpoint as ep
from modellens.progress import Progress
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens
from modellens.testing import FakeAPI
from test_v0430_replies import BASE, M, Stub

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:9/v1"


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


@pytest.fixture
def waits(monkeypatch):
    got = []
    monkeypatch.setattr(ep, "SLEEP", got.append)
    return got


@pytest.fixture
def lens(tmp_path):
    z = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield z
    z.close()


class Limited(FakeAPI):
    """FakeAPI whose chat POSTs answer 429 with `retry_after` (None = no header) for the first `n` of them."""

    def __init__(self, n=1, retry_after="1", **kw):
        super().__init__(**kw)
        self.n, self.retry_after, self.posts = n, retry_after, 0

    def __call__(self, method, url, headers, body, **kw):
        if method == "POST":
            self.posts += 1
            if self.posts <= self.n:
                self.log.append((method, url, body))
                h = {} if self.retry_after is None else {"Retry-After": self.retry_after}
                return 429, h, {"error": {"message": "rate limited"}}
        return super().__call__(method, url, headers, body)


def client(api, budget=ep.RETRY_BUDGET, **kw):
    return ep.ChatClient(URL, "gpt-4o", "openai", None, api, retry_budget=budget, **kw)


# ---------------------------------------------------------------- AT6 parsing (review m5)
NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("value,want", [
    ("1", 1.0), (" 20 ", 20.0), ("0", 0.0), ("999999", 999999.0),
    ("1234567", None), ("٣٠", None), ("1.5", None), ("-1", None), ("", None), ("soon", None),
    ("1" * 65, None),
    (format_datetime(NOW + timedelta(seconds=5), usegmt=True), 5.0),
    (format_datetime(NOW - timedelta(hours=1), usegmt=True), 0.0),                 # a past date = 0 s
    ("Sun, 29 Nov 2026 12:00:05", None),                                           # no timezone
    ("Sun, 29 Nov 2026 12:00:05 -0000", None),                                     # "-0000" = no timezone known
    ("Sun, 29 Nov 2026 12:00:05 +0000", 5.0)])
def test_at6_retry_after_parsing(value, want):
    assert ep.retry_after_seconds({"Retry-After": value}, now=NOW) == want


def test_at6_parsing_needs_a_header():
    assert ep.retry_after_seconds({}) is None and ep.retry_after_seconds(None) is None
    assert ep.retry_after_seconds({"retry-after": 5}) is None


# ---------------------------------------------------------------- AT6 the client
def test_at6_one_retry_counted_and_waited(waits):
    api = Limited(1, "1")
    c = client(api)
    r = c.chat("hi")
    assert r.status == 200 and waits == [1.0]
    assert [x.get("retry") for x in c.calls] == [None, "after 429"] and c.retries == 1 and c.http_requests == 2
    assert c.temperature_ok is True                         # nothing learned from the 429


def test_at6_long_or_missing_retry_after_is_returned(waits):
    for ra in ("60", "21", None, "١"):
        c = client(Limited(1, ra))
        assert c.chat("hi").status == 429 and len(c.calls) == 1
    assert waits == []


def test_at6_budget_then_429_returned_and_no_budget_no_retry(waits):
    c = client(Limited(99, "0"))
    assert c.chat("hi").status == 429 and len(c.calls) == 1 + ep.RETRY_BUDGET
    assert c.chat("again").status == 429 and len(c.calls) == 2 + ep.RETRY_BUDGET     # shared by the whole run
    c = client(Limited(1, "0"), budget=0)
    assert c.chat("hi").status == 429 and len(c.calls) == 1


def test_at6_level2_limit_is_not_raised(waits):
    c = client(Limited(1, "0"))
    c.request_limit = 1
    assert c.chat("hi").status == 429 and len(c.calls) == 1 and waits == []


def test_at6_every_retry_is_seen_by_plugin_records(waits, monkeypatch):
    seen = []
    monkeypatch.setattr(hooks, "after", lambda make: seen.append(make("probe").status))
    client(Limited(2, "0")).chat("hi")
    assert seen == [429, 429, 200]


def test_at6_a_cut_wait_never_resends():
    class Hooked(Limited):
        def wait(self, seconds):
            self.waited = seconds
            return True                                      # cut (Ctrl-C's flag)
    api = Hooked(1, "3")
    c = client(api)
    with pytest.raises(par.SweepStopped):
        c.chat("hi")
    assert api.waited == 3.0 and api.posts == 1 and len(c.calls) == 1


def test_at6_ctrl_c_in_a_single_wait_ends_the_run(monkeypatch):
    def interrupt(seconds):
        raise KeyboardInterrupt
    monkeypatch.setattr(ep, "SLEEP", interrupt)
    api = Limited(1, "1")
    c = client(api)
    with pytest.raises(KeyboardInterrupt):
        c.chat("hi")
    assert api.posts == 1


# ---------------------------------------------------------------- AT6 probe through the stub
def test_at6_stub_probe_retries_once_timing_excludes_the_wait(lens, waits, monkeypatch):
    class Clock:
        t = 0.0

        def __call__(self):
            return self.t
    clock = Clock()
    monkeypatch.setattr(ep, "CLOCK", clock)
    monkeypatch.setattr(ep, "SLEEP", lambda s: (waits.append(s), setattr(clock, "t", clock.t + s * 1000)))
    buf = io.StringIO()
    prog = Progress(buf, "normal")
    p, details = lens.probe(BASE, M, "openai", transport=Stub("retry-after"), guardrails=False, progress=prog)
    other = ModelLens(Path(lens.store.path).parent / "plain.sqlite", Path(lens.store.path).parent / "o2")
    try:
        _, plain = other.probe(BASE, M, "openai", transport=Stub(), guardrails=False)
    finally:
        other.close()
    assert waits == [1.0] and details["calls"] == plain["calls"] + 1
    assert details["retries"] == {"count": 1, "waited_s": 1.0}
    assert "  waiting 1s (Retry-After)" in buf.getvalue().splitlines()
    prog.done("probe")
    assert "(1 retry after 429, waited 1 s)" in buf.getvalue()
    t = p.get("deployment.timing")
    assert t is not None and (t["latency_ms_median"] or 0) < 1000      # the 1000-unit jump is never inside a timing


def test_at6_cli_probe_says_waiting(tmp_path, monkeypatch, waits):
    monkeypatch.setattr(ep, "requests_transport", Limited(1, "2", served="gpt-4o-2024-08-06"))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", URL, "--model",
                                      "gpt-4o-2024-08-06", "--no-guardrails", "-v"])
    assert r.exit_code == 0, r.output
    assert "waiting 2s (Retry-After)" in r.stderr and "1 retry after 429, waited 2 s" in r.stderr
    assert waits == [2.0]


# ---------------------------------------------------------------- AT6 who retries (review M4, m7)
def test_at6_only_probe_drift_and_evaluate_pass_a_budget():
    hits = []
    for f in sorted((ROOT / "modellens").rglob("*.py")):
        for n, ln in enumerate(f.read_text().splitlines(), 1):
            if re.search(r"retry_budget=(?!0\b|retry_budget\b|\))", ln):
                hits.append(f.relative_to(ROOT).as_posix())
    assert sorted(hits) == ["modellens/detectors/endpoint.py", "modellens/drift.py", "modellens/service.py"]


def test_at6_evaluator_for_has_no_budget_evaluate_has(lens, waits):
    p = lens.upsert(Target(kind="endpoint", location=URL, model_hint="gpt-4o-2024-08-06", api_style="openai"),
                    [Evidence(field="identity.name", value="gpt-4o-2024-08-06", confidence=0.9,
                              source="endpoint:response.model")])
    assert lens.evaluator_for(p).client.retry_budget == 0          # mll-modify's compare/gate
    assert lens._evaluator_for(p, retry_budget=ep.RETRY_BUDGET).client.retry_budget == ep.RETRY_BUDGET
    api = Limited(1, "0")
    lens.evaluate(p.id, "arith-smoke", transport=api, limit=1)
    assert api.posts == 2 and waits == [0.0]


def test_at6_chat_never_retries(tmp_path, monkeypatch, waits):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = _chatty(lz)
    lz.close()
    api = Limited(5, "0")
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "chat", p.id, "-m", "hi", "--no-log"])
    assert api.posts == 1 and waits == [], r.output


# ---------------------------------------------------------------- AT6 plans (review M4, m6)
def _chatty(lz, url=URL):
    """An endpoint profile `chat` accepts (a sampling check on record)."""
    return lz.upsert(Target(kind="endpoint", location=url, model_hint="gpt-4o-2024-08-06", api_style="openai"),
                     [Evidence(field="identity.name", value="gpt-4o-2024-08-06", confidence=0.9,
                               source="endpoint:response.model"),
                      Evidence(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
                               source=ep.SAMPLING_SOURCE)])


def _plan(args, tmp_path, env=None):
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args, "--plan-only", "--json"],
                           env=env or {})
    assert r.exit_code == 0, r.output
    return json.loads(r.output)


def test_at6_retry_stage_in_probe_and_drift_plans(tmp_path, lens):
    doc = _plan(["probe", URL, "--model", "m"], tmp_path)
    st = {s["name"]: s for s in doc["targets"][0]["stages"]}
    assert (st[ep.RETRY_STAGE]["requests_min"], st[ep.RETRY_STAGE]["requests_max"]) == (0, ep.RETRY_BUDGET)
    assert st[ep.RETRY_STAGE]["max_output_tokens"] == max(s["max_output_tokens"] for s in st.values())
    p = _chatty(lens)
    doc = _plan(["drift", p.id], tmp_path)
    st = {s["name"]: s for s in doc["targets"][0]["stages"]}
    assert (st[ep.RETRY_STAGE]["requests_min"], st[ep.RETRY_STAGE]["requests_max"]) == (0, ep.RETRY_BUDGET)
    doc = _plan(["drift", p.id, "--repeat", "3"], tmp_path)
    assert [sum(s["name"] == ep.RETRY_STAGE for s in t["stages"]) for t in doc["targets"]] == [1, 1, 1]
    doc = _plan(["chat", p.id, "-m", "hi"], tmp_path)
    assert ep.RETRY_STAGE not in {s["name"] for s in doc["targets"][0]["stages"]}


def test_at6_retry_stage_is_priced_as_the_largest_chat_request():
    st = ep.probe_stages(True, "anthropic")
    rs = next(s for s in st if s.name == ep.RETRY_STAGE)
    chat = [s for s in st if s.name.startswith(ep.RETRY_STAGES)]
    longest = max((p for s in chat for p in s.prompts), key=lambda p: len(p.encode()))
    assert rs.prompts == (longest,) and (rs.requests_min, rs.requests_max) == (0, ep.RETRY_BUDGET)
    assert rs.max_output_tokens == ep.GUARDRAIL_CAP + ep.THINKING_HEADROOM
    assert next(s for s in ep.probe_stages(True, "openai") if s.name == ep.RETRY_STAGE).max_output_tokens \
        == ep.GUARDRAIL_CAP
    names = [s.name for s in ep.probe_stages(True, "openai", media=("image-in",))]
    assert names.index(ep.RETRY_STAGE) == names.index("media") - 1                  # media is never retried
    d = ep.drift_stages("openai")
    assert d[-1].name == ep.RETRY_STAGE and d[-1].max_output_tokens == 1


# ---------------------------------------------------------------- AT6 Ctrl-C in sweeps and multi-target probes
def test_at6_parallel_probe_cut_during_the_wait_sends_nothing_more(lens):
    state: dict = {}

    class Cutting(Limited):
        def __call__(self, method, url, headers, body, **kw):
            if not url.startswith(URL):              # v0.43.2: the 429 goes to URL's host only (was a thread race)
                return FakeAPI.__call__(self, method, url, headers, body)
            out = super().__call__(method, url, headers, body, **kw)
            if out[0] == 429:
                par.interrupt(state)                 # the first Ctrl-C arrives while the 429 is read
            return out
    api = Cutting(1, "5", served="gpt-4o-2024-08-06")
    preps = [lens.prepare_probe(u, "gpt-4o-2024-08-06", "openai", guardrails=False)
             for u in (URL, "http://127.0.0.2:9/v1")]
    rows = lens.probe_many(preps, transport=api, parallel=2, state=state)
    resent = [x for x in api.log if x[0] == "POST" and x[1].startswith(URL)]
    assert len(resent) == 1                          # the 429 attempt only, never sent again
    assert rows[0].status == "stopped"


def test_at6_serial_drift_sweep_cut_during_the_wait(lens, monkeypatch):
    def interrupt(seconds):
        raise KeyboardInterrupt                       # the handler's raise while `waiting`
    monkeypatch.setattr(drift, "SLEEP", interrupt)
    pids = []
    for host in (URL, "http://127.0.0.2:9/v1"):
        pids.append(lens.upsert(Target(kind="endpoint", location=host, model_hint="gpt-4o-2024-08-06",
                                       api_style="openai"),
                                [Evidence(field="identity.name", value="gpt-4o-2024-08-06", confidence=0.9,
                                          source="endpoint:response.model")]).id)
    api = Limited(1, "4", served="gpt-4o-2024-08-06")
    state: dict = {}
    rows = lens.drift_many(pids, transport=api, state=state, parallel=1)
    assert api.posts == 1                            # no re-send, and the next profile is not run
    assert rows[0].status == "stopped" and rows[1].status == "not run"
