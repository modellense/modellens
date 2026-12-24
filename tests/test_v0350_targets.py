# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.35.0 acceptance: `mll probe --targets FILE`,
measured per host by the engine shared with drift sweeps; pacing never counted in stored timing (M1)."""
from __future__ import annotations

import json
import os
import signal
import threading

import pytest
from click.testing import CliRunner

from modellens import cli, drift, plugin_api, plugins
from modellens import store as store_mod
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens, parse_targets, shown_target
from modellens.testing import FakeAPI
from test_timing import Clock, Timed
from test_v0340_parallel import Fleet

H1, H2, H3 = "http://127.0.0.1:1/v1", "http://127.0.0.2:1/v1", "http://127.0.0.3:1/v1"
M1, M2 = "gpt-4o-2024-08-06", "gpt-4o-mini"
KEY = "sk-test-v0350-0123456789abcdef"
QUICK = ["--no-guardrails"]


@pytest.fixture(autouse=True)
def _no_key(monkeypatch):
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)


def fleet(pairs, **kw):
    return Fleet({(h, m): FakeAPI(served=m) for h, m in pairs}, **kw)


def tfile(tmp_path, lines, name="targets.txt"):
    p = tmp_path / name
    p.write_text("".join(f"{x}\n" for x in lines))
    return str(p)


def run(tmp_path, args, monkeypatch, transport, env=None, db="db.sqlite"):
    monkeypatch.setattr(ep, "requests_transport", transport)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / db), *args], env=env or {})


def stored(tmp_path, db="db.sqlite"):
    lz = ModelLens(tmp_path / db, tmp_path / "out")
    try:
        return {(p.target.location, p.target.model_hint): p for p in (lz.get(r["id"]) for r in lz.store.list())}
    finally:
        lz.close()


def evidence(p):
    return sorted((e.field, e.source, json.dumps(e.value, sort_keys=True, default=str) if e.field != "deployment.timing"
                   else sorted(e.value)) for e in p.evidence if e.field != "deployment.listing_read")   # v0.70.0: a time


# ---------------------------------------------------------------- AT1: single target unchanged; one line = positional

def test_AT1_one_line_stores_what_the_positional_form_stores(tmp_path, monkeypatch):
    f = fleet([(H1, M1)])
    a = run(tmp_path, ["probe", H1, "--model", M1, "-v"], monkeypatch, f, db="a.sqlite")
    log_a = [(x[1], x[2], x[3]) for x in f.log]
    f.log.clear()
    b = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}"]), "-v"], monkeypatch, f, db="b.sqlite")
    log_b = [(x[1], x[2], x[3]) for x in f.log]
    assert a.exit_code == 0 and b.exit_code == 0, (a.output, b.output)
    assert log_a == log_b                                             # the same bodies, in the same order
    pa, pb = stored(tmp_path, "a.sqlite")[(H1, M1)], stored(tmp_path, "b.sqlite")[(H1, M1)]
    assert evidence(pa) == evidence(pb)
    plan_a = next(ln for ln in a.output.splitlines() if ln.startswith("probe: at least"))
    assert f"1/1 {plan_a}" in b.output.splitlines()                  # the same plan line, printed by the main thread
    row = next(ln for ln in b.output.splitlines() if ln.startswith("1/1  "))
    assert row.startswith(f"1/1  {pb.id}  ok  {H1}  {M1}  (") and "probe: 1 target: 1 ok, 0 error" in b.output


def test_AT1_single_probe_prints_its_plan_line_once(tmp_path, monkeypatch):
    r = run(tmp_path, ["probe", H1, "--model", M1, "-v", *QUICK], monkeypatch, fleet([(H1, M1)]))
    assert r.exit_code == 0 and sum(ln.startswith("probe: at least") for ln in r.output.splitlines()) == 1


# ---------------------------------------------------------------- AT2: plans first

def test_AT2_three_parts_shown_plan_only_sends_and_writes_nothing(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H1, M2), (H2, M1)])
    targets = tfile(tmp_path, ["# two hosts", f"{H1} {M1}", "", f"{H1} {M2}", f"{H2} {M1}"])
    r = run(tmp_path, ["probe", "--targets", targets, "--plan-only", *QUICK], monkeypatch, f)
    assert r.exit_code == 0, r.output
    assert [ln for ln in r.output.splitlines() if ln.startswith("plan: probe (part ")] and \
        all(f"part {i} of 3" in r.output for i in (1, 2, 3))
    assert f.log == [] and stored(tmp_path) == {}
    r = run(tmp_path, ["probe", "--targets", targets, "--plan-only", "--json", *QUICK], monkeypatch, f)
    assert r.exit_code == 0 and f.log == []


def test_AT2_veto_on_part_2_refuses_before_any_request(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H2, M1), (H3, M1)])

    class Veto:
        name, version, api = "budget", "1", 2

        def before_requests(self, plan):
            if plan.part == (2, 3):
                raise plugin_api.Veto("over budget")
    monkeypatch.setattr(plugins, "active", lambda: [Veto()])
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H2} {M1}", f"{H3} {M1}"]), *QUICK],
            monkeypatch, f)
    assert r.exit_code == 1 and "refused by plugin budget" in r.output and f.log == []
    assert stored(tmp_path) == {}


# ---------------------------------------------------------------- AT3: per host

def test_AT3_one_open_request_per_host_paced_hosts_overlap(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H1, M2), (H2, M1), (H2, M2)], latency=0.02)
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H1} {M2}", f"{H2} {M1}", f"{H2} {M2}"]),
                       "--host-interval", "0.03", "--parallel", "8", *QUICK], monkeypatch, f)
    assert r.exit_code == 0, r.output
    assert set(f.max_open.values()) == {1} and f.max_total == 2        # one per host; the two hosts overlap
    for host, spans in f.times.items():
        spans.sort()
        gaps = [b[0] - a[1] for a, b in zip(spans, spans[1:])]
        assert min(gaps) >= 0.03 - 0.005, (host, min(gaps))
    assert {x[4] for x in f.log} <= {"mll-sweep-1", "mll-sweep-2"}     # workers only, never the main thread


def test_AT3_parallel_1_sends_the_same_bodies_per_host(tmp_path, monkeypatch):
    pairs = [(H1, M1), (H1, M2), (H2, M1)]
    f = fleet(pairs)
    targets = tfile(tmp_path, [f"{h} {m}" for h, m in pairs])
    a = run(tmp_path, ["probe", "--targets", targets, "--parallel", "1"], monkeypatch, f, db="a.sqlite")
    log_a = sorted(x[:4] for x in f.log)
    f.log.clear()
    b = run(tmp_path, ["probe", "--targets", targets], monkeypatch, f, db="b.sqlite")
    assert a.exit_code == b.exit_code == 0 and log_a == sorted(x[:4] for x in f.log)
    sa, sb = stored(tmp_path, "a.sqlite"), stored(tmp_path, "b.sqlite")
    assert sa.keys() == sb.keys() == set(pairs)
    assert all(evidence(sa[k]) == evidence(sb[k]) for k in pairs)


def test_AT3_host_interval_defaults_to_0_for_probes(tmp_path, monkeypatch):
    seen = {}
    real = ModelLens.probe_many

    def spy(self, preps, **kw):
        seen.update(kw)
        return real(self, preps, **kw)
    monkeypatch.setattr(ModelLens, "probe_many", spy)
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}"]), *QUICK], monkeypatch, fleet([(H1, M1)]))
    assert r.exit_code == 0 and seen["host_interval"] == 0.0 and seen["parallel"] == drift.PARALLEL_DEFAULT == 8


# ---------------------------------------------------------------- AT4: order, outcomes, exit, one writer

def test_AT4_rows_in_input_order_outcomes_exit_1_store_on_main_thread(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H2, M1), (H2, "gone-model"), (H3, "locked-model")])
    pre = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    gone = pre.probe(H2, "gone-model", transport=f, guardrails=False)[0].id
    pre.close()
    f.log.clear()
    slow = threading.Event()

    def transport(method, url, headers, body):
        model = (body or {}).get("model")
        if H1 in url and not slow.is_set():
            slow.wait(0.3)                     # the first host is slow: its row still comes first
        if model == "gone-model":
            return 404, {}, {"error": {"code": "model_not_found", "message": "The model `gone-model` does not exist"}}
        if model == "locked-model":
            return 401, {}, {"error": {"message": "invalid key"}}
        return f(method, url, headers, body)
    main = threading.main_thread()
    threads = []
    for name in ("save", "find_by_target", "get", "list", "history_profiles"):
        orig = getattr(store_mod.Store, name)

        def wrap(self, *a, _o=orig, **k):
            threads.append(threading.current_thread() is main)
            return _o(self, *a, **k)
        monkeypatch.setattr(store_mod.Store, name, wrap)
    lines = [f"{H1} {M1}", f"{H2} gone-model", f"{H3} locked-model", f"{H2} {M1}"]
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, lines), *QUICK], monkeypatch, transport)
    assert r.exit_code == 1, r.output
    rows = [ln for ln in r.output.splitlines() if ln[:1].isdigit() and "/4  " in ln[:6]]
    assert [ln.split()[0] for ln in rows] == ["1/4", "2/4", "3/4", "4/4"]
    assert rows[0].split()[2] == "ok" and rows[3].split()[2] == "ok"
    assert f"2/4  {gone}  not served  {H2}  gone-model" in rows[1]
    assert rows[2].split()[2] == "error" and "keyed probe stopped: HTTP 401" in rows[2]
    assert "probe: 4 targets: 2 ok, 1 error, 1 not served" in r.output
    assert threads and all(threads)
    s = stored(tmp_path)
    assert (H3, "locked-model") in s and rows[2].split()[1] == s[(H3, "locked-model")].id      # partial store
    assert s[(H2, "gone-model")].get("deployment.model_status")


def test_AT4_not_served_without_a_profile_is_an_error_row(tmp_path, monkeypatch):
    def transport(method, url, headers, body):
        if method == "GET":
            return 200, {}, {"data": [{"id": "x"}]}
        return 404, {}, {"error": {"code": "model_not_found", "message": "no such model"}}
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} new-model"]), *QUICK], monkeypatch, transport)
    assert r.exit_code == 1 and "1/1  -  error  " in r.output


def test_AT4_rows_strip_user_info_query_and_fragment_and_scrub():
    from modellens.service import ProbeRow
    url = "http://user:pw@127.0.0.1:1/v1?token=abc#frag"
    assert shown_target(url) == "http://127.0.0.1:1/v1"
    line = ProbeRow(1, 1, url, "m\x1b[31m", "error", 1, reason=f"boom {KEY}").line(KEY)
    assert "pw" not in line and "token" not in line and "frag" not in line and KEY not in line and "\x1b" not in line


# ---------------------------------------------------------------- AT5: refusals before any request

BIG = "\n".join(f"http://127.0.0.1:1/v1 m{i}" for i in range(257))


@pytest.mark.parametrize("content, extra, text", [
    ([f"{H1} {M1}", f"{H1} {M1}"], [], "lines 1 and 2 name the same target"),
    (["openrouter m", "https://openrouter.ai/api/v1 m"], [], "lines 1 and 2 name the same target"),
    ([f"{H1} {M1} extra"], [], "line 1: expected `URL|NAME` or `URL|NAME MODEL`, got 3 fields"),
    (BIG, [], "more than 256 targets"),
    ("#" * (64 * 1024 + 1), [], "larger than 64 KiB"),
    (b"http://127.0.0.1:1/v1 m\n\xff\xfe x\n", [], "line 2: not UTF-8"),
    (["# nothing"], [], "no targets"),
    ([f"{H1} {M1}"], ["--contribute", "bundle"], "--contribute cannot be used with --targets"),
    ([f"{H1} {M1}"], ["--model", "m"], "--model cannot be used with --targets"),
    (["no-such-endpoint m"], [], "--targets line 1: not a URL or known endpoint"),
    ([f"{H1} {M1}"], ["--route-pref", "strict-privacy"], "--targets line 1: --route-pref strict-privacy"),
    (["https://api.anthropic.com/v1 claude-x", f"{H1} {M1}"], ["--auth-header", "x-api-key"], "--targets line 2:"),
])
def test_AT5_refusals_exit_2_naming_the_line_and_send_nothing(tmp_path, monkeypatch, content, extra, text):
    p = tmp_path / "t.txt"
    if isinstance(content, list):
        content = "\n".join(content) + "\n"
    p.write_bytes(content if isinstance(content, bytes) else content.encode())
    f = fleet([(H1, M1)])
    r = run(tmp_path, ["probe", "--targets", str(p), *extra], monkeypatch, f)
    assert r.exit_code == 2 and text in r.output, r.output
    assert f.log == [] and stored(tmp_path) == {}


@pytest.mark.parametrize("args, text", [
    (["--parallel", "2"], "--parallel goes with --targets"),
    (["--host-interval", "1"], "--host-interval goes with --targets"),
    (["--same-key-all-hosts"], "--same-key-all-hosts goes with --targets"),
])
def test_AT5_new_options_without_targets_are_usage_errors(tmp_path, monkeypatch, args, text):
    f = fleet([(H1, M1)])
    r = run(tmp_path, ["probe", H1, "--model", M1, *args], monkeypatch, f)
    assert r.exit_code == 2 and text in r.output and f.log == []


def test_AT5_positional_and_targets_or_neither(tmp_path, monkeypatch):
    f = fleet([(H1, M1)])
    r = run(tmp_path, ["probe", H1, "--targets", tfile(tmp_path, [f"{H1} {M1}"])], monkeypatch, f)
    assert r.exit_code == 2 and "not both" in r.output
    r = run(tmp_path, ["probe"], monkeypatch, f)
    assert r.exit_code == 2 and "Missing argument 'URL|NAME'" in r.output and f.log == []


@pytest.mark.parametrize("lines", [
    [f"{H1} {M1}", f"{H2} {M1}"],
    ["http://localhost:1/v1 m", "http://127.0.0.1:1/v1 m"],             # M4: two names = two hosts
    ["http://127.0.0.1:1/v1 m", "https://127.0.0.1:1/v1 m"],             # scheme
    ["http://127.0.0.1:1/v1 m", "http://127.0.0.1:2/v1 m"],              # port
    [f"{H2} {M1}", "ollama llama3"],                                     # an auth: none NAME counts
])
def test_AT5_P4_one_key_several_hosts_refused_also_in_plan_only(tmp_path, monkeypatch, lines):
    """v0.60.0 (replaces the 0.35.0 refusal): an unbound MODELLENS_API_KEY never goes to a second host: a list
    naming several hosts plans every line without it (a note names the hosts left unkeyed); --same-key-all-hosts
    (deprecated) still binds them all for the run."""
    f = fleet([(H1, M1)])
    t = tfile(tmp_path, lines)
    env = {"MODELLENS_API_KEY": KEY, "MODELLENS_HOME": str(tmp_path / "home")}
    r = run(tmp_path, ["probe", "--targets", t, *QUICK, "--plan-only", "--json"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert all(not tg["credentials"].get("sent") for tg in doc["targets"]), doc
    assert "is not bound to" in r.stderr
    r = run(tmp_path, ["probe", "--targets", t, *QUICK, "--plan-only", "--same-key-all-hosts"], monkeypatch, f, env=env)
    assert r.exit_code == 0, r.output
    r = run(tmp_path, ["probe", "--targets", t, *QUICK, "--plan-only"], monkeypatch, f)        # no key: nothing to send
    assert r.exit_code == 0, r.output
    assert f.log == [] and stored(tmp_path) == {}


def test_AT5_P4_two_hosts_real_run_sends_the_key_to_neither(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H2, M1)])
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H2} {M1}"]), *QUICK], monkeypatch, f,
            env={"MODELLENS_API_KEY": KEY, "MODELLENS_HOME": str(tmp_path / "home")})
    assert r.exit_code == 0, r.output
    assert f.log and all(x[5] is None for x in f.log)


def test_AT5_P4_one_host_needs_nothing(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H1, M2)])
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H1} {M2}"]), *QUICK], monkeypatch, f,
            env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    assert {x[5] for x in f.log} - {None} == {f"Bearer {KEY}"}         # v0.60.0: intensity 2 adds keyless GETs


def test_AT5_duplicate_refusal_strips_and_scrubs_the_url(tmp_path, monkeypatch):
    """Work review m1: the duplicate message shows the target as the rows do. v0.43.3: a line whose URL
    carries a credential is refused at that line first, without the URL."""
    url = f"http://user:pw@127.0.0.1:1/v1?token={KEY}#frag"
    f = fleet([(H1, M1)])
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{url} {M1}", f"{url} {M1}"])], monkeypatch, f)
    assert r.exit_code == 2 and "line 1: the URL carries a credential or parameters" in r.output, r.output
    assert ":pw" not in r.output and KEY not in r.output and "#frag" not in r.output and f.log == []
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H1} {M1}"])],
            monkeypatch, f)
    assert r.exit_code == 2 and f"name the same target (http://127.0.0.1:1/v1 {M1})" in r.output, r.output


def test_AT5_leading_utf8_bom_is_ignored():
    """Work review m3: a file saved with a BOM parses as without one."""
    assert parse_targets(b"\xef\xbb\xbfhttp://h/v1 m\n", 256, 65536) == [(1, "http://h/v1", "m")]


def test_AT5_parse_targets_unit():
    assert parse_targets(b"# c\n\n a  b \r\nc d\n", 256, 65536) == [(3, "a", "b"), (4, "c", "d")]


# ---------------------------------------------------------------- AT6: Ctrl-C

def test_AT6_ctrl_c_stops_new_targets_keeps_finished_exit_130(tmp_path, monkeypatch):
    pairs = [(H1, M1), (H1, M2), (H2, M1)]
    f = fleet(pairs)
    sent = []
    flagged = threading.Event()
    real = drift.interrupt

    def interrupt(state):                                             # what the CLI's SIGINT handler calls
        real(state)
        flagged.set()
    monkeypatch.setattr(drift, "interrupt", interrupt)

    def transport(method, url, headers, body):
        model = (body or {}).get("model")
        if model == M2 and not sent:
            sent.append(url)
            os.kill(os.getpid(), signal.SIGINT)                       # the handler runs on the main thread
            assert flagged.wait(10)                                   # the flag is up before this request returns
        return f(method, url, headers, body)
    lines = [f"{h} {m}" for h, m in pairs]
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, lines), "--parallel", "1", *QUICK], monkeypatch,
            transport)
    assert r.exit_code == 130, r.output
    rows = {ln.split()[0]: " ".join(ln.split()[2:4]) if "not run" in ln else ln.split()[2]
            for ln in r.output.splitlines() if ln[:2] in ("1/", "2/", "3/")}
    s = stored(tmp_path)
    assert rows["2/3"] == "stopped" and (H1, M2) not in s     # v0.35.1 (C2): it had sent one request
    done = [k for k, (h, m) in zip(("1/3", "3/3"), [pairs[0], pairs[2]]) if rows[k] == "ok"]
    assert done and all(pairs[["1/3", "2/3", "3/3"].index(k)] in s for k in done)
    m2_posts = [x for x in f.log if x[1] == "POST" and json.loads(x[3]).get("model") == M2]
    assert len(m2_posts) <= 1                                          # nothing sent for it after the flag
    assert not [t for t in threading.enumerate() if t.name.startswith("mll-sweep")]


def test_AT6_library_flag_stops_every_target_before_its_next_request(tmp_path):
    f = fleet([(H1, M1), (H2, M1)])
    state: dict = {}

    def transport(method, url, headers, body):
        if len(f.log) == 3:
            state["interrupted"] = True
        return f(method, url, headers, body)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    preps = [lz.prepare_probe(h, M1, guardrails=False) for h in (H1, H2)]
    rows = lz.probe_many(preps, transport=transport, state=state, parallel=1)
    # v0.35.1 (C2): the in-flight target is `stopped` (it sent requests), the untouched one `not run`
    assert [r.status for r in rows] == ["stopped", "not run"] and len(f.log) <= 4
    assert lz.store.list() == []


# ---------------------------------------------------------------- AT7: --no-key --targets

def test_AT7_no_key_targets_send_no_credential_and_store_partially(tmp_path, monkeypatch):
    f = fleet([(H1, M1), (H2, M1)])
    r = run(tmp_path, ["probe", "--targets", tfile(tmp_path, [f"{H1} {M1}", f"{H2} {M1}"]), "--no-key"], monkeypatch,
            f, env={"MODELLENS_API_KEY": KEY})                         # P4 does not apply: no key is sent
    assert r.exit_code == 0, r.output
    assert f.log and all(x[5] is None for x in f.log) and all(x[1] == "GET" for x in f.log), [x[:3] for x in f.log if x[1] != "GET"]
    one = run(tmp_path, ["probe", H1, "--model", M1, "--no-key"], monkeypatch, f, db="one.sqlite")
    assert one.exit_code == 0
    s, single = stored(tmp_path), stored(tmp_path, "one.sqlite")[(H1, M1)]
    assert set(s) == {(H1, M1), (H2, M1)}
    assert evidence(s[(H1, M1)]) == evidence(single) and s[(H1, M1)].get("deployment.recon") == "keyless"


# ---------------------------------------------------------------- AT8: drift unchanged (the v0.34.0 sweep tests run
# unchanged in test_v0340_parallel.py); the engine is the shared one

def test_AT8_drift_uses_the_shared_engine():
    from modellens import parallel
    assert drift.SweepStopped is parallel.SweepStopped and drift.interrupt is parallel.interrupt


# ---------------------------------------------------------------- AT9 (M1): pacing never counted in stored timing

def _paced_clock(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ep, "CLOCK", clock)

    def sleep(s):
        clock.t += s
    monkeypatch.setattr(drift, "SLEEP", sleep)
    from modellens import parallel                  # v0.35.1 (C3): the engine's pacer sleeps through Worker.wait
    monkeypatch.setattr(parallel.Worker, "wait", lambda self, s: sleep(s) or False)
    return clock


def test_AT9_pacer_waits_before_the_timer_once():
    now, waits, calls = [0.0], [], []
    pacer = drift.HostPacer(1.0, clock=lambda: now[0], sleep=lambda s: waits.append(s) or now.__setitem__(0, now[0] + s))
    t = pacer.wrap(lambda m, u, h, b: calls.append(now[0]) or (200, {}, {}))
    t("GET", H1 + "/models", {}, None)
    t.pre_send(H1 + "/chat/completions")
    t("POST", H1 + "/chat/completions", {}, {})
    assert waits == [1.0] and calls == [0.0, 1.0]


def test_AT9_probe_targets_timing_excludes_the_host_interval(tmp_path, monkeypatch):
    clock = _paced_clock(monkeypatch)
    sizes = [20, 60, 120, 250, 400]
    api = Timed(clock, lambda i: sizes[i % 5], overhead=0.05, rate=10000.0)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    prep = lz.prepare_probe(H1, "qwen2.5-0.5b-instruct", guardrails=False)
    rows = lz.probe_many([prep], transport=api, host_interval=1.0)
    t = lz.get(rows[0].pid).get("deployment.timing")
    assert rows[0].status == "ok" and t["n"] >= 4 and t["latency_ms_median"] < 500, t


def test_AT9_drift_sweep_timing_excludes_the_host_interval(tmp_path, monkeypatch):
    clock = _paced_clock(monkeypatch)
    sizes = [20, 60, 120, 250, 400]
    api = Timed(clock, lambda i: sizes[i % 5], overhead=0.05, rate=10000.0)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, _ = lz.probe(H1, "qwen2.5-0.5b-instruct", transport=api, guardrails=False)
    rows = drift.run_many(lz, [p.id], transport=api, host_interval=1.0)
    t = lz.get(p.id).get("deployment.timing")
    assert rows[0].code == drift.EXIT_OK and t["latency_ms_median"] < 500, t
