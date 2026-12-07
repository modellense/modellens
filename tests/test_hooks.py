# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.16.0: plugin_api 2 request hooks, request options, evidence namespace, redirects."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

import click
import pytest
from click.testing import CliRunner

from modellens import hooks, plugin_api, plugins, refine
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence
from modellens.service import ModelLens
from modellens.testing import FakeAPI

URL = "http://127.0.0.1:1/v1"
KEY = "sk-testkey-0123456789abcdefgh"


class Recorder:
    """A v2 plugin that records plans and requests; `veto`/`boom` make it refuse."""
    name = "recorder"
    version = "0.0.1"
    api = 2
    source_prefixes = {"rec"}

    def __init__(self, veto=None, boom=False, after_boom=False, options=()):
        self.plans, self.records, self.veto, self.boom, self.after_boom = [], [], veto, boom, after_boom
        self._options = list(options)

    def before_requests(self, plan):
        self.plans.append(plan)
        if self.veto:
            raise plugin_api.Veto(self.veto)
        if self.boom:
            raise RuntimeError("kaboom")

    def after_request(self, record):
        self.records.append(record)
        if self.after_boom:
            raise RuntimeError("ledger broken")

    def request_options(self):
        return self._options


@pytest.fixture
def plug(monkeypatch):
    """Install a plugin object as the only active plugin."""
    def install(obj):
        monkeypatch.setattr(plugins, "active", lambda: [obj])
        return obj
    return install


def lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


# ---------------------------------------------------------------- 1, 2: API versions

def test_1_plugin_api_2_and_supported():
    assert plugin_api.PLUGIN_API == 2
    assert plugin_api.SUPPORTED_APIS == (1, 2)
    for n in ("SUPPORTED_APIS", "RequestPlan", "PlannedStage", "RequestRecord", "Veto", "guard", "mll_home"):
        assert n in plugin_api.__all__ and getattr(plugin_api, n) is not None


@pytest.mark.parametrize("api,ok", [(1, True), (2, True), (3, False), (0, False), (True, False), ("2", False),
                                    (2.0, False)])
def test_1_loader_accepts_supported_int_apis_only(monkeypatch, api, ok):
    import types
    mod = types.ModuleType("mll_toy_api")
    obj = type("P", (), {"name": "toyapi", "version": "1", "api": api})()
    mod.plugin = obj
    monkeypatch.setitem(__import__("sys").modules, "mll_toy_api", mod)
    monkeypatch.setenv("MODELLENS_PLUGINS", "mll_toy_api")
    plugins._STATE["key"] = None
    got = plugins.discover(use_entry_points=False)
    assert (obj in got) is ok
    info = plugins.info_for("toyapi")
    assert (info.status == "loaded") is ok


def test_1_v1_plugin_with_v2_hook_is_loaded_and_hook_ignored(monkeypatch, tmp_path):
    import types
    calls = []
    obj = type("P", (), {"name": "oldhooks", "version": "1", "api": 1,
                         "before_requests": lambda self, plan: calls.append(plan)})()
    mod = types.ModuleType("mll_toy_v1")
    mod.plugin = obj
    monkeypatch.setitem(__import__("sys").modules, "mll_toy_v1", mod)
    monkeypatch.setenv("MODELLENS_PLUGINS", "mll_toy_v1")
    plugins._STATE["key"] = None
    assert obj in plugins.discover(use_entry_points=False)
    info = plugins.info_for("oldhooks")
    assert info.status == "loaded" and any("api 1" in n for n in info.notes)
    lz = lens(tmp_path)
    lz.probe(URL, "gpt-4o-2024-08-06", transport=FakeAPI(), guardrails=False)
    assert calls == []                      # a v1 plugin's v2 hook is never called


# ---------------------------------------------------------------- 3: the plan

def test_3_probe_plan_matches_expected_requests_and_hides_key_and_base(tmp_path, plug, monkeypatch):
    rec = plug(Recorder())
    secret_base = f"http://user:{KEY}@127.0.0.1:1/v1?api-key={KEY}"
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    lz = lens(tmp_path)
    with pytest.raises(ep.CredentialURLError) as ei:       # v0.43.3: refused before any plan
        lz.probe(secret_base, "gpt-4o-2024-08-06", transport=FakeAPI())
    assert KEY not in str(ei.value) and "user:" not in str(ei.value) and rec.plans == []
    lz.probe(URL, "gpt-4o-2024-08-06", transport=FakeAPI())
    (plan,) = rec.plans
    assert plan.command == "probe" and plan.provider == "openai" and plan.model == "gpt-4o-2024-08-06"
    mins = {s.name: s.requests_min for s in plan.stages}
    assert mins == {**{k: v[0] for k, v in ep.expected_requests(True).items()},
                    ep.RETRY_STAGE: 0}                        # v0.43.0: 0-4 retries after a 429
    probes = ep.load_probes()
    ident = next(s for s in plan.stages if s.name == "identity")
    assert ident.prompts == tuple(p["prompt"] for p in probes["identity"] if p["id"] == "self_id")
    assert KEY not in repr(plan) and "user:" not in repr(plan) and "api-key" not in repr(plan)
    assert plan.host_class == "loopback"
    assert re.fullmatch(r"key-[0-9a-f]{12}", plan.key_alias)


def test_3_model_may_be_unknown_before_listing(tmp_path, plug):
    rec = plug(Recorder())
    lens(tmp_path).probe(URL, None, transport=FakeAPI(), guardrails=False)
    assert rec.plans[0].model is None


@pytest.mark.parametrize("url,cls", [("http://127.0.0.1:8000/v1", "loopback"), ("http://localhost/v1", "loopback"),
                                     ("http://[::1]:1/v1", "loopback"), ("http://10.0.0.5/v1", "private"),
                                     ("http://192.168.1.2/v1", "private"), ("https://api.anthropic.com", "api.anthropic.com"),
                                     ("https://api.openai.com/v1", "api.openai.com"),
                                     ("https://api.anthropic.com.evil.example/v1", "public"),
                                     ("https://example.com/v1", "public"), ("https://8.8.8.8/v1", "public")])
def test_m4_host_class_without_dns(url, cls):
    assert hooks.host_class(url) == cls


def test_n1_key_alias_is_salted_and_stable(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    a = hooks.key_alias(KEY)
    assert a == hooks.key_alias(KEY) and a != hooks.key_alias(KEY + "x")
    salt = tmp_path / "home" / "key-alias-salt"
    assert salt.exists() and (salt.stat().st_mode & 0o777) == 0o600
    import hashlib
    assert a != "key-" + hashlib.sha256(KEY.encode()).hexdigest()[:12]      # not an unsalted hash
    assert hooks.key_alias(None) == "no-key"
    monkeypatch.setenv("MODELLENS_KEY_ALIAS", "team-a")
    assert hooks.key_alias(KEY) == "team-a"


def test_r3_tests_never_write_the_real_home():
    assert os.environ.get("MODELLENS_HOME") and Path(os.environ["MODELLENS_HOME"]) != Path("~/.modellens").expanduser()


# ---------------------------------------------------------------- 4: veto, fail closed

@pytest.mark.parametrize("kw,msg", [({"veto": "over budget"}, "refused by plugin recorder: over budget"),
                                    ({"boom": True}, "refused by plugin recorder: failed in before_requests: "
                                                     "RuntimeError: kaboom")])
def test_4_veto_or_crash_refuses_with_zero_requests(tmp_path, plug, monkeypatch, kw, msg):
    plug(Recorder(**kw))
    api = FakeAPI()
    monkeypatch.setattr(ep, "requests_transport", api)
    r = CliRunner().invoke(__import__("modellens.cli", fromlist=["main"]).main,
                           ["--db", str(tmp_path / "db.sqlite"), "probe", URL, "--model", "m"])
    assert r.exit_code == 1 and msg in r.stderr
    assert api.log == []
    with pytest.raises(hooks.Refused):
        lens(tmp_path).probe(URL, "m", transport=api)
    assert api.log == []


# ---------------------------------------------------------------- 5: after_request

def _rejecting_api():
    api = FakeAPI()
    inner = api.__call__

    def call(method, url, headers, body):
        if body and "temperature" in body:
            api.log.append((method, url, body))
            return 400, {}, {"error": {"message": "Unsupported parameter: 'temperature' is not supported with this model."}}
        return inner(method, url, headers, body)
    return api, call


def test_5_after_request_counts_equal_transport(tmp_path, plug):
    rec = plug(Recorder())
    api, call = _rejecting_api()
    lens(tmp_path).probe(URL, "gpt-4o-2024-08-06", transport=call, guardrails=False)
    assert len(rec.records) == len(api.log)
    assert rec.records[0].method == "GET" and rec.records[0].path == "/models"
    assert rec.records[1].status == 400 and rec.records[1].outcome == "http_error"
    assert all(r.command == "probe" for r in rec.records)
    assert rec.records[2].input_tokens is not None and rec.records[2].max_tokens == 1


def test_5_refine_and_evaluate_are_planned_and_observed(tmp_path, plug):
    rec = plug(Recorder())
    lz = lens(tmp_path)
    api = FakeAPI()
    p, _ = lz.probe(URL, "gpt-4o-2024-08-06", transport=api, guardrails=False)
    n0 = len(api.log)
    lz.drift(p.id, transport=api)        # 0.40.0: refine sends nothing; drift is the re-measure
    assert [pl.command for pl in rec.plans] == ["probe", "drift"]
    assert sum(1 for r in rec.records if r.command == "drift") == len(api.log) - n0 > 0
    n1 = len(api.log)
    lz.evaluate(p.id, "arith-smoke", transport=api, limit=2)
    assert rec.plans[-1].command == "evaluate"
    assert sum(1 for r in rec.records if r.command == "evaluate") == len(api.log) - n1 == 2


def test_5_raising_after_request_warns_once_and_run_completes(tmp_path, plug, capsys):
    plug(Recorder(after_boom=True))
    p, _ = lens(tmp_path).probe(URL, "gpt-4o-2024-08-06", transport=FakeAPI(), guardrails=False)
    assert p.get("identity.name")
    err = capsys.readouterr().err
    assert err.count("plugin recorder failed in after_request") == 1


def test_m2_library_client_is_observed_as_library(plug):
    rec = plug(Recorder())
    c = ep.ChatClient(URL, "m", "openai", None, FakeAPI())
    c.chat("hi", max_tokens=1)
    assert rec.records and rec.records[-1].command == "library"


def test_m2_context_reaches_threads_only_when_copied(plug):
    import contextvars
    rec = plug(Recorder())
    out = {}
    with hooks.command("probe", None):
        ctx = contextvars.copy_context()
        t = threading.Thread(target=lambda: out.setdefault("copied", ctx.run(hooks.current_command)))
        t.start(); t.join()
        t = threading.Thread(target=lambda: out.setdefault("plain", hooks.current_command()))
        t.start(); t.join()
    assert out == {"copied": "probe", "plain": "library"}
    assert rec.records == []


def test_m2_guard_for_plugin_commands(plug):
    plug(Recorder(veto="no"))
    plan = hooks.RequestPlan(command="toy", provider="openai", model=None, host_class="public", key_alias="no-key",
                             stages=(hooks.PlannedStage("x", 1, 1),))
    with pytest.raises(hooks.Refused):
        hooks.guard(plan)


def test_m3_record_error_is_scrubbed(plug):
    rec = plug(Recorder())

    def boom(method, url, headers, body):
        raise ConnectionError(f"failed with key {KEY}")
    c = ep.ChatClient(URL, "m", "openai", KEY, boom)
    with pytest.raises(ConnectionError):
        c.chat("hi", max_tokens=1)
    r = rec.records[-1]
    assert r.outcome == "transport_error" and KEY not in (r.error or "") and r.status is None


# ---------------------------------------------------------------- 6: request options

def test_6_request_option_reaches_plan_and_is_stripped(tmp_path, monkeypatch):
    from modellens import cli
    rec = Recorder(options=[click.Option(["--max-cost"], type=float, default=None)])
    monkeypatch.setattr(plugins, "active", lambda: [rec])
    group = cli.build_group([rec]) if hasattr(cli, "build_group") else None
    assert group is not None
    api = FakeAPI()
    monkeypatch.setattr(ep, "requests_transport", api)
    r = CliRunner().invoke(group, ["--db", str(tmp_path / "db.sqlite"), "probe", URL, "--model", "m", "--no-guardrails", "--max-cost", "0.5"])
    assert r.exit_code == 0, r.output
    assert rec.plans[0].options == {"recorder": {"max_cost": 0.5}}


@pytest.mark.parametrize("decls", [["--model"], ["-v"], ["--style"], ["--xmodel", "model"], ["--no-guardrails"]])
def test_6_m3_option_clash_refuses_the_plugin(monkeypatch, decls):
    from modellens import cli
    rec = Recorder(options=[click.Option(decls)])
    plugins._INFOS["recorder"] = plugins.Info(name="recorder", module="x")
    plugins._BY_OBJ[id(rec)] = plugins._INFOS["recorder"]
    cli.build_group([rec])
    assert plugins._INFOS["recorder"].status == "refused" and "option" in plugins._INFOS["recorder"].reason


# ---------------------------------------------------------------- 7: evidence namespace, method groups

def test_m4_reserved_prefixes_cover_every_core_source():
    root = Path(refine.__file__).resolve().parent
    seen = set()
    rx = re.compile(r"""(?:source=|src = |E\([^)\n]*?,\s*)f?["']([a-z][a-z0-9_.-]*):""")
    for f in [*root.rglob("*.py"), *(root.parent / "plugins").rglob("*.py")]:
        seen |= set(rx.findall(f.read_text()))
    plugin_shaped = {s for s in seen if re.fullmatch(r"[a-z][a-z0-9-]{1,23}", s)}
    assert plugin_shaped <= set(plugins.CORE_SOURCE_PREFIXES), plugin_shaped - set(plugins.CORE_SOURCE_PREFIXES)


@pytest.mark.parametrize("prefixes", [{"endpoint"}, {"Bad"}, {"a"}, {"x" * 30}, {"has.dot"}])
def test_7_bad_source_prefixes_refuse_the_plugin(monkeypatch, prefixes):
    import types
    obj = type("P", (), {"name": "pfx", "version": "1", "api": 2, "source_prefixes": prefixes})()
    mod = types.ModuleType("mll_toy_pfx")
    mod.plugin = obj
    monkeypatch.setitem(__import__("sys").modules, "mll_toy_pfx", mod)
    monkeypatch.setenv("MODELLENS_PLUGINS", "mll_toy_pfx")
    plugins._STATE["key"] = None
    assert obj not in plugins.discover(use_entry_points=False)


# ---------------------------------------------------------------- 18: redirects (fake transport; real sockets below)

def _redirecting(location, status=307):
    log = []

    def t(method, url, headers, body):
        log.append((method, url, dict(headers)))
        if len(log) == 1:
            return status, {"location": location}, {}
        return 200, {}, {"data": [{"id": "m"}]}
    return t, log


@pytest.mark.parametrize("loc,followed", [
    ("http://127.0.0.1:2/v1/models", False),          # other port
    ("https://127.0.0.1:1/v1/models", False),         # other scheme
    ("http://evil.example:1/v1/models", False),       # other host
    ("http://127.0.0.1:1/v1evil/models", False),      # r2: not under /v1 by segment
    ("http://127.0.0.1:1/other", False),              # leaves the base path
    ("/v1/models2", True), ("http://127.0.0.1:1/v1/models2", True)])
def test_18_redirects_same_origin_under_base_only(loc, followed):
    t, log = _redirecting(loc)
    c = ep.ChatClient(URL, "m", "openai", KEY, t)
    status, _, _ = c._http("GET", "/models", None)
    assert (len(log) == 2) is followed
    assert status == (200 if followed else 307)


@pytest.mark.parametrize("code", [301, 302, 303])
def test_m7_only_307_308_followed(code):
    t, log = _redirecting("/v1/models2", code)
    c = ep.ChatClient(URL, "m", "openai", KEY, t)
    assert c._http("GET", "/models", None)[0] == code and len(log) == 1


def test_m7_at_most_three_redirects():
    log = []

    def loop(method, url, headers, body):
        log.append(url)
        return 307, {"location": "/v1/models"}, {}
    c = ep.ChatClient(URL, "m", "openai", KEY, loop)
    assert c._http("GET", "/models", None)[0] == 307 and len(log) == 4


def test_18_requests_transport_does_not_follow_redirects_itself(monkeypatch):
    seen = {}

    class R:
        status_code, headers, text = 307, {"Location": "http://elsewhere/"}, ""
        raw = type("Raw", (), {"stream": lambda self, n, decode_content=True: iter([b""])})()   # v0.21.0: streamed

        def json(self):
            raise ValueError

        def close(self):
            pass
    monkeypatch.setattr(ep, "_session", lambda: _Sess(lambda *a, **kw: seen.update(kw) or R()))   # v0.52.0 (M3)
    status, headers, data = ep.requests_transport("GET", "http://127.0.0.1:1/v1/models", {}, None)
    assert seen["allow_redirects"] is False and status == 307
    assert seen["auth"] is ep._no_netrc and seen["timeout"] == 90 and seen["stream"] is True and "verify" not in seen and headers["location"] == "http://elsewhere/"


class _Sess:
    """v0.52.0: a stand-in for the session `endpoint._session` returns."""
    def __init__(self, fn):
        self.request = fn

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_m8_non_json_text_kept_to_64k(monkeypatch):
    class R:
        status_code, headers, text = 404, {}, "x" * 70000
        raw = type("Raw", (), {"stream": lambda self, n, decode_content=True: iter([b"x" * 70000])})()   # v0.21.0

        def json(self):
            raise ValueError

        def close(self):
            pass
    monkeypatch.setattr(ep, "_session", lambda: _Sess(lambda *a, **kw: R()))                    # v0.52.0 (M3)
    assert len(ep.requests_transport("GET", "http://h/v1/x", {}, None)[2]["_text"]) == 65536


# ---------------------------------------------------------------- r1: kept replies

def test_r1_first_eight_replies_kept_including_rejected_attempt(tmp_path):
    api, call = _rejecting_api()
    c = ep.ChatClient(URL, "gpt-4o-2024-08-06", "openai", None, call)
    ep.probe_metadata(c)
    for _ in range(10):
        c.chat("x", max_tokens=1)
    assert len(c.replies) == 8
    assert c.replies[0]["path"] == "/models" and c.replies[1]["status"] == 400
    assert "temperature" in c.replies[1]["text"]


def test_fld_unfollowed_redirect_fails_the_probe_with_a_clear_message(tmp_path):
    """Field trial 0.16.0: a stub that 307s everything to another port gave exit 0 and an empty profile."""
    def red(method, url, headers, body):
        return 307, {"location": "http://127.0.0.1:2" + url.split(":1", 1)[1]}, {"_text": ""}
    with pytest.raises(RuntimeError, match=r"HTTP 307.*not followed"):
        lens(tmp_path).probe(URL, "m", transport=red, guardrails=False)
