# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.59.0: API routes besides chat (Responses, Decisions, Audio, Realtime, Live, Embeddings, Images, Moderations)."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from modellens import api_routes as ar
from modellens import cli, hooks, refine, schemas
from modellens import service_probes as sp
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target
from modellens.testing import FakeAPI

KEY = "sk-routes-0123456789abcdefghij"
BASE = "https://api.example.com/v1"
SHIPPED = {"responses": ("POST", "/responses"), "decisions": ("POST", "/decisions"),
           "audio_transcriptions": ("POST", "/audio/transcriptions"),
           "audio_translations": ("POST", "/audio/translations"), "audio_speech": ("POST", "/audio/speech"),
           "realtime": ("WEBSOCKET", "/realtime"), "live": ("WEBSOCKET", "/live"), "embeddings": ("POST", "/embeddings"),
           "images": ("POST", "/images/generations"), "moderations": ("POST", "/moderations")}
N = len(SHIPPED) + 2        # + the control request and the handshake control


class RoutedAPI(FakeAPI):
    """FakeAPI that serves some routes: a POST with an unusable body answers 400, a handshake to a served WebSocket
    route 101 with a valid accept (what `wshandshake` returns), anything unknown 404 (OpenAI's own shapes)."""

    def __init__(self, routes=("responses", "embeddings", "realtime", "moderations"), unknown=404, **kw):
        super().__init__(**kw)
        self.served_routes = {SHIPPED[r][1] for r in routes}
        self.unknown = unknown
        self.route_log = []

    def __call__(self, method, url, headers, body, **kw):
        path = url[len(BASE):]
        if path in {p for _, p in SHIPPED.values()} or path == ar.CONTROL_PATH:
            self.route_log.append((method, path, body, dict(headers or {})))
            if path in self.served_routes:
                if method == "WEBSOCKET":
                    return 101, {"upgrade": "websocket", "server": "stub-ws",
                                 "sec-websocket-protocol": "realtime"}, {"accept": "valid"}
                return 400, {}, {"error": {"message": "you must provide a model parameter"}}
            return self.unknown, {}, ({"accept": None} if method == "WEBSOCKET" else
                                      {"error": {"message": f"Invalid URL ({method} {path})"}})
        return super().__call__(method, url, headers, body)


# ---------------------------------------------------------------- the shipped file
def test_shipped_routes_cover_the_screenshot():
    spec = sp.load()
    assert {r.id: (r.method, r.path) for r in spec.api_routes} == SHIPPED
    # chat completions is the sampling check's: never a route of its own
    assert all(r.path != "/chat/completions" for r in spec.api_routes)


@pytest.mark.parametrize("entry, why", [
    ({"id": "x", "path": "/x", "method": "PUT", "label": "X"}, "method"),
    ({"id": "x", "path": "/models/x", "method": "GET", "label": "X"}, "another stage"),
    ({"id": "x", "path": "/chat/completions", "method": "POST", "label": "X"}, "another stage"),
    ({"id": "control", "path": "/x", "method": "GET", "label": "X"}, "id"),
    ({"id": "x", "path": "/a/../b", "method": "GET", "label": "X"}, "segment"),
    ({"id": "x", "path": "https://evil/x", "method": "GET", "label": "X"}, "path"),
    ({"id": "x", "path": "/x", "method": "GET"}, "entry holds"),
    ({"id": "x", "path": "/x", "method": "GET", "label": "X", "body": {"a": 1}}, "entry holds"),
])
def test_bad_entries_are_refused(entry, why):
    with pytest.raises(ar.ApiRouteError, match=why):
        ar.validate([entry])


def test_duplicates_refused_and_file_level_error():
    e = {"id": "x", "path": "/x", "method": "GET", "label": "X"}
    with pytest.raises(ar.ApiRouteError, match="duplicate ids"):
        ar.validate([e, {**e, "path": "/y"}])
    with pytest.raises(ar.ApiRouteError, match="duplicate paths"):
        ar.validate([e, {**e, "id": "y"}])
    with pytest.raises(sp.SignatureFileError, match="api_routes"):
        sp.validate({"version": 1, "probes": [], "matches": [], "api_routes": [{**e, "method": "DELETE"}]})


# ---------------------------------------------------------------- classification and plan
@pytest.mark.parametrize("status, control, cls", [
    (400, 404, "present"), (422, 404, "present"), (415, None, "present"), (426, 404, "present"),
    (405, 404, "present"), (200, 404, "present"), (404, 404, "not found"), (410, 400, "not found"),
    (400, 400, "inconclusive"), (401, 404, "auth required"), (403, 403, "inconclusive"), (403, 404, "auth required"),
    (429, 404, "rate limited"), (500, 404, "error"), (302, 404, "redirect"), (None, 404, "no reply"),
    (True, 404, "no reply"), ("400", 404, "no reply"),
])
def test_classify(status, control, cls):
    assert ar.classify(status, control) == cls


def test_plan_only_openai_keyed_intensity_2():
    routes = sp.load().api_routes
    pl = ar.plan(routes, BASE, "openai", 2, keyed=True)
    assert len(pl) == N and pl[0].id == ar.CONTROL_ID
    ids = [p.id for p in pl]
    assert ids.index(ar.WS_CONTROL_ID) == ids.index("realtime") - 1           # right before the first handshake
    ws_ctl = pl[ids.index(ar.WS_CONTROL_ID)]
    assert (ws_ctl.method, ws_ctl.path) == ("WEBSOCKET", "/v1" + ar.CONTROL_PATH)
    assert [p.path for p in pl[1:] if p.id != ar.WS_CONTROL_ID] == ["/v1" + SHIPPED[r.id][1] for r in routes]
    assert all(p.url.startswith(BASE + "/") for p in pl)
    assert ar.plan(routes, BASE, "openai", 1, keyed=True) == []
    assert ar.plan(routes, BASE, "openai", 9, keyed=False) == []
    for style in ("anthropic", "responses", "gemini", "ollama"):
        assert ar.plan(routes, BASE, style, 9, keyed=True) == []
    assert ar.count(routes, "http://user:pw@host:8000", "openai", 2, True) == N
    assert all("user" not in p.url for p in ar.plan(routes, "http://user:pw@host:8000", "openai", 2, True))


# ---------------------------------------------------------------- the stage
def _run(api):
    c = ep.client_for(BASE, "m", "openai", KEY, api)
    rows, det = ar.run(c, ar.plan(sp.load().api_routes, BASE, "openai", 2, True))
    return c, rows, det


def test_run_classifies_and_sends_nothing_to_generate_from():
    api = RoutedAPI()
    c, rows, det = _run(api)
    assert {r["route"]: r["class"] for r in rows} == {
        "responses": "present", "decisions": "not found", "audio_transcriptions": "not found",
        "audio_translations": "not found", "audio_speech": "not found", "realtime": "present", "live": "not found",
        "embeddings": "present", "images": "not found", "moderations": "present"}
    assert det["sent"] == N and det["control"] == 404 and c.route_sent == N
    assert api.route_log[0][1] == ar.CONTROL_PATH
    for method, _, body, headers in api.route_log:
        assert body == ({} if method == "POST" else None)            # never a model, prompt or input
        assert headers.get("authorization") == f"Bearer {KEY}"
    assert c.replies == []                                              # never seen by the service probes


def test_a_host_answering_everything_alike_is_inconclusive():
    _, rows, det = _run(RoutedAPI(routes=(), unknown=400))
    assert {r["class"] for r in rows} == {"inconclusive"}
    assert any("unknown path answered HTTP 400" in n for n in det["notes"])


def test_429_ends_the_stage():
    class Limited(RoutedAPI):
        def __call__(self, method, url, headers, body, **kw):
            if url.endswith("/decisions"):
                self.route_log.append((method, url, body, headers))
                return 429, {}, {}
            return super().__call__(method, url, headers, body)
    _, rows, det = _run(Limited())
    assert [r["route"] for r in rows] == ["responses", "decisions"] and rows[-1]["class"] == "rate limited"
    assert det["sent"] == 3 and "9 route(s) not sent" in det["notes"][0]


def test_transport_error_is_no_reply_and_plan_only_is_never_swallowed(monkeypatch):
    def boom(method, url, headers, body, **kw):
        raise ConnectionError("reset")
    _, rows, _ = _run(boom)
    assert {r["class"] for r in rows} == {"no reply"} and len(rows) == N - 2
    c = ep.client_for(BASE, "m", "openai", KEY, boom)
    monkeypatch.setattr(hooks, "plan_only", lambda: True)
    with pytest.raises(hooks.PlanOnlyBreach):
        ar.run(c, ar.plan(sp.load().api_routes, BASE, "openai", 2, True))


# ---------------------------------------------------------------- the probe
def test_detect_endpoint_runs_the_stage_at_intensity_2_only():
    api = RoutedAPI(served="m")
    ev, d = ep.detect_endpoint(BASE, "m", "openai", KEY, False, api, intensity=2)
    (e,) = [e for e in ev if e.field == ar.FIELD]
    assert e.source == ar.SOURCE and len(e.value) == N - 2
    assert e.note.startswith("present: Responses, Realtime (WebSocket), Embeddings, Moderations; not found: Decisions")
    assert d["api_routes"]["sent"] == N
    api1 = RoutedAPI(served="m")
    ev1, d1 = ep.detect_endpoint(BASE, "m", "openai", KEY, False, api1, intensity=1)
    assert not any(e.field == ar.FIELD for e in ev1) and "api_routes" not in d1 and api1.route_log == []


def test_plan_line_and_stages_count_the_routes():
    spec = sp.load()
    exp = ep.probe_expected(spec, "openai", False, 2, 0, False, routes=N)
    assert exp[ep.ROUTES_STAGE] == (N, str(N))
    assert list(exp).index(ep.ROUTES_STAGE) == list(exp).index("service probes") + 1
    st = {s.name: s for s in ep.probe_stages(False, "openai", 3, routes=N)}
    assert (st[ep.ROUTES_STAGE].requests_min, st[ep.ROUTES_STAGE].requests_max) == (N, N)
    assert ep.ROUTES_STAGE not in ep.probe_expected(spec, "openai", False, 2, 0, False)


# ---------------------------------------------------------------- store, refine, show
@pytest.fixture
def lens_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    from modellens.service import ModelLens
    lens = ModelLens(str(tmp_path / "db.sqlite"))
    yield lens
    lens.close()


def _rows(cls):
    return [{"route": "embeddings", "label": "Embeddings", "method": "POST", "path": "/v1/embeddings", "status": 400,
             "class": cls}]


def test_upsert_keeps_rows_until_a_probe_sends_the_stage(lens_tmp):
    t = Target(kind="endpoint", location=BASE, model_hint="m", api_style="openai")
    name = Evidence(field="identity.name", value="m", confidence=0.5, source="probe:x")
    p = lens_tmp._upsert(t, [name, *ar.evidence(_rows("present"), {})])
    p = lens_tmp._upsert(t, [name])
    assert p.get(ar.FIELD)[0]["class"] == "present"
    p = lens_tmp._upsert(t, ar.evidence(_rows("not found"), {}))
    assert p.get(ar.FIELD)[0]["class"] == "not found"
    assert sum(1 for e in p.evidence if e.source == ar.SOURCE) == 1


def test_refine_refuses_and_registrations(lens_tmp, tmp_path):
    t = Target(kind="endpoint", location=BASE, model_hint="m", api_style="openai")
    p = lens_tmp._upsert(t, ar.evidence(_rows("present"), {}))
    lens_tmp.close()
    for args in (["--set", "deployment.api_routes=x"], ["--unset", "deployment.api_routes"]):
        r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "refine", p.id, *args])
        assert r.exit_code == 2, r.output
    assert refine.API_ROUTES in refine.MEASURED_ONLY and ar.FIELD in refine.LATEST_WINS
    assert ar.FIELD in schemas.PROFILE_FIELDS and ("deployment", "api_routes") in cli.SKIP_IN_TABLE


def test_show_block():
    rows = [*_rows("present"), {"route": "live", "label": "Live (WebSocket)", "method": "WEBSOCKET",
                                "path": "/v1/live", "status": 404, "class": "not found"},
            {"route": "realtime", "label": "Realtime (WebSocket)", "method": "WEBSOCKET", "path": "/v1/realtime",
             "status": 101, "class": "present",
             "websocket": {"accept": "valid", "subprotocol": "realtime", "server": "stub\x1b"}},
            {"route": "decisions", "label": "Decisions\x1b[2J", "method": "POST", "path": "/v1/decisions",
             "status": None, "class": "no reply"}]
    assert ar.line(rows) == ["  api routes:",
                             "    present: Embeddings (POST /v1/embeddings, HTTP 400), Realtime (WebSocket) "
                             "(WEBSOCKET /v1/realtime, HTTP 101, subprotocol realtime, server stub\\x1b)",
                             "    not found: Live (WebSocket) (WEBSOCKET /v1/live, HTTP 404)",
                             "    no reply: Decisions\\x1b[2J (POST /v1/decisions)"]
    assert ar.line(None) == [] and ar.line([]) == [] and ar.line("x") == []
