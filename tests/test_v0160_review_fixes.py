# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.16.0 work-review fixes F1-F11 and notes N1, N2, N5."""
from __future__ import annotations

import contextvars
import json
import threading

import click
import pytest
from click.testing import CliRunner

from modellens import cli, hooks, plugin_api, plugins, refine, service_probes as sp
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence
from modellens.service import ModelLens
from modellens.testing import FakeAPI
from root_paths_off import _pre_0560_root_paths  # noqa: F401,E402  (recorded exception v0.56.0)

URL = "http://127.0.0.1:1/v1"
ODD_KEY = "mysecretkeyvalue-ABCDEFGH"          # no known key shape: only the literal key can find it


class Rec:
    name, version, api = "rec", "1", 2

    def __init__(self, veto=None, after_boom=False):
        self.plans, self.records, self.veto, self.after_boom = [], [], veto, after_boom

    def before_requests(self, plan):
        self.plans.append(plan)
        if self.veto:
            raise plugin_api.Veto(self.veto)

    def after_request(self, r):
        self.records.append(r)
        if self.after_boom:
            raise RuntimeError("x")


@pytest.fixture
def plug(monkeypatch):
    def install(obj):
        monkeypatch.setattr(plugins, "active", lambda: [obj])
        return obj
    return install


def lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


def reply(text, status=404, headers=None, probe="not_found"):
    return {probe: [{"method": "GET", "path": "/x", "status": status, "headers": headers or {}, "text": text}]}


def make_bundle(replies, key=ODD_KEY, contributor=None):
    return sp.bundle(replies, base_url="http://127.0.0.1:1/v1", api_style="openai", model="m", key=key, matched=[],
                     softmatched=[], contributor=contributor, mll_version="t")


# ---------------------------------------------------------------- F1: scrub before cut; key prefixes at cut ends

@pytest.mark.parametrize("cut", [16384, ep.TEXT_CAP])
def test_F1_key_straddling_a_cut_leaves_no_prefix(cut):
    for k in range(4, len(ODD_KEY)):
        text = "x" * (cut - k) + ODD_KEY + " tail"
        if cut == ep.TEXT_CAP:
            text = text[:ep.TEXT_CAP]           # what the transport kept
        out = json.dumps(make_bundle(reply(text)))
        assert ODD_KEY[:k] not in out, k


def test_F1_final_check_refuses_a_surviving_key_prefix(monkeypatch):
    monkeypatch.setattr(sp, "_scrub_text", lambda text, ctx: text)
    with pytest.raises(sp.BundleRefused):
        make_bundle(reply("prefix " + ODD_KEY[:10] + " tail"))


# ---------------------------------------------------------------- F2: service-probe claims join the contradiction filter

# ---------------------------------------------------------------- F3: a transport error on one service probe

def test_F3_transport_error_on_a_service_probe_is_recorded_and_the_probe_goes_on(tmp_path):
    def api(method, url, headers, body):
        if "mll-service-probe-not-found" in url:
            raise ConnectionResetError("reset by peer")
        if method == "GET" and not url.endswith("/models"):
            return 404, {}, {"_text": "nope"}
        return FakeAPI()(method, url, headers, body)
    p, d = lens(tmp_path).probe(URL, "gpt-4o-2024-08-06", transport=api, guardrails=False, intensity=2)
    assert p.get("identity.name") and d["service_probe"]["errors"] == 1


# ---------------------------------------------------------------- F4: redirects checked on the prepared URL

@pytest.mark.parametrize("loc", ["/v1/%2e%2e/%2e%2e/secret/models", "/v1/%2E%2E/x", "/v1/a/%2e%2e/%2e%2e/x"])
def test_F4_encoded_dot_redirects_are_not_followed(loc):
    log = []

    def t(method, url, headers, body):
        log.append(url)
        return (307, {"location": loc}, {}) if len(log) == 1 else (200, {}, {"data": []})
    c = ep.ChatClient(URL, "m", "openai", "k" * 20, t)
    assert c._http("GET", "/models", None)[0] == 307 and len(log) == 1


# ---------------------------------------------------------------- F5: help flags

@pytest.mark.parametrize("decl", [["-h"], ["--help"]])
def test_F5_help_flags_cannot_be_taken(decl, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)       # v0.33.1: `probe --help` runs the group callback (./modellens.db)
    rec = type("P", (), {"name": "helpy", "api": 2, "request_options": lambda self: [click.Option(decl, is_flag=True)]})()
    plugins._INFOS["helpy"] = plugins.Info(name="helpy", module="x")
    plugins._BY_OBJ[id(rec)] = plugins._INFOS["helpy"]
    g = cli.build_group([rec])
    assert plugins._INFOS["helpy"].status == "refused"
    assert CliRunner().invoke(g, ["probe", "--help"]).exit_code == 0


# ---------------------------------------------------------------- F6: doctor prints notes

def test_F6_doctor_prints_plugin_notes(monkeypatch, tmp_path):
    info = plugins.Info(name="old", module="m", notes=["declares api 1: v2 hook(s) before_requests ignored"])
    monkeypatch.setattr(plugins, "report", lambda: [info.as_dict()])
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "d.db"), "doctor"])
    assert "declares api 1: v2 hook(s) before_requests ignored" in r.output


# ---------------------------------------------------------------- F7: Location query, x-litellm values

def test_F7_location_query_and_litellm_values_do_not_survive():
    b = make_bundle(reply("x", 307, {"location": "/v1/next?token=SECRET999#frag", "x-litellm-key-alias": "team-42-prod"}))
    text = json.dumps(b)
    assert "SECRET999" not in text and "frag" not in text and "team-42-prod" not in text


# ---------------------------------------------------------------- F8: id shapes, contributor e-mail

def test_F8_fine_tune_ids_do_not_refuse_the_bundle():
    models = json.dumps({"data": [{"id": "ft:gpt-4o:org:proj:abc123"}, {"id": "a:b:c:d"}]}, separators=(",", ":"))
    b = make_bundle({"models": [{"method": "GET", "path": "/models", "status": 200, "headers": {}, "text": models}]})
    assert b["replies"][0]["models"]["count"] == 2


def test_F8_contributor_with_an_email_is_refused_up_front():
    with pytest.raises(ValueError, match="contributor"):
        make_bundle(reply("x"), contributor="Jane <jane@example.org>")


# ---------------------------------------------------------------- F9: jobs keep the command context

def test_F9_job_threads_keep_the_command_context(tmp_path, plug):
    rec = plug(Rec())
    lz = lens(tmp_path)
    done = threading.Event()

    def work():
        ep.ChatClient(URL, "m", "openai", None, FakeAPI()).chat("hi", max_tokens=1)
        done.set()
    with hooks.command("toyjob", None):
        lz.jobs.submit("j1", work)
    assert done.wait(10)
    assert rec.records and rec.records[-1].command == "toyjob"


# ---------------------------------------------------------------- F10: library warnings once per process

def test_F10_library_after_request_failure_warns_once(plug, capsys, monkeypatch):
    monkeypatch.setattr(hooks, "_LIBRARY_WARNED", set())
    plug(Rec(after_boom=True))
    c = ep.ChatClient(URL, "m", "openai", None, FakeAPI())
    for _ in range(3):
        c.chat("hi", max_tokens=1)
    assert capsys.readouterr().err.count("failed in after_request") == 1


# ---------------------------------------------------------------- F11: missing tests

def test_F11_rest_veto_is_409(tmp_path, plug, monkeypatch):
    from starlette.testclient import TestClient
    from modellens.api import create_app
    plug(Rec(veto="no"))
    api = FakeAPI()
    monkeypatch.setattr(ep, "requests_transport", api)
    c = TestClient(create_app(lens(tmp_path)))
    r = c.post("/probe", json={"base_url": URL, "model": "m"})
    assert r.status_code == 409 and "refused by plugin rec" in r.json()["error"] and api.log == []


def test_F11_shell_confirm_only_on_a_terminal(tmp_path, plug, monkeypatch):
    from modellens import shell
    rec = plug(Rec())
    monkeypatch.setattr(ep, "requests_transport", FakeAPI())
    lz = lens(tmp_path)
    sh = shell.Shell(lz, group=cli.build_group([rec]))
    sh.execute(f"probe {URL} --model m --no-guardrails")
    assert rec.plans[-1].confirm is None                       # resource files / piped input
    sh.confirm = lambda q: True                                # what loop() sets on a terminal
    sh.execute(f"probe {URL} --model m --no-guardrails")
    assert rec.plans[-1].confirm is not None and rec.plans[-1].confirm("ok?") is True


def test_F11_real_socket_redirect_keeps_the_key_home(tmp_path):
    import http.server
    hits = {"second": 0, "keyed": 0}

    class Second(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits["second"] += 1
            hits["keyed"] += bool(self.headers.get("x-api-key") or self.headers.get("authorization"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")
        do_POST = do_GET

        def log_message(self, *a):
            pass
    s2 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Second)
    port2 = s2.server_address[1]

    class First(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(307)
            self.send_header("location", f"http://127.0.0.1:{port2}{self.path}")
            self.end_headers()
        do_POST = do_GET

        def log_message(self, *a):
            pass
    s1 = http.server.ThreadingHTTPServer(("127.0.0.1", 0), First)
    for s in (s1, s2):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        for style in ("openai", "anthropic"):
            base = f"http://127.0.0.1:{s1.server_address[1]}" + ("/v1" if style == "openai" else "")
            c = ep.ChatClient(base, "m", style, "sk-socket-0123456789abcdef", ep.requests_transport)
            assert c._http("GET", "/models", None)[0] == 307
            assert c.chat("hi", max_tokens=1).status == 307
    finally:
        s1.shutdown(); s2.shutdown(); s1.server_close(); s2.server_close()
    assert hits == {"second": 0, "keyed": 0}


# ---------------------------------------------------------------- N1, N2, N5

def test_N1_api_calls_count_includes_service_probes(tmp_path):
    from test_service_probes import ProbeAPI
    _, d0 = lens(tmp_path).probe(URL, "gpt-4o-2024-08-06", transport=ProbeAPI(), guardrails=False)
    (tmp_path / "b").mkdir()
    _, d2 = lens(tmp_path / "b").probe(URL, "gpt-4o-2024-08-06", transport=ProbeAPI(), guardrails=False, intensity=2)
    assert d2["calls"] - d0["calls"] == sp.count(2, "openai") + len(sp.keyless_probes(sp.load(), 2, "openai"))  # 0.21.0


def test_N5_salt_is_never_read_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "h"))
    monkeypatch.delenv("MODELLENS_KEY_ALIAS", raising=False)
    out = []
    ts = [threading.Thread(target=lambda: out.append(hooks.key_alias("sk-race-0123456789abcdef"))) for _ in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(set(out)) == 1 and len((tmp_path / "h" / "key-alias-salt").read_bytes()) == 32


@pytest.mark.quiet
def test_bundle_scrubbing_is_fast_on_64k():
    import time
    t0 = time.perf_counter()
    make_bundle(reply("x" * ep.TEXT_CAP))
    make_bundle(reply("a.b-c_d" * 9000))
    assert time.perf_counter() - t0 < 2.0


# ---------------------------------------------------------------- R1 (re-check): a paid-for run is never thrown away

def test_R1_bad_contributor_or_folder_fails_before_any_request(tmp_path):
    api = FakeAPI()
    with pytest.raises(ValueError, match="contributor"):
        lens(tmp_path).probe(URL, "m", transport=api, guardrails=False, contribute=str(tmp_path),
                             contributor="a@b.example")
    with pytest.raises(FileNotFoundError):
        lens(tmp_path).probe(URL, "m", transport=api, guardrails=False,
                             contribute=str(tmp_path / "missing"))
    assert api.log == []


def test_R1_refused_bundle_keeps_the_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(sp, "_scrub_text", lambda text, ctx: text)
    out = tmp_path / "b"
    out.mkdir()

    def api(method, url, headers, body):
        if method == "GET" and not url.endswith("/models"):
            return 404, {}, {"_text": "contact jane@example.org"}
        return FakeAPI()(method, url, headers, body)
    lz = lens(tmp_path)
    with pytest.raises(sp.BundleRefused, match="profile saved"):
        lz.probe(URL, "gpt-4o-2024-08-06", transport=api, guardrails=False, intensity=2,
                 contribute=str(out))
    assert lz.store.list() and list(out.iterdir()) == []
