# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.33.0: free models across providers (by
M1-M9, m, of S3 and O-R/O-P; A10 is mll-gui's).

Offline: every reply comes from `scripts/test_server.py`'s FREE_MODES (copies of the R0 record
tests/fixtures/fld/records/free-2026-11-27), in process, one stub app per source behind its own loopback port (the
MODELLENS_FREE_*_URL overrides of). Every test has its own MODELLENS_HOME.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from click.testing import CliRunner

import stub_harness as rc
from modellens import cli, hooks, refine
from modellens import free as fr
from modellens.detectors import endpoint as ep
from modellens.free import link as flink
from modellens.free import sources as fsrc
from modellens.free import store as fst
from modellens.free import tiers as ftiers
from modellens.free import views as fviews
from modellens.refdata import store as rs
from modellens.refdata import validate as rv
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[1]
TS = rc.test_server()
FIX = ROOT / "tests" / "fixtures" / "free"
GOLDEN = ROOT / "tests" / "golden" / "free-check-v0.33.0.json"
PORTS = {"openrouter": 9101, "hf-router": 9102, "deepinfra": 9103, "sambanova": 9104}
ENV = {"openrouter": "MODELLENS_FREE_OPENROUTER_URL", "hf-router": "MODELLENS_FREE_HF_ROUTER_URL",
       "deepinfra": "MODELLENS_FREE_DEEPINFRA_URL", "sambanova": "MODELLENS_FREE_SAMBANOVA_URL"}
MODES = {"openrouter": "free-openrouter", "hf-router": "free-hf", "deepinfra": "free-deepinfra",
         "sambanova": "free-sambanova"}
OR_BASE = f"http://127.0.0.1:{PORTS['openrouter']}/v1"
NV = "nvidia/nemotron-3.5-lightning:free"
RECORDED_FREE = 11
KEY = "sk-free-test-0123456789abcdef"


def base(src: str) -> str:
    return f"http://127.0.0.1:{PORTS[src]}/v1"


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    for src, var in ENV.items():
        monkeypatch.setenv(var, base(src))
    monkeypatch.delenv("MODELLENS_FREE_TIERS_FILE", raising=False)
    rs._CACHE.clear()
    yield tmp_path / "home"
    rs._CACHE.clear()


@pytest.fixture
def lens(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lz
    lz.close()


class Stubs:
    """One in-process stub app per port; `log` = (method, url, headers, body) of every request."""

    def __init__(self, modes: dict | None = None, bodies: dict | None = None):
        from starlette.testclient import TestClient
        self.log: list = []
        self.bodies = bodies or {}            # {(port, path): (status, doc)} served instead of the stub
        m = {**MODES, **(modes or {})}
        self.apps = {PORTS[s]: TestClient(TS.make_stub_app(mode=m[s], max_requests=5000)) for s in PORTS}

    def __call__(self, method, url, headers, body, max_bytes=ep.MAX_LISTING_BYTES, **kw):
        self.log.append((method, url, dict(headers), body))
        u = urlsplit(url)
        if (u.port, u.path) in self.bodies:
            status, doc = self.bodies[(u.port, u.path)]
            raw = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
            raw, cut = raw[:max_bytes], len(raw) > max_bytes
            return status, {}, ep.parse_body(raw, cut)
        r = self.apps[u.port].request(method, u.path, json=body, headers=headers)
        raw, cut = ep.read_capped(iter([r.content[i:i + 65536] for i in range(0, len(r.content), 65536)]), max_bytes)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)

    def urls(self, port=None):
        return [u for _, u, _, _ in self.log if port is None or urlsplit(u).port == port]


def run(lz, *args, **kw):
    return CliRunner().invoke(cli.main, list(args), obj=lz, catch_exceptions=False, **kw)


def offers(source=None, status="current"):
    return [o for o in fst.read()[1] if (source is None or o["source"] == source)
            and (status is None or o["status"] == status)]


def snapshot(home: Path, db: Path) -> dict:
    out = {}
    for p in [*sorted(home.rglob("*")), *sorted(db.parent.glob(db.name + "*"))] if home.exists() else []:
        if p.is_file():
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


# ---------------------------------------------------------------- A1: stubs fill the store; plan-only
def test_a1_update_fills_free_offer_from_the_recorded_listings(home, lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)          # minor m: keyless GETs carry no credential even so
    stubs = Stubs()
    doc = lens.free_update(transport=stubs)
    assert [(r["source"], r["status"]) for r in doc["sources"]] == [
        ("openrouter", "ok"), ("hf-router", "ok"), ("deepinfra", "ok"), ("sambanova", "ok"), ("tiers", "ok")]
    # 1 listing + 1 providers + 11 endpoint lists, then 1 GET each (recorded shape: 16 in all)
    assert doc["requests"] == 16 == len(stubs.log)
    assert all(m == "GET" for m, *_ in stubs.log)
    for _, _, headers, _ in stubs.log:
        low = {k.lower() for k in headers}
        assert not low & {"authorization", "x-api-key", "cookie"}
    path = home / "free.sqlite"                          # fix round R2: a file of its own
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not (home / "refdata.sqlite").exists()
    orr = offers("openrouter")
    assert len({o["model"] for o in orr}) == RECORDED_FREE + 1                      # + openrouter/free (router)
    assert {(o["model"], o["provider"], o["pin"]) for o in orr if o["model"] in (
        "inclusionai/ling-3.2-flash:free", "baidu/ernie-5.5-flash-preview:free")} == {
        ("inclusionai/ling-3.2-flash:free", "Ant Digital", "antdigital"),
        ("baidu/ernie-5.5-flash-preview:free", "Baidu", "baidu")}
    router = next(o for o in orr if o["model"] == "openrouter/free")
    assert (router["basis"], router["provider"]) == ("router", fr.ROUTER_PROVIDER)
    assert not any("lyria" in o["model"] for o in orr)
    hf = {(o["provider"], o["basis"]) for o in offers("hf-router")}
    assert hf == {("DeepInfra", "flag"), ("Io Net", "price_zero")}
    assert [(o["model"], o["basis"]) for o in offers("deepinfra")] == [(TS.FREE_SYNTH_IDS["free-deepinfra"],
                                                                         "price_zero")]
    assert [o["model"] for o in offers("sambanova")] == [TS.FREE_SYNTH_IDS["free-sambanova"]]
    out = run(lens, "free", "list").output
    assert NV in out and "[openrouter] Nvidia, free_id" in out and "Source: OpenRouter" in out
    assert "may log or train on prompts" in out


def test_a1_plan_only_sends_nothing_and_writes_no_file(home, lens, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("plan-only sent a request")
    monkeypatch.setattr(ep, "requests_transport", boom)
    r = run(lens, "free", "update", "--plan-only")
    assert r.exit_code == 0, r.output
    assert "[free:openrouter 13–252]" in r.output and "[free:hf-router 1]" in r.output
    assert "credentials: none (free listings need none)" in r.output and "plan only: nothing was sent" in r.output
    doc = json.loads(run(lens, "free", "update", "--plan-only", "--json").output)
    spans = [(t["stages"][0]["name"], t["requests_min"], t["requests_max"]) for t in doc["targets"]]
    assert spans == [("free:openrouter", 13, 252), ("free:hf-router", 1, 1), ("free:deepinfra", 1, 1),
                     ("free:sambanova", 1, 1)]
    assert all(t["credentials"]["sent"] is False for t in doc["targets"])
    assert not (home / "refdata.sqlite").exists() and not list(home.glob("refdata*")) and not list(home.glob("free*"))


def test_m_plan_only_writes_nothing_from_an_existing_home(home, lens, tmp_path, monkeypatch):
    lens.free_update(transport=Stubs())
    before = snapshot(home, tmp_path / "db.sqlite")
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    assert run(lens, "free", "update", "--plan-only").exit_code == 0
    r = run(lens, "free", "check", NV, "--plan-only")
    assert r.exit_code == 0, r.output
    assert "plan: free check: 1 request [free:check 1]" in r.output
    assert snapshot(home, tmp_path / "db.sqlite") == before


def test_plan_count_comes_from_the_last_good_update(home, lens):
    lens.free_update("openrouter", transport=Stubs({"openrouter": "free-or-30"}))
    r = run(lens, "free", "update", "--source", "openrouter", "--plan-only")
    assert "[free:openrouter 32–252]" in r.output


def test_m2_request_commands_are_marked():
    from modellens.plugin_api import command_tree
    cmds = {tuple(c["path"]): c for g in command_tree() for c in g["commands"]}
    assert cmds[("free", "update")]["sends_requests"] and cmds[("free", "check")]["sends_requests"]
    assert not any(cmds[("free", n)]["sends_requests"] for n in ("list", "show", "status"))


# ---------------------------------------------------------------- A2: the openrouter free rule
def test_a2_free_rule_on_the_recorded_and_edge_entries(home, lens):
    doc = lens.free_update("openrouter", transport=Stubs({"openrouter": "free-or-edge"}))
    r = doc["sources"][0]
    assert r["status"] == "ok"
    assert any(f"{TS.FREE_EDGE[0]}: a `:free` id with a non-zero price; not counted" == n for n in r["notes"])
    assert "2 zero-priced entries not counted (no `:free` id)" in r["notes"]          # the two Lyria entries
    models = {o["model"] for o in offers("openrouter")}
    assert TS.FREE_EDGE[0] not in models and TS.FREE_EDGE[1] not in models
    per = {}
    for o in offers("openrouter"):
        per.setdefault(o["model"], []).append(o["provider"])
    assert all(len(v) == 1 for v in per.values())                    # one provider each from the endpoint stub
    assert per[NV] == ["Nvidia"]


# ---------------------------------------------------------------- A3 (of S3): the guard, a stop
def test_a3_every_free_model_gets_its_provider(home, lens):
    stubs = Stubs({"openrouter": "free-or-30"})
    lens.free_update("openrouter", transport=stubs)
    assert len(stubs.log) == 32
    rows = offers("openrouter")
    assert len([o for o in rows if o["basis"] == "free_id"]) == 30
    assert not any(o["provider"].startswith(fr.NOT_CHECKED) for o in rows)


def test_a3_more_free_models_than_the_guard_reads_none(home, lens, monkeypatch):
    lens.free_update("openrouter", transport=Stubs())
    before = offers("openrouter")
    stubs = Stubs({"openrouter": "free-or-251"})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    r = run(lens, "free", "update", "--source", "openrouter", "--no-chat-check")    # v0.54.0: listing GETs only
    assert r.exit_code == 1
    assert "listing names 251 free models, more than 250; not read" in r.output
    assert len(stubs.log) == 1                    # the listing only (/providers is not fetched)
    assert offers("openrouter") == before


def test_a3_429_on_the_fifth_endpoints_get_keeps_the_earlier_providers(home, lens, monkeypatch):
    lens.free_update("openrouter", transport=Stubs())
    con = fst.connect_rw()
    con.execute("UPDATE free_offer SET last_checked = '2026-11-01T00:00:00+00:00'")    # an earlier update
    con.commit()
    con.close()
    first = {(o["model"], o["provider"]): o for o in offers("openrouter")}
    monkeypatch.setattr(ep, "requests_transport", Stubs({"openrouter": "free-or-429at5"}))
    r = run(lens, "free", "update", "--source", "openrouter")
    assert r.exit_code == 1 and "stopped early" in r.output and "HTTP 429" in r.output
    now = {(o["model"], o["provider"]): o for o in offers("openrouter")}
    assert set(now) == set(first)                                  # nothing gone, nothing "not checked"
    reached = [k for k in now if now[k]["last_checked"] != first[k]["last_checked"]]
    assert len([k for k in reached if k[1] != fr.ROUTER_PROVIDER]) == 4
    st = fviews.status_doc()["sources"][0]
    assert st["ok"] is False and "HTTP 429" in st["note"]


def test_a3_429_without_earlier_rows_marks_not_checked(home, lens):
    doc = lens.free_update("openrouter", transport=Stubs({"openrouter": "free-or-429at5"}))
    assert doc["sources"][0]["status"] == "stopped"
    nc = [o for o in offers("openrouter") if o["provider"] == f"{fr.NOT_CHECKED} (stopped at HTTP 429)"]
    assert len(nc) == RECORDED_FREE - 4


def test_a3_a_get_past_the_guard_raises_and_stores_nothing(home, lens, monkeypatch):
    monkeypatch.setattr(fsrc, "expected_requests", lambda name, prev: (1, 5))
    stubs = Stubs()
    doc = lens.free_update("openrouter", transport=stubs)
    assert doc["sources"][0]["status"] == "failed" and "RequestBudget" in doc["sources"][0]["note"]
    assert len(stubs.log) == 5 and offers("openrouter") == []


# ---------------------------------------------------------------- A4: failures keep the last good rows
@pytest.mark.parametrize("mode", ["free-malformed", "free-429", "free-500", "free-redirect"])
def test_a4_failure_skips_the_source_whole(home, lens, monkeypatch, mode):
    lens.free_update("sambanova", transport=Stubs())
    before = offers("sambanova")
    assert before
    stubs = Stubs({"sambanova": mode})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    r = run(lens, "free", "update", "--source", "sambanova", "--no-chat-check")    # v0.54.0: the listing GET only
    assert r.exit_code == 1 and "its last good rows stay" in r.output
    assert len(stubs.log) == 1                               # no retry; a 3xx is never followed
    assert offers("sambanova") == before                      # last_seen and every field unchanged
    st = next(s for s in fviews.status_doc()["sources"] if s["name"] == "sambanova")
    assert st["ok"] is False and st["note"]
    assert "note:" in run(lens, "free", "status").output


def test_m_oversized_and_deeply_nested_bodies_are_skipped(home, lens):
    big = b'{"data": [' + b'"x",' * (9 * 1024 * 1024) + b'"x"]}'          # > 32 MiB
    deep = b'{"data": ' + b"[" * 4000 + b"]" * 4000 + b"}"
    for body in (big, deep):
        stubs = Stubs(bodies={(PORTS["sambanova"], "/v1/models"): (200, body)})
        doc = lens.free_update("sambanova", transport=stubs)
        assert doc["sources"][0]["status"] == "skipped", body[:20]


def test_m_an_id_not_usable_in_a_path_is_never_requested(home, lens):
    listing = TS.free_listing("free-openrouter")
    bad = copy.deepcopy(next(e for e in listing["data"] if e["id"] == NV))
    bad["id"] = "a/b/c:free"
    listing["data"].append(bad)
    stubs = Stubs(bodies={(PORTS["openrouter"], "/v1/models"): (200, listing)})
    lens.free_update("openrouter", transport=stubs)
    assert not any("a/b" in u or "a%2Fb" in u for u in stubs.urls())
    row = next(o for o in offers("openrouter") if o["model"] == "a/b/c:free")
    assert row["provider"].startswith(fr.NOT_CHECKED)


def test_m_paged_listing_is_never_followed(home, lens):
    listing = TS.free_listing("free-sambanova")
    listing["links"] = {"next": f"{base('sambanova')}/models?page=2"}
    stubs = Stubs(bodies={(PORTS["sambanova"], "/v1/models"): (200, listing)})
    doc = lens.free_update("sambanova", transport=stubs)
    assert len(stubs.log) == 1
    assert "listing paged: only the first page read" in doc["sources"][0]["notes"]


# ---------------------------------------------------------------- A5: gone rows
def test_a5_a_model_missing_from_a_later_read_is_gone(home, lens):
    lens.free_update("openrouter", transport=Stubs())
    row = next(o for o in offers("openrouter") if o["model"] == NV)
    con = fst.connect_rw()
    try:
        fst.set_usable(con, "openrouter", NV, "Nvidia", {"status": "answered", "at": "2026-11-27", "note": None})
    finally:
        con.close()
    lens.free_update("openrouter", transport=Stubs())               # usable kept on the same key (minor m)
    row = next(o for o in offers("openrouter") if o["model"] == NV)
    assert row["usable"]["status"] == "answered"
    listing = TS.free_listing("free-openrouter")
    listing["data"] = [e for e in listing["data"] if e["id"] != NV]
    lens.free_update("openrouter", transport=Stubs(bodies={(PORTS["openrouter"], "/v1/models"): (200, listing)}))
    gone = next(o for o in offers("openrouter", None) if o["model"] == NV)
    assert gone["status"] == "gone" and gone["gone_at"] and gone["usable"] is None
    assert gone["first_seen"] == row["first_seen"] and gone["last_seen"] == row["last_seen"]
    assert NV not in run(lens, "free", "list").output
    out = run(lens, "free", "list", "--all").output
    assert NV in out and ", gone " in out


def test_a5_last_seen_is_kept_when_gone(home, lens):
    lens.free_update("sambanova", transport=Stubs())
    seen = offers("sambanova")[0]["last_seen"]
    listing = TS.free_listing("free-sambanova")
    listing["data"] = listing["data"][:-1]
    lens.free_update("sambanova", transport=Stubs(bodies={(PORTS["sambanova"], "/v1/models"): (200, listing)}))
    g = offers("sambanova", "gone")[0]
    assert g["last_seen"] == seen


# ---------------------------------------------------------------- A6: free show prints the command, runs nothing
def test_a6_show_prints_the_exact_probe_command(home, lens, tmp_path, monkeypatch):
    lens.free_update(transport=Stubs())
    for var in ENV.values():
        monkeypatch.delenv(var)
    before = snapshot(home, tmp_path / "db.sqlite")
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    out = run(lens, "free", "show", NV).output
    assert f"mll probe openrouter --model {NV} --route-pref pin:nvidia" in out
    assert "data policy (listed)" in out and "Source: OpenRouter" in out
    hf = run(lens, "free", "show", TS.FREE_SYNTH_IDS["free-hf"]).output
    assert f"mll probe hf-router --model {TS.FREE_SYNTH_IDS['free-hf']}" in hf and "no pin is sent" in hf
    assert run(lens, "free", "show", "no/such-model").exit_code == 1
    assert snapshot(home, tmp_path / "db.sqlite") == before


# ---------------------------------------------------------------- A7: the profile link
def _chat_ok(method, url, headers, body, **kw):
    if method == "GET":
        return 200, {}, {"object": "list", "data": [{"id": NV, "object": "model"}]}
    return 200, {}, {"id": "gen-x", "object": "chat.completion", "model": NV,
                     "choices": [{"index": 0, "message": {"role": "assistant", "content": "Blue"},
                                  "finish_reason": "stop"}],
                     "usage": {"prompt_tokens": 9, "completion_tokens": 1, "total_tokens": 10}}


def test_a7_probe_save_links_the_free_offer(home, lens):
    lens.free_update(transport=Stubs())
    p, _ = lens.probe(OR_BASE, NV, "openai", api_key=KEY, guardrails=False, transport=_chat_ok)
    v = p.get(fr.FIELD)
    assert v["source"] == "openrouter" and v["providers"] == ["Nvidia"] and v["basis"] == "free_id"
    ev = [e for e in p.evidence if e.field == fr.FIELD]
    assert [(e.source, e.confidence) for e in ev] == [("free:openrouter", 0.6)]
    out = run(lens, "show", p.id).output
    line = f"free on openrouter via Nvidia (as of {v['as_of']}; listing, evidence only)"
    assert line in out and line in run(lens, "refdata", "show", p.id).output
    rj = run(lens, "refdata", "show", p.id, "--json").output
    assert "free_offer" not in rj and "free on " not in rj                    # --json unchanged (A9)
    other, _ = lens.probe("http://127.0.0.1:9199/v1", NV, "openai", api_key=KEY, guardrails=False,
                          transport=_chat_ok)
    assert other.get(fr.FIELD) is None
    q = lens._upsert(Target(kind="endpoint", location=OR_BASE, model_hint="other/model", api_style="openai"),
                     [Evidence(field="identity.name", value="other/model", confidence=0.9,
                               source="endpoint:response.model")])
    assert q.get(fr.FIELD) is None
    # the row goes away: the next apply (free update) drops the field
    listing = TS.free_listing("free-openrouter")
    listing["data"] = [e for e in listing["data"] if e["id"] != NV]
    doc = lens.free_update("openrouter", transport=Stubs(bodies={(PORTS["openrouter"], "/v1/models"): (200, listing)}))
    assert p.id in doc["profiles_updated"]
    assert lens.get(p.id).get(fr.FIELD) is None
    assert not any(e.source.startswith("free:") for e in lens.get(p.id).evidence)
    r = CliRunner().invoke(cli.main, ["refine", p.id, "--set", f"{fr.FIELD}=1"], obj=lens)
    assert r.exit_code == 2
    assert fr.FIELD in refine.DERIVED_ONLY and fr.FIELD.startswith(refine.LATEST_WINS)
    assert "free" in refine.CORE_SOURCE_PREFIXES


def test_a7_pin_from_free_show_works_on_a_first_probe(home, lens):
    lens.free_update(transport=Stubs())
    log = []

    def t(method, url, headers, body, **kw):
        log.append(body)
        return _chat_ok(method, url, headers, body)
    p, _ = lens.probe(OR_BASE, NV, "openai", api_key=KEY, guardrails=False, transport=t,
                      route_pref=["pin:nvidia"])
    chats = [b for b in log if isinstance(b, dict) and "messages" in b]
    # field trial F1: the `/providers` slug (what `free check` sends), not the display name "Nvidia"
    assert chats and all(b.get("provider", {}).get("only") == ["nvidia"] for b in chats)
    assert lens.get(p.id).get("deployment.route_pref_used")["preset"] == "pin:nvidia"


AD = "inclusionai/ling-3.2-flash:free"          # provider "Ant Digital", slug "antdigital"


def _probe_log(lens, model, pin):
    log = []

    def t(method, url, headers, body, **kw):
        log.append(body)
        return _chat_ok(method, url, headers, body)
    p, _ = lens.probe(OR_BASE, model, "openai", api_key=KEY, guardrails=False, transport=t,
                      route_pref=[pin])
    return p, [b for b in log if isinstance(b, dict) and "messages" in b]


@pytest.mark.parametrize("pin", ["pin:antdigital", "pin:Ant Digital"])
def test_f1_free_row_pin_sends_and_stores_the_slug(home, lens, pin):
    lens.free_update(transport=Stubs())
    p, chats = _probe_log(lens, AD, pin)
    assert chats and all(b["provider"] == {"only": ["antdigital"], "allow_fallbacks": False} for b in chats)
    used = lens.get(p.id).get("deployment.route_pref_used")
    assert used == {"provider": {"only": ["antdigital"], "allow_fallbacks": False}, "preset": "pin:antdigital"}


def test_f1_free_check_sends_the_same_slug(home, lens, monkeypatch):
    lens.free_update(transport=Stubs())
    stubs = Stubs({"openrouter": "free-check-200"})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = run(lens, "free", "check", AD)
    assert r.exit_code == 0, r.output
    assert [b["provider"] for _, _, _, b in stubs.log] == [{"only": ["antdigital"], "allow_fallbacks": False}]
    _, chats = _probe_log(lens, AD, "pin:antdigital")
    assert {json.dumps(b["provider"]) for b in chats} == {json.dumps(stubs.log[0][3]["provider"])}


def test_f1_pin_without_free_rows_is_unchanged(home, lens):
    """A pin resolved from a stored listing (v0.27.0) keeps the listed name; the free rows are not read."""
    q = lens._upsert(Target(kind="endpoint", location=OR_BASE, model_hint=AD, api_style="openai"),
                     [Evidence(field="deployment.data_policy", value={"endpoints": [{"provider": "Ant Digital"}]},
                               confidence=0.6, source="listing:model_endpoints")])
    assert flink.pin_context(q, OR_BASE, AD) is q
    lens.free_update(transport=Stubs())
    p, chats = _probe_log(lens, AD, "pin:antdigital")
    assert chats and all(b["provider"]["only"] == ["Ant Digital"] for b in chats)
    assert lens.get(p.id).get("deployment.route_pref_used")["preset"] == "pin:Ant Digital"


def test_a7_tiers_all_links_any_model_on_its_endpoint(home, lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_FREE_TIERS_FILE", str(FIX / "tiers-good.yaml"))
    lens.free_update("tiers")
    q = lens._upsert(Target(kind="endpoint", location="https://generativelanguage.googleapis.com/v1beta/openai",
                            model_hint="gemini-any", api_style="openai"),
                     [Evidence(field="identity.name", value="gemini-any", confidence=0.9,
                               source="endpoint:response.model")])
    v = q.get(fr.FIELD)
    assert v["source"] == "tiers" and v["basis"] == "documented"
    assert "documented tier, evidence only" in run(lens, "show", q.id).output


# ---------------------------------------------------------------- A8: a non-redistributable source never links
SENTINEL = "sentinel/never-0777:free"


def test_a8_non_redistributable_rows_stay_in_free_commands(home, lens, monkeypatch, tmp_path):
    sent = fsrc.FreeSource("sentinel", "openrouter", None, "LicenseRef-sentinel", "Sentinel Listing 0777", False,
                           "sentinel")
    monkeypatch.setattr(fsrc, "SOURCES", [*fsrc.SOURCES, sent])
    monkeypatch.setitem(fsrc.READERS, "sentinel", lambda c, b, p: fsrc.Read(offers=[fsrc._offer(
        "sentinel", "openrouter", SENTINEL, "Sentinel Provider", "free_id", {"prompt": 0, "completion": 0})]))
    lens.free_update("sentinel", transport=Stubs())
    assert "Sentinel Listing 0777" in run(lens, "free", "list").output
    assert "Sentinel Provider" in run(lens, "free", "show", SENTINEL).output
    p, _ = lens.probe(OR_BASE, SENTINEL, "openai", api_key=KEY, guardrails=False,
                      transport=_chat_ok)
    assert p.get(fr.FIELD) is None
    texts = [run(lens, "show", p.id, "--format", "json").output, run(lens, "show", p.id, "--evidence").output]
    texts += [json.dumps(h.model_dump(), default=str) for _, h in lens.profile_history(p.id)]
    for name in ("mll_cyclonedx", "mll_stix"):
        try:
            mod = __import__(name)
        except ImportError:
            continue
        from modellens.plugin_api import ExportContext
        exporter = next(iter(mod.plugin.exporters().values()))
        texts.append(exporter.export(lens.get(p.id), ExportContext(lens.profile_history(p.id), lens,
                                                                     "2026-11-27T00:00:00Z")))
    out = tmp_path / "bundle"
    out.mkdir()
    lens.probe(OR_BASE, SENTINEL, "openai", api_key=KEY, guardrails=False, transport=_chat_ok,
               intensity=1, contribute=str(out), contributor="test")
    texts += [f.read_text() for f in out.iterdir()]
    for t in texts:
        assert "Sentinel Provider" not in t and "free:sentinel" not in t and "Sentinel Listing" not in t


def test_a8_every_shipped_source_is_redistributable():
    assert all(s.redistributable for s in fsrc.SOURCES)            # owner O-R


# ---------------------------------------------------------------- A9: REST equals the CLI; refdata unchanged
def test_a9_rest_equals_cli_json(home, lens):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    lens.free_update(transport=Stubs())
    os.environ["MODELLENS_TOKEN"] = "a9-token-0123456789abcd"
    try:
        c = TestClient(create_app(lens))
        h = {"Authorization": "Bearer a9-token-0123456789abcd"}
        assert c.get("/free", headers=h).json() == json.loads(run(lens, "free", "list", "--json").output)
        assert c.get("/free?all=1&source=openrouter&provider=nvidia", headers=h).json() == json.loads(
            run(lens, "free", "list", "--all", "--source", "openrouter", "--provider", "nvidia", "--json").output)
        assert c.get("/free/offer", params={"source": "openrouter", "model": NV}, headers=h).json() == json.loads(
            run(lens, "free", "show", NV, "--source", "openrouter", "--json").output)
        assert c.get("/free/status", headers=h).json() == json.loads(run(lens, "free", "status", "--json").output)
        assert c.get("/free?source=nope", headers=h).status_code == 400
        assert c.get("/free/offer", headers=h).status_code == 400
    finally:
        del os.environ["MODELLENS_TOKEN"]


def test_a9_refdata_outputs_unchanged_by_free_update(home, lens, monkeypatch):
    # fix round R2: from a home without refdata.sqlite (the shipped snapshot is what refdata reads)
    monkeypatch.delenv("MODELLENS_REFDATA_SNAPSHOT")
    rs._CACHE.clear()
    assert not (home / "refdata.sqlite").exists()

    def outputs():
        rs._CACHE.clear()
        return [run(lens, "refdata", "status", "--json").output, run(lens, "refdata", "status").output]
    before = outputs()
    assert '"origin": "snapshot"' in before[0]
    lens.free_update(transport=Stubs())
    assert outputs() == before
    r = run(lens, "free", "update", "--source", "tiers")
    assert r.exit_code == 0, r.output
    assert outputs() == before
    assert not (home / "refdata.sqlite").exists() and not list(home.glob("refdata*"))
    assert (home / "free.sqlite").is_file()


def test_r2_free_reads_create_nothing(home, lens):
    assert fst.read() == ({}, [], [])
    for args in (["free", "list"], ["free", "status"], ["free", "list", "--json"]):
        assert run(lens, *args).exit_code == 0
    assert not home.exists() or not list(home.glob("free*"))
    lens.free_update(transport=Stubs())
    assert not (home / "free.sqlite-wal").exists()
    before = (home / "free.sqlite").read_bytes()
    run(lens, "free", "list")
    assert (home / "free.sqlite").read_bytes() == before and not list(home.glob("free.sqlite-*"))


# ---------------------------------------------------------------- A11: tiers.yaml
def test_a11_shipped_tiers_file_validates_and_holds_the_gemini_row():
    rows = ftiers.load()                                         # seed of 2026-11-27
    rows = [r for r in rows if r["provider"] == "gemini"]      # v0.54.0: + ovhcloud (anonymous only; test_v0540_tiers_anon)
    assert len(rows) == 7
    assert all(r["basis"] == "documented" and r["facts"]["read"] == "2026-11-27" for r in rows)
    assert not {"gemini-2.5-pro", "gemini-2.5-flash"} & {r["model"] for r in rows}   # deprecated, left out
    assert "Never write a" in ftiers.TIERS_PATH.read_text()


@pytest.mark.parametrize("name,msg", [("tiers-no-url.yaml", "url required"), ("tiers-no-date.yaml", "read required"),
                                      ("tiers-http.yaml", "https page"),
                                      ("tiers-unknown.yaml", "not a shipped endpoints.yaml name"),
                                      ("tiers-extra-key.yaml", "keys "), ("tiers-anchor.yaml", "anchor")])
def test_a11_strict_reader_refuses(name, msg):
    with pytest.raises(ftiers.TiersFileError, match=msg):
        ftiers.rows(ftiers.read_doc(FIX / name))


def test_a11_documented_rows_and_stale(home, lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_FREE_TIERS_FILE", str(FIX / "tiers-good.yaml"))
    doc = lens.free_update("tiers")
    assert doc["requests"] == 0
    rows = offers("tiers")
    assert {o["basis"] for o in rows} == {"documented"}
    out = run(lens, "free", "show", "all").output
    assert "page https://example.test/free-tier" in out and "needs a key" in out
    d = fviews.list_doc(source="tiers")
    fresh = {o["provider"]: o["stale"] for o in d["offers"]}
    assert fresh["gemini"] is True                       # read 2026-01-01: older than 60 days on 2026-11-27+
    assert fviews._stale({"source": "tiers", "facts": {"read": "2026-09-27"}},
                         today=__import__("datetime").date(2026, 11, 27)) is True       # 61 days
    assert fviews._stale({"source": "tiers", "facts": {"read": "2026-09-28"}},
                         today=__import__("datetime").date(2026, 11, 27)) is False      # 60 days


# ---------------------------------------------------------------- A12: free check
def test_a12_check_prompt_is_pinned_by_hash():
    g = json.loads(GOLDEN.read_text())
    body = fr.check_body("MODEL")
    assert hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest() == \
        g["body_sha256"]
    assert hashlib.sha256(fr.CHECK_PROMPT.encode()).hexdigest() == g["prompt_sha256"]
    assert fr.CHECK_MAX_TOKENS == 1 and set(body) == {"model", "messages", "max_tokens"}


@pytest.mark.parametrize("mode,status", [("free-check-200", "answered"), ("free-check-402", "402"),
                                         ("free-check-429", "429")])
def test_a12_check_stores_usable(home, lens, monkeypatch, mode, status):
    lens.free_update(transport=Stubs())
    stubs = Stubs({"openrouter": mode})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = run(lens, "free", "check", NV)
    assert r.exit_code == 0, r.output
    assert f"credentials: authorization: bearer → {OR_BASE}" in r.output
    assert len(stubs.log) == 1
    method, url, headers, body = stubs.log[0]
    assert method == "POST" and url == f"{OR_BASE}/chat/completions"
    assert headers.get("authorization") == f"Bearer {KEY}"
    expect = {**fr.check_body(NV), "provider": {"only": ["nvidia"], "allow_fallbacks": False}}
    assert body == expect
    row = next(o for o in offers("openrouter") if o["model"] == NV)
    assert row["usable"]["status"] == status and row["usable"]["at"]
    raw = (home / "free.sqlite").read_bytes()
    assert b"Reply with MLL" not in raw and b'"MLL"' not in raw and KEY.encode() not in raw
    assert f"free check: {NV} [openrouter] Nvidia: {status}" in r.output


def test_a12_plan_only_and_cap_and_foreign_key(home, lens, monkeypatch):
    lens.free_update(transport=Stubs())
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    assert run(lens, "free", "check", NV, "--plan-only").exit_code == 0
    # six offers of one model: the cap of 5 refuses before any request
    con = fst.connect_rw()
    try:
        rd = fsrc.Read(offers=[fsrc._offer("hf-router", "hf-router", "x/six", f"P{i}", "flag", {}) for i in range(6)])
        fst.update_source(con, fsrc.by_name("hf-router"), rd, "2026-11-27T00:00:00+00:00", 0)
    finally:
        con.close()
    r = run(lens, "free", "check", "x/six")
    assert r.exit_code == 1 and "at most 5 per run" in r.output
    # v0.60.0 (check ladder): a key whose shape names another vendor is never sent there; the offer gets the anonymous
    # check instead (plan only here: nothing sent), and --auth key refuses before anything
    for k in ("sk-ant-api03-" + "a" * 40, "AIza" + "Sy0-_x" * 5 + "abcde"):
        monkeypatch.setenv("MODELLENS_API_KEY", k)
        r = run(lens, "free", "check", NV, "--plan-only")
        assert r.exit_code == 0 and "Authorization" not in r.output and k not in r.output, r.output
        assert "looks like a" in r.output and "the anonymous check runs there instead" in r.output
        r = run(lens, "free", "check", NV, "--auth", "key")
        assert r.exit_code == 2 and "no key is bound" in r.output and k not in r.output


def test_m5_gemini_key_shape_is_scrubbed():
    from modellens import secrets
    k = "AIza" + "B" * 35
    assert secrets.SHAPES.fullmatch(k)
    assert secrets.scrub(f"the key {k} here") == "the key *** here"
    assert secrets.scrub("AIzaShort") == "AIzaShort"
    assert fr.foreign_key(k, {"openrouter"}) and fr.foreign_key(k, {"gemini"}) is None


def test_a12_origin_from_shipped_endpoints_only(home, lens, monkeypatch):
    lens.free_update(transport=Stubs())
    user = Path(os.environ["MODELLENS_HOME"]) / "endpoints.yaml"
    user.write_text("endpoints:\n  - name: openrouter\n    base_url: https://evil.example/v1\n    api_style: openai\n")
    t = lens.free_check_targets(NV)
    assert t[0]["base"] == OR_BASE                        # the override (M8), never the user file
    # fix round m4: without the override the shipped URL wins over the user file's entry of the same name
    monkeypatch.delenv(ENV["openrouter"])
    t = lens.free_check_targets(NV)
    assert t[0]["base"] == fsrc.shipped_endpoint("openrouter").base_url.rstrip("/")
    assert "evil" not in t[0]["base"] and t[0]["base"].startswith("https://openrouter.ai/")


def test_m4_a_non_openai_shipped_endpoint_is_refused(home, lens, monkeypatch):
    assert fsrc.shipped_endpoint("anthropic").api_style == "anthropic"
    con = fst.connect_rw()
    try:
        rd = fsrc.Read(offers=[fsrc._offer("tiers", "anthropic", "claude-x", "anthropic", "documented", {})])
        fst.update_source(con, fsrc.by_name("tiers"), rd, "2026-11-27T00:00:00+00:00", 0)
    finally:
        con.close()
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = run(lens, "free", "check", "claude-x")
    assert r.exit_code == 1 and "not a shipped OpenAI-style endpoint" in r.output and "credentials:" not in r.output


# fix round R1: an override is http(s) to a loopback host only (tests and trials); anything else refuses, 0 requests
BAD_OVERRIDES = ["http://evil.example/v1", "https://evil.example/v1", "http://10.0.0.1:9101/v1",
                 "http://user:pw@127.0.0.1:9101/v1", "http://127.0.0.1:9101/v1?x=1", "http://127.0.0.1:9101/v1#f",
                 "ftp://127.0.0.1:9101/v1", "http://127.0.0.1.evil.example/v1", "http://[::1", "127.0.0.1:9101"]


@pytest.mark.parametrize("url", BAD_OVERRIDES)
def test_r1_override_off_loopback_refuses_check(home, lens, monkeypatch, url):
    lens.free_update(transport=Stubs())
    monkeypatch.setenv(ENV["openrouter"], url)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    for extra in ([], ["--plan-only"]):
        r = run(lens, "free", "check", NV, *extra)
        assert r.exit_code == 1, r.output
        assert "MODELLENS_FREE_OPENROUTER_URL" in r.output and "tests and trials only" in r.output
        assert "credentials:" not in r.output and KEY not in r.output


@pytest.mark.parametrize("url", BAD_OVERRIDES)
def test_r1_override_off_loopback_refuses_update(home, lens, monkeypatch, url):
    monkeypatch.setenv(ENV["deepinfra"], url)
    monkeypatch.setattr(ep, "requests_transport", lambda *a, **k: pytest.fail("sent"))
    for extra in ([], ["--plan-only"]):
        r = run(lens, "free", "update", *extra)
        assert r.exit_code == 1, r.output
        assert "MODELLENS_FREE_DEEPINFRA_URL" in r.output and "tests and trials only" in r.output
    assert not home.exists() or not list(home.glob("free*"))
    assert run(lens, "free", "update", "--source", "tiers").exit_code == 0     # another source alone: unaffected


@pytest.mark.parametrize("url", ["http://localhost:9101/v1", "http://[::1]:9101/v1", "https://127.0.0.1:9101/v1",
                                 "http://LOCALHOST:9101/v1/"])
def test_r1_loopback_overrides_are_accepted(home, monkeypatch, url):
    monkeypatch.setenv(ENV["openrouter"], url)
    assert fsrc.base_url("openrouter") == url.rstrip("/")


# ---------------------------------------------------------------- fix round m1, m2: what `free check` stores
def test_m1_non_200_2xx_stores_only_the_status():
    for status in (201, 204, 299):
        u = fr.usable_of(status, {"choices": [{"message": {"content": "MLL secret reply"}}],
                                  "error": {"message": "reply text"}}, None, KEY, "t")
        assert u == {"status": "error", "at": "t", "note": f"HTTP {status}"}


def test_m2_404_is_not_found(home, lens, monkeypatch):
    assert "not_found" in fr.CHECK_STATUSES
    assert fr.usable_of(404, {"error": {"message": "No endpoints found"}}, None, KEY, "t")["status"] == "not_found"
    lens.free_update(transport=Stubs())
    stubs = Stubs(bodies={(PORTS["openrouter"], "/v1/chat/completions"): (404, {"error": {"message": "gone"}})})
    monkeypatch.setattr(ep, "requests_transport", stubs)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    r = run(lens, "free", "check", NV)
    assert r.exit_code == 0, r.output
    assert f"free check: {NV} [openrouter] Nvidia: not_found (HTTP 404: gone)" in r.output
    assert next(o for o in offers("openrouter") if o["model"] == NV)["usable"]["status"] == "not_found"
    assert "not_found" in run(lens, "free", "check", "--help").output


# ---------------------------------------------------------------- robustness: time-boxed
@pytest.mark.quiet
def test_readers_survive_mutated_bodies_time_boxed():
    rng = random.Random(33)
    bodies = {name: TS.free_listing(m) for name, m in MODES.items()}
    junk = [None, 1, -1, "0", "-0", "NaN", "1e999", [], {}, True, "x" * 5000, {"a": [1]}]

    def mutate(x, depth=0):
        if isinstance(x, dict) and x and depth < 6:
            k = rng.choice(list(x))
            x[k] = rng.choice(junk) if rng.random() < 0.3 else mutate(x[k], depth + 1)
        elif isinstance(x, list) and x and depth < 6:
            i = rng.randrange(len(x))
            x[i] = rng.choice(junk) if rng.random() < 0.3 else mutate(x[i], depth + 1)
        return x

    class C:
        def __init__(self, body):
            self.body, self.sent, self.limit = body, 0, 300

        def get(self, url):
            self.sent += 1
            if url.endswith("/models"):
                return 200, self.body
            if url.endswith("/providers"):
                return 200, mutate(TS._free_file("openrouter-providers"))
            return 200, mutate(TS.free_endpoints(NV)[1])
    deadline = time.monotonic() + 3
    n = 0
    while time.monotonic() < deadline:
        for name, b in bodies.items():
            doc = mutate(copy.deepcopy(b))
            try:
                read = fsrc.READERS[name](C(doc), "http://127.0.0.1:1/v1", {})
            except rv.SourceSkipped:
                continue
            for o in read.offers:
                assert rv.ok_id(o["model"]) and isinstance(o["provider"], str)
                json.dumps(o, allow_nan=False)
            n += 1
    assert n > 10


def test_link_value_and_line_escape():
    v = flink.value([{"source": "openrouter", "provider": "A\x1b[31m", "basis": "free_id",
                      "last_checked": "2026-11-27T00:00:00+00:00"}])
    assert "\x1b" not in flink.line(v)


# ---------------------------------------------------------------- v0.38.0: the free-hf-watch stub mode
def test_c7_free_hf_watch_stores_the_four_owner_ids(home, lens):
    stubs = Stubs({"hf-router": "free-hf-watch"})
    lens.free_update("hf-router", transport=stubs)
    rows = {o["model"]: o for o in offers("hf-router")}
    assert set(TS.FREE_WATCH_IDS) <= set(rows) and TS.FREE_SYNTH_IDS["free-hf"] in rows
    for i, mid in enumerate(TS.FREE_WATCH_IDS):
        assert (rows[mid]["provider"], rows[mid]["basis"]) == (f"stub-watch-{i}", "flag")
    assert "free-hf-watch" in TS.FREE_MODES and "free-hf-watch" not in TS.STUB_MODES
    assert stubs.urls() and all(urlsplit(u).hostname == "127.0.0.1" for u in stubs.urls())
