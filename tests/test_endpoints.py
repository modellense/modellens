# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.21.0: known endpoints  and the auth header choice."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, endpoints, shell
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence
from modellens.service import ModelLens
from modellens.testing import FakeAPI
from root_paths_off import _pre_0560_root_paths  # noqa: F401,E402  (recorded exception v0.56.0)

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "tests/fixtures/fld/records/keyless-models-2026-11-20/record.json"
KEY = "sk-test-0123456789abcdefghij"
AURL = "http://127.0.0.1:1"


def shipped() -> dict:
    return yaml.safe_load(endpoints.FILE.read_text())


def entry(**kw):
    return {"name": "acme", "base_url": "https://api.acme.example/v1", "api_style": "openai", "auth": "bearer",
            "docs": "https://docs.acme.example/api", **kw}


def doc(*entries):
    return {"version": 1, "endpoints": list(entries)}


# ================================================================ T8: endpoints.yaml

# v0.33.0: the owner's list of 2026-11-27 (26 entries; Cloudflare left out, its base URL needs an account id)
OWNER_2026_11_29 = 113          # v0.41.0: tests/test_v0410_endpoints.py checks them one by one
LATER = 3                       # berget (after v0.41.1) + v0.43.0 pollinations, llm7; no docs
CLIENT_DEFAULTS = 79            # after v0.60.0: client-library default base URLs; last
CLIENT_DEFAULTS_DOCS = {"byteplus-ark", "byteplus-ark-eu", "volcengine-ark", "tencent-hunyuan", "baseten", "reka",
                        "meta-llama-api", "jina-deepsearch"}         # the ones with `docs`
KILO_GATEWAY = 1                # v0.54.0: kilo-gateway, after openrouter-anth (has docs, kind router)
OWNER_2026_11_27 = {"siliconflow", "siliconflow-cn", "siliconflow-anth", "nebius", "novita", "chutes", "featherless",
                    "friendli", "hyperbolic", "venice", "scaleway", "ovhcloud", "stepfun", "yi", "baichuan",
                    "fireworks-us", "fireworks-us-anth", "ollama-cloud", "ollama-cloud-anth", "qwen-us-anth",
                    "qwen-bj-anth", "qwen-hk-anth", "qwen-coding-sg", "qwen-coding-sg-anth", "qwen-token-sg",
                    "qwen-token-sg-anth"}


def test_t8_shipped_file_validates_and_is_seeded_from_the_record():
    eps = endpoints.load(user=False)[0]
    names = {e.name: e for e in eps}
    rec = json.loads(RECORD.read_text())["entries"]
    # record bases + api.openai.com + 4 local + owner list + v0.41.0's owner list of 2026-11-29 (113 entries)
    assert len(eps) == len(rec) + 1 + 4 + len(OWNER_2026_11_27) + OWNER_2026_11_29 + LATER + KILO_GATEWAY \
        + CLIENT_DEFAULTS
    assert OWNER_2026_11_27 <= set(names) and "cloudflare" not in names   # needs the user's account id
    for r in rec:
        assert names[r["name"]].base_url == r["base_url"], r["name"]
    assert names["openai"].base_url == "https://api.openai.com/v1"
    anth = sorted(e.name for e in eps if e.api_style == "anthropic")
    assert len(anth) == 9 + 8 + 5 and "deepseek-anth" in anth and "anthropic" in anth
    for n, port in (("ollama", 11434), ("lm-studio", 1234), ("vllm", 8000), ("llama-cpp", 8080)):
        assert names[n].local and names[n].base_url == f"http://127.0.0.1:{port}/v1" and names[n].auth == "none"
    assert all(e.docs.startswith("https://") for e in eps[:-(OWNER_2026_11_29 + LATER + CLIENT_DEFAULTS)])     # v0.41.0: the 113 have none
    assert all(e.docs is None for e in eps[-(OWNER_2026_11_29 + LATER + CLIENT_DEFAULTS):-CLIENT_DEFAULTS])
    assert {e.name for e in eps[-CLIENT_DEFAULTS:] if e.docs} == CLIENT_DEFAULTS_DOCS
    # during the build: bearer only where names it; the rest the style default
    # the recorded keyless replies of minimax-anth/minimaxi-cn-anth ask for X-Api-Key (after the field trial)
    assert {e.name for e in eps if e.api_style == "anthropic" and e.auth == "bearer"} == {
        "zai-anth", "moonshot-anth", "fireworks-us-anth", "ollama-cloud-anth"}          # the last two: owner list
    for n in ("anthropic", "deepseek-anth", "qwen-anth", "fireworks-anth", "openrouter-anth", "minimax-anth",
              "minimaxi-cn-anth"):
        assert names[n].auth == "x-api-key", n


@pytest.mark.parametrize("bad", [
    doc(entry(name="Acme")), doc(entry(name="a")), doc(entry(name="deadbeef")), doc(entry(name="abc123")),
    doc(entry(base_url="http://api.acme.example/v1")), doc(entry(base_url="https://u:p@api.acme.example/v1")),
    doc(entry(base_url="https://api.acme.example/v1?api-key=x")), doc(entry(base_url="https://api.acme.example/v1#x")),
    doc(entry(), entry()), doc(entry(price=1)), doc(entry(api_style="grpc")), doc(entry(auth="basic")),
    doc(entry(region="x" * 41)), doc(entry(docs="http://docs.acme.example")), doc(entry(local="yes")),
    doc(entry(region="sk-abcdefghijklmnopqrstuvwxyz")), doc(entry(local=True, base_url="http://10.0.0.1:8000/v1")),
    {"version": 2, "endpoints": []}, {"version": 1, "endpoints": [], "extra": 1}, {"version": 1, "endpoints": "x"},
], ids=["upper", "short", "hex", "hex-digits", "http", "userinfo", "query", "fragment", "duplicate", "unknown-key",
        "style", "auth", "region", "docs-http", "local-type", "key-like", "local-remote", "version", "top-key",
        "not-list"])
def test_t8_refusals(bad):
    with pytest.raises(endpoints.EndpointFileError):
        endpoints.validate(bad, "test")


def test_t8_anchors_and_size_are_refused(tmp_path):
    p = tmp_path / "e.yaml"
    p.write_text("version: 1\nendpoints:\n- &a {name: acme, base_url: 'https://a.example/v1', api_style: openai, "
                 "auth: bearer, docs: 'https://d.example'}\n- *a\n")
    with pytest.raises(endpoints.EndpointFileError, match="anchor"):
        endpoints.read_file(p)
    p.write_text("#" * (65 * 1024))
    with pytest.raises(endpoints.EndpointFileError, match="64 KB"):
        endpoints.read_file(p)


def test_t8_m9_user_file_adds_entries_and_a_clash_is_refused_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path))
    (tmp_path / "endpoints.yaml").write_text(yaml.safe_dump(doc(entry(), entry(name="deepseek"))))
    eps, warnings = endpoints.load()
    names = [e.name for e in eps]
    assert "acme" in names and names.count("deepseek") == 1
    assert next(e for e in eps if e.name == "deepseek").base_url == "https://api.deepseek.com"
    assert len(warnings) == 1 and "deepseek" in warnings[0]


def test_t8_load_creates_nothing(tmp_path, monkeypatch):
    home = tmp_path / "nohome"
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    endpoints.load()
    assert not home.exists()


def run(tmp_path, monkeypatch, api, args, key=KEY):
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: False, raising=False)
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    env = {"MODELLENS_API_KEY": key} if key else {}
    if args and args[0] == "probe" and "--intensity" not in args:   # v0.60.0: these pin the pre-0.60.0 defaults
        args = [*args, "--intensity", "0", "--skip", "chat-check"]
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "cli.sqlite"), *args], env=env)


class Rec:
    def __init__(self, style="openai", served="m-1"):
        self.inner = FakeAPI(served=served)
        self.style, self.log = style, []

    def __call__(self, method, url, headers, body):
        self.log.append({"method": method, "url": url, "headers": dict(headers or {})})
        if url.endswith("/models") or "/models?" in url:
            return 200, {}, {"data": [{"id": "m-1"}]}
        if self.style == "anthropic" and method == "POST":
            return 200, {}, {"model": "m-1", "content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn",
                             "usage": {"input_tokens": 5, "output_tokens": 1}}
        return self.inner(method, url, headers, body)


def test_t8_probe_by_name_fills_base_and_style(tmp_path, monkeypatch):
    api = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api, ["probe", "zai-anth", "--model", "m-1", "--no-guardrails"])
    assert r.exit_code == 0, r.output
    assert api.log[0]["url"].startswith("https://api.z.ai/api/anthropic/v1/models")
    assert api.log[1]["url"] == "https://api.z.ai/api/anthropic/v1/messages"
    assert api.log[1]["headers"].get("authorization") == f"Bearer {KEY}"      # the entry's auth: bearer
    assert "x-api-key" not in api.log[1]["headers"]
    api2 = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api2, ["probe", "deepseek-anth", "--model", "m-1", "--no-guardrails"])
    assert r.exit_code == 0, r.output
    assert api2.log[1]["url"] == "https://api.deepseek.com/anthropic/v1/messages"
    assert api2.log[1]["headers"].get("x-api-key") == KEY and "authorization" not in api2.log[1]["headers"]


def test_t8_url_wins_and_unknown_names_send_nothing(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "nosuch", "--model", "m-1"])
    assert r.exit_code == 1 and "not a URL or known endpoint 'nosuch' (see mll endpoints)" in r.output
    assert api.log == []
    r = run(tmp_path, monkeypatch, api, ["probe", "DeepSeek", "--model", "m-1"])
    assert r.exit_code == 1 and api.log == []
    r = run(tmp_path, monkeypatch, api, ["probe", "http://127.0.0.1:1/v1", "--model", "m-1", "--no-guardrails"])
    assert r.exit_code == 0 and api.log[0]["url"].startswith("http://127.0.0.1:1/v1/")


def test_t8_endpoints_command(tmp_path, monkeypatch):
    r = run(tmp_path, monkeypatch, Rec(), ["endpoints"])
    assert r.exit_code == 0, r.output
    n = len(json.loads(RECORD.read_text())["entries"]) + 5 + len(OWNER_2026_11_27) + OWNER_2026_11_29 + LATER \
        + KILO_GATEWAY + CLIENT_DEFAULTS
    assert r.output.count("\n") == n + 1 and "deepseek-anth" in r.output and "(local)" in r.output
    r = run(tmp_path, monkeypatch, Rec(), ["endpoints", "--json"])
    rows = json.loads(r.output)
    assert len(rows) == n and {"name", "base_url", "api_style", "auth", "region", "local", "docs"} <= set(rows[0])
    assert "endpoints" in shell.CORE_TABLE and shell.CORE_TABLE["endpoints"].model_param is None
    assert not (tmp_path / "home").exists()                     # read-only: creates nothing


def test_t8_no_key_by_name(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "groq", "--no-key"])
    assert r.exit_code == 0, r.output
    assert api.log[0]["url"] == "https://api.groq.com/openai/v1/models" and "authorization" not in api.log[0]["headers"]


def test_f1_no_key_by_an_anthropic_bearer_name_and_a_user_entry(tmp_path, monkeypatch):
    """Work review F1: the entry's default header is filled only for keyed runs."""
    api = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api, ["probe", "zai-anth", "--no-key"])
    assert r.exit_code == 0, r.output
    assert len(api.log) == 1 and api.log[0]["url"] == "https://api.z.ai/api/anthropic/v1/models"
    assert not any(k in api.log[0]["headers"] for k in ("authorization", "x-api-key"))
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    (home / "endpoints.yaml").write_text(yaml.safe_dump(doc(entry(name="my-gw", api_style="anthropic",
                                                                  base_url="https://gw.example/anthropic"))))
    api = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api, ["probe", "my-gw", "--no-key"])
    assert r.exit_code == 0, r.output
    assert len(api.log) == 1 and api.log[0]["url"] == "https://gw.example/anthropic/v1/models"
    api = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api, ["probe", "zai-anth", "--no-key", "--auth-header", "bearer"])
    assert r.exit_code == 2 and "--auth-header" in r.output and api.log == []     # typed by the user: refused


# ================================================================ T9: --auth-header

def test_t9_anthropic_bearer_and_default(tmp_path, monkeypatch):
    api = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api, ["probe", AURL, "--style", "anthropic", "--model", "m-1", "--auth-header",
                                         "bearer", "--no-guardrails"])
    assert r.exit_code == 0, r.output
    keyed = [x for x in api.log if x["method"] == "POST"]
    assert keyed and all(x["headers"].get("authorization") == f"Bearer {KEY}" and "x-api-key" not in x["headers"]
                         for x in keyed)
    lz = ModelLens(tmp_path / "cli.sqlite", tmp_path / "out")
    p = lz.store.find_by_target("endpoint", AURL, "m-1")
    lz.close()
    assert p.get("deployment.auth_header_used") == "bearer"
    api2 = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api2, ["probe", AURL + "/x", "--style", "anthropic", "--model", "m-1",
                                          "--no-guardrails"])
    assert r.exit_code == 0
    assert all(x["headers"].get("x-api-key") == KEY for x in api2.log)
    lz = ModelLens(tmp_path / "cli.sqlite", tmp_path / "out")
    assert "deployment.auth_header_used" not in lz.store.find_by_target("endpoint", AURL + "/x", "m-1").fields
    lz.close()


def test_t9_explicit_header_beats_the_name(tmp_path, monkeypatch):
    api = Rec("anthropic")
    r = run(tmp_path, monkeypatch, api, ["probe", "zai-anth", "--model", "m-1", "--auth-header", "x-api-key",
                                         "--no-guardrails"])
    assert r.exit_code == 0, r.output
    assert all(x["headers"].get("x-api-key") == KEY and "authorization" not in x["headers"] for x in api.log)


def test_t9_openai_style_x_api_key_is_a_usage_error(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "http://127.0.0.1:1/v1", "--auth-header", "x-api-key"])
    assert r.exit_code != 0 and "--auth-header" in r.output and api.log == []
    with pytest.raises(ValueError):
        ep.check_auth_header("openai", "x-api-key")
    with pytest.raises(ValueError):
        ep.check_auth_header("anthropic", "basic")


def test_t9_redirect_to_another_origin_carries_neither_header():
    sent = []

    def api(method, url, headers, body):
        sent.append((url, dict(headers)))
        if url.startswith("http://127.0.0.1:1/"):
            return 307, {"location": "http://127.0.0.1:2/v1/messages"}, {"_text": ""}
        return 200, {}, {}
    c = ep.client_for(AURL, "m-1", "anthropic", KEY, api, auth_header="bearer")
    status, _, _ = c._http("POST", "/messages", {"x": 1})
    assert status == 307 and len(sent) == 1                     # the other origin never gets a request
    assert sent[0][1].get("authorization") == f"Bearer {KEY}"


def test_t9_auth_none_endpoint_still_sends_the_key_with_a_note(tmp_path, monkeypatch):
    api = Rec()
    r = run(tmp_path, monkeypatch, api, ["probe", "ollama", "--model", "m-1", "--no-guardrails"])
    assert r.exit_code == 0, r.output
    assert "expects no key" in r.stderr
    assert api.log[-1]["headers"].get("authorization") == f"Bearer {KEY}"


# ================================================================ M6: every ChatClient gets the header

def bearer_profile(lz, api):
    p, _ = lz.probe(AURL, "m-1", "anthropic", api_key=KEY, guardrails=False, transport=api,
                    auth_header="bearer")
    assert p.get("deployment.auth_header_used") == "bearer"
    api.log.clear()
    return p


def only_bearer(log):
    return log and all(x["headers"].get("authorization") == f"Bearer {KEY}" and "x-api-key" not in x["headers"]
                       for x in log)


def test_m6_client_for_reads_the_profile():
    p = SimpleNamespace(get=lambda f, d=None: "bearer" if f == "deployment.auth_header_used" else d)
    c = ep.client_for(AURL, "m", "anthropic", KEY, FakeAPI(), profile=p)
    assert c._headers()["authorization"] == f"Bearer {KEY}" and "x-api-key" not in c._headers()
    c = ep.client_for(AURL, "m", "anthropic", KEY, FakeAPI())
    assert c._headers()["x-api-key"] == KEY
    c = ep.client_for("http://127.0.0.1:1/v1", "m", "openai", KEY, FakeAPI(), profile=p)
    assert c._headers()["authorization"] == f"Bearer {KEY}"


def test_m6_rest_auth_header(tmp_path):
    from starlette.testclient import TestClient

    from modellens import api as api_mod
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    app = api_mod.create_app(lz)
    c = TestClient(app)
    r = c.post("/probe", json={"base_url": "http://127.0.0.1:1/v1", "auth_header": "x-api-key"})
    assert r.status_code == 400 and "auth" in r.text
    lz.close()
