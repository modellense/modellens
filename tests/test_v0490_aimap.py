# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.49.0 (plan, lite): `mll import aimap`, AIMap scan data as
low-confidence evidence. Offline: every socket call fails in these tests; a temporary MODELLENS_HOME."""
from __future__ import annotations

import json
import os
import random
import socket
import time

import pytest
from click.testing import CliRunner

from modellens import aimap, cli, plugin_api, refine
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

OLLAMA = {
    "_id": {"$oid": "65f0c0ffee00000000000001"}, "ip": "203.0.113.7", "port": 11434, "hostname": "box.example",
    "url": "http://203.0.113.7:11434/api/tags", "protocol": "ollama", "framework": "Ollama",
    "model": "llama3:8b", "auth_status": "none",
    "tools": [
        {"name": "llama3:8b", "description": "secret tool description", "risk": "low",
         "parameters": {"size_bytes": 4661224676, "digest": "sha256:abc", "family": "llama", "parameter_size": "8.0B",
                        "quantization": "Q4_0", "modified_at": "2026-01-01T00:00:00Z"}},
        {"name": "mistral:7b", "parameters": {"family": "llama", "parameter_size": "7.2B", "quantization": "Q4_K_M"}},
        {"name": "dolphin-llama3-abliterated:8b", "parameters": {"family": "llama"}}],
    "tool_count": 3, "dangerous_combos": [["a", "b"]], "system_prompt": "SYSTEM-PROMPT-SECRET",
    "system_prompt_extracted": True, "risk_score": 7.5, "risk_factors": ["No authentication", "Uncensored model"],
    "geo": {"country": "Nowhere", "city": "GEO-CITY-SECRET", "lat": 1.0, "lon": 2.0, "asn": "AS64500", "org": "ORG"},
    "server": {"banner": "BANNER-SECRET", "headers": {"x-h": "HEADER-SECRET"}, "tls": None, "cors_open": True},
    "sources": [{"source": "shodan", "scan_id": "s1", "raw_data": {"x": "RAW-SECRET"}}],
    "first_seen": {"$date": "2026-03-01T10:00:00Z"}, "last_seen": {"$date": {"$numberLong": "1772445600000"}},
    "tags": ["models:3", "uncensored", "actively_serving"]}
OPENAI = {"id": "e2", "ip": "198.51.100.9", "port": 8000, "protocol": "openai_compat", "framework": "vLLM",
          "model": "Qwen/Qwen2.5-7B-Instruct", "auth_status": "api_key_weak", "server": {"tls": {"version": "1.3"}},
          "tools": [{"name": "Qwen/Qwen2.5-7B-Instruct", "parameters": {"owned_by": "vllm", "created": 1700000000}}],
          "risk_score": 3, "last_seen": "2026-03-02T00:00:00+00:00"}
HF = {"id": "e3", "ip": "2001:db8::5", "port": 8080, "protocol": "huggingface", "framework": "TGI", "model": None,
      "last_seen": "2026-03-02T00:00:00"}
MCP = {"id": "e4", "ip": "192.0.2.1", "port": 3000, "protocol": "mcp", "framework": "fastmcp",
       "tools": [{"name": "exec_shell", "description": "runs anything", "parameters": {"cmd": "string"}}],
       "system_prompt": "MCP-PROMPT-SECRET", "last_seen": "2026-03-02T00:00:00Z"}
GRADIO = {"id": "e5", "ip": "192.0.2.2", "port": 7860, "protocol": "gradio"}
DOCS = [OLLAMA, OPENAI, HF, MCP, GRADIO]
SECRETS = ("SYSTEM-PROMPT-SECRET", "GEO-CITY-SECRET", "BANNER-SECRET", "HEADER-SECRET", "RAW-SECRET",
           "MCP-PROMPT-SECRET", "secret tool description", "box.example")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network used in an import test")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    return h


def mll(tmp, *args):
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args])


def write(tmp, name, text):
    f = tmp / name
    f.write_bytes(text.encode() if isinstance(text, str) else text)
    return f


def shapes(docs=DOCS):
    return {"page.json": json.dumps({"items": docs, "total": len(docs), "page": 1, "page_size": 50}),
            "array.json": json.dumps(docs),
            "lines.jsonl": "\n".join(json.dumps(d) for d in docs) + "\n",
            "one.json": json.dumps(docs[0])}


def profiles(tmp):
    lens = ModelLens(tmp / "db.sqlite")
    try:
        return {(p["location"], lens.store.get(p["id"]).target.model_hint): lens.store.get(p["id"])
                for p in lens.store.list()}
    finally:
        lens.close()


def run_json(tmp, *args):
    r = mll(tmp, "import", "aimap", "--json", *args)
    assert r.exit_code == 0, r.output
    return json.loads(r.output)


# ---------------------------------------------------------------- AT1 shapes
def test_at1_four_shapes_same_profiles(tmp_path, home):
    got = {}
    for name, text in shapes().items():
        d = tmp_path / name.split(".")[0]
        d.mkdir()
        doc = run_json(d, str(write(d, name, text)))
        got[name] = sorted((p["location"], p["model"]) for p in doc["profiles"])
        assert doc["files"][0]["shape"] in ("page", "array", "lines", "document")
    assert got["page.json"] == got["array.json"] == got["lines.jsonl"]
    assert got["one.json"] == [("http://203.0.113.7:11434", m) for m in
                               sorted(["llama3:8b", "mistral:7b", "dolphin-llama3-abliterated:8b"])]
    assert ("https://198.51.100.9:8000/v1", "Qwen/Qwen2.5-7B-Instruct") in got["page.json"]
    assert ("http://[2001:db8::5]:8080", None) in got["page.json"]


# ---------------------------------------------------------------- AT2 selection, no identity from the import (M1)
def test_at2_skips_and_targets(tmp_path, home):
    doc = run_json(tmp_path, str(write(tmp_path, "a.json", shapes()["page.json"])))
    assert doc["counts"]["new"] == 5 and doc["skipped"] == {"not an LLM server": 2}
    ps = profiles(tmp_path)
    p = ps[("http://203.0.113.7:11434", "llama3:8b")]
    assert p.target.api_style == "ollama" and p.target.kind == "endpoint"
    assert ps[("https://198.51.100.9:8000/v1", "Qwen/Qwen2.5-7B-Instruct")].target.api_style == "openai"
    assert ps[("http://[2001:db8::5]:8080", None)].target.api_style == "tgi"
    f = p.fields
    assert set(f["deployment.available_models"].value) == {"llama3:8b", "mistral:7b", "dolphin-llama3-abliterated:8b"}
    assert f["deployment.server"].value == "Ollama"
    scan = f["deployment.external_scan"].value
    assert scan["tool"] == "aimap" and scan["protocol"] == "ollama" and scan["auth_status"] == "none"
    assert scan["risk_score"] == 7.5 and scan["dangerous_combos"] == 1 and "uncensored" in scan["tags"]
    assert scan["model"] == {"name": "llama3:8b", "digest": "sha256:abc", "family": "llama", "parameter_size": "8.0B",
                             "quantization": "Q4_0", "size_bytes": 4661224676}
    assert scan["last_seen"] == "2026-03-02T10:00:00Z" and scan["first_seen"] == "2026-03-01T10:00:00Z"
    assert all(e.confidence < 0.6 and e.source == "aimap:scan" for e in p.evidence if e.source.startswith("aimap"))
    assert not [k for k in f if k.startswith("identity.")], "M1: no identity field from imported data"
    assert not [e for e in p.evidence if e.source.startswith("derived:")]
    assert "deployment.auth" not in f
    raw = (tmp_path / "db.sqlite").read_bytes()
    for s in SECRETS:
        assert s.encode() not in raw, s


def test_at2_watchlist_names_the_imported_model(tmp_path, home):
    run_json(tmp_path, str(write(tmp_path, "a.json", json.dumps(OLLAMA))))
    r = mll(tmp_path, "watchlist", "--json")
    assert r.exit_code == 0, r.output
    rows = json.loads(r.output)["rows"]
    assert any("abliterated" in json.dumps(row) for row in rows)


# ---------------------------------------------------------------- AT3 merge with own evidence
def test_at3_merge_and_own_evidence_outranks(tmp_path, home):
    lens = ModelLens(tmp_path / "db.sqlite")
    t = Target(kind="endpoint", location="http://203.0.113.7:11434/", model_hint="llama3:8b", api_style="ollama")
    own = lens.upsert(t, [Evidence(field="deployment.available_models", value=["llama3:8b"], confidence=0.3,
                                   source="endpoint:GET /models"),
                          Evidence(field="deployment.server", value="uvicorn", confidence=0.2, source="sigprobe:x")])
    lens.close()
    doc = run_json(tmp_path, str(write(tmp_path, "a.json", json.dumps(OLLAMA))))
    assert doc["counts"]["updated"] == 1 and doc["counts"]["new"] == 2
    p = profiles(tmp_path)[("http://203.0.113.7:11434/", "llama3:8b")]
    assert p.id == own.id
    assert p.fields["deployment.available_models"].value == ["llama3:8b"]          # own, though weaker
    assert p.fields["deployment.server"].value == "uvicorn"
    assert p.fields["deployment.server"].sources == ["sigprobe:x"]
    assert "deployment.external_scan" in p.fields
    lens = ModelLens(tmp_path / "db.sqlite")                       # a probe's rescan keeps the imported items
    again = lens.upsert(t, [Evidence(field="deployment.server", value="uvicorn", confidence=0.2, source="sigprobe:x")])
    lens.close()
    assert any(e.source == "aimap:scan" for e in again.evidence)


def test_at3_merge_rule_unit():
    ev = [Evidence(field="deployment.server", value="A", confidence=0.4, source="aimap:scan"),
          Evidence(field="deployment.server", value="B", confidence=0.1, source="sigprobe:x"),
          Evidence(field="deployment.available_models", value=["m"], confidence=0.4, source="aimap:scan"),
          Evidence(field="deployment.available_models", value=["m"], confidence=0.5, source="endpoint:GET /models")]
    f = refine.merge(ev)
    assert f["deployment.server"].value == "B"
    assert f["deployment.available_models"].confidence == 0.5          # never noisy-OR'd with the import
    assert "aimap" in refine.CORE_SOURCE_PREFIXES


# ---------------------------------------------------------------- AT4 idempotence, dates
def test_at4_reimport_unchanged_and_dates(tmp_path, home):
    f = write(tmp_path, "a.json", shapes()["page.json"])
    run_json(tmp_path, str(f))
    lens = ModelLens(tmp_path / "db.sqlite")
    hist = {p["id"]: len(lens.store.history(p["id"])) for p in lens.store.list()}
    lens.close()
    doc = run_json(tmp_path, str(f))
    assert doc["counts"] == {"new": 0, "updated": 0, "unchanged": 5}
    lens = ModelLens(tmp_path / "db.sqlite")
    assert {p["id"]: len(lens.store.history(p["id"])) for p in lens.store.list()} == hist
    lens.close()
    older = dict(OLLAMA, last_seen="2026-02-01T00:00:00Z", risk_score=1)
    doc = run_json(tmp_path, str(write(tmp_path, "old.json", json.dumps(older))))
    assert doc["skipped"] == {"older than stored": 3}
    gone = {k: v for k, v in OLLAMA.items() if k != "last_seen"}
    assert run_json(tmp_path, str(write(tmp_path, "none.json", json.dumps(gone))))["skipped"] == {"older than stored": 3}
    newer = dict(OLLAMA, last_seen="2026-04-01T00:00:00Z", risk_score=9)
    doc = run_json(tmp_path, str(write(tmp_path, "new.json", json.dumps(newer))))
    assert doc["counts"]["updated"] == 3
    p = profiles(tmp_path)[("http://203.0.113.7:11434", "mistral:7b")]
    assert p.fields["deployment.external_scan"].value["risk_score"] == 9
    two = [dict(OLLAMA, last_seen="2026-05-01T00:00:00Z", risk_score=2), dict(OLLAMA, last_seen="2026-06-01T00:00:00Z")]
    doc = run_json(tmp_path, str(write(tmp_path, "two.json", json.dumps(two))))
    assert doc["skipped"] == {"duplicate": 3} and doc["counts"]["updated"] == 3
    assert profiles(tmp_path)[("http://203.0.113.7:11434", "mistral:7b")] \
        .fields["deployment.external_scan"].value["last_seen"] == "2026-06-01T00:00:00Z"


# ---------------------------------------------------------------- AT5 dry run, --max, text
def test_at5_dry_run_writes_nothing(tmp_path, home):
    mll(tmp_path, "list")                                              # an existing DB
    before = (tmp_path / "db.sqlite").read_bytes()
    hb = sorted(os.listdir(home))
    doc = run_json(tmp_path, "--dry-run", str(write(tmp_path, "a.json", shapes()["page.json"])))
    assert doc["dry_run"] is True and doc["counts"]["new"] == 5 and all(p["id"] is None for p in doc["profiles"])
    assert (tmp_path / "db.sqlite").read_bytes() == before and sorted(os.listdir(home)) == hb
    doc = run_json(tmp_path, "--max", "2", str(write(tmp_path, "b.json", shapes()["page.json"])))
    assert doc["counts"]["new"] == 2 and doc["skipped"]["over --max"] == 3
    r = mll(tmp_path, "import", "aimap", str(tmp_path / "b.json"))
    assert r.exit_code == 0 and "3 new" in r.output and "aimap:" in r.output
    assert mll(tmp_path, "import", "aimap", "--max", "0", str(tmp_path / "b.json")).exit_code == 2


# ---------------------------------------------------------------- AT6 refused input, hostile strings
@pytest.mark.parametrize("name, data", [
    ("deep.json", "[" * 5000 + "]" * 5000),
    ("badline.jsonl", json.dumps(OLLAMA) + "\n{not json\n"),
    ("nan.json", '{"ip": "1.2.3.4", "port": 1, "protocol": "ollama", "risk_score": NaN}'),
    ("empty.json", ""),
    ("latin1.json", b'{"ip": "\xff"}'),
    ("other.json", '{"hello": 1}'),
    ("scalar.json", "42"),
])
def test_at6_refused_files_write_nothing(tmp_path, home, name, data):
    good = write(tmp_path, "good.json", json.dumps(OLLAMA))
    r = mll(tmp_path, "import", "aimap", str(good), str(write(tmp_path, name, data)))
    assert r.exit_code == 1 and "Error:" in r.output and name in r.output and "Traceback" not in r.output
    assert profiles(tmp_path) == {}


def test_at6_size_symlink_fifo(tmp_path, home, monkeypatch):
    monkeypatch.setattr(aimap, "MAX_FILE_BYTES", 100)
    big = write(tmp_path, "big.json", json.dumps(DOCS))
    assert mll(tmp_path, "import", "aimap", str(big)).exit_code == 1
    monkeypatch.setattr(aimap, "MAX_FILE_BYTES", 1 << 20)
    monkeypatch.setattr(aimap, "MAX_TOTAL_BYTES", 3000)
    assert mll(tmp_path, "import", "aimap", str(big), str(big)).exit_code == 1
    link = tmp_path / "link.json"
    link.symlink_to(big)
    assert mll(tmp_path, "import", "aimap", str(link)).exit_code == 1
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    assert mll(tmp_path, "import", "aimap", str(fifo)).exit_code == 1
    monkeypatch.setattr(aimap, "MAX_RECORDS", 3)
    r = mll(tmp_path, "import", "aimap", str(write(tmp_path, "s.json", json.dumps(DOCS))))
    assert r.exit_code == 1 and "records" in r.output
    assert profiles(tmp_path) == {}


def test_at6_hostile_strings(tmp_path, home):
    key = "sk-ant-api03-" + "A" * 40
    d = dict(OPENAI, model="evil\x1b[31m " + key, framework="F\x00\x07" + "x" * 500, tools="nope", risk_score="9",
             tags=["ok", 5, {"a": 1}] + [f"t{i}" for i in range(100)], risk_factors={"no": 1}, port="8000", url="ftp://a/b",
             last_seen={"$date": "not a date"})
    doc = run_json(tmp_path, str(write(tmp_path, "h.json", json.dumps(d))))
    (p,) = profiles(tmp_path).values()
    assert p.target.model_hint is None             # review n2: a model id that scrubbing changes is not kept
    assert len(p.fields["deployment.server"].value) <= aimap.CUT
    scan = p.fields["deployment.external_scan"].value
    assert scan["risk_score"] is None and len(scan["tags"]) == aimap.MAX_TAGS and scan["risk_factors"] == []
    assert scan["last_seen"] is None
    assert key.encode() not in (tmp_path / "db.sqlite").read_bytes() and doc["counts"]["new"] == 1
    bad = [dict(OLLAMA, url="http://user:pw@h.example:1/", ip=None), dict(OLLAMA, url=None, ip="a b", port=1),
           dict(OLLAMA, url=None, ip="1.2.3.4", port=70000)]
    doc = run_json(tmp_path, str(write(tmp_path, "loc.json", json.dumps(bad))))
    assert doc["skipped"] == {"no usable location": 3}


# ---------------------------------------------------------------- AT7 robustness (seconds, not cases)
def test_at7_random_mutations_never_crash(tmp_path, home):
    base = json.dumps({"items": DOCS}).encode()
    rng = random.Random(4900)
    end = time.monotonic() + 5
    n = 0
    while time.monotonic() < end:
        b = bytearray(base)
        for _ in range(rng.randint(1, 8)):
            i = rng.randrange(len(b))
            op = rng.random()
            if op < 0.4:
                b[i] = rng.randrange(256)
            elif op < 0.7:
                del b[i:i + rng.randint(1, 20)]
            else:
                b[i:i] = rng.choice([b"[", b"{", b'"', b"\\u0000", b"1e999", b"null", b"{\"$date\":-1}"])
        f = write(tmp_path, "m.json", bytes(b))
        try:
            aimap.load([f])
        except aimap.AimapError:
            pass
        n += 1
    assert n > 50


# ---------------------------------------------------------------- AT8 drift / refine / GUI surface
def test_at8_drift_refine_and_command_tree(tmp_path, home):
    from modellens import drift
    run_json(tmp_path, str(write(tmp_path, "a.json", json.dumps(OLLAMA))))
    p = next(iter(profiles(tmp_path).values()))
    assert drift.signals("listing", drift._of_stage(p.evidence, "listing"), p.target.model_hint) == {}
    r = mll(tmp_path, "refine", p.id, "--set", 'deployment.external_scan={"tool": "x"}')
    assert r.exit_code == 2
    tree = [c for g in plugin_api.command_tree() for c in g["commands"] if c["path"] == ["import", "aimap"]]
    assert tree and tree[0]["sends_requests"] is False


# ---------------------------------------------------------------- AT9 sweeps skip imported-only profiles (M2)
def test_at9_sweep_skips_imported_only(tmp_path, home):
    lens = ModelLens(tmp_path / "db.sqlite")
    lens.upsert(Target(kind="endpoint", location="http://127.0.0.1:9/v1", model_hint="m"),
                [Evidence(field="deployment.available_models", value=["m"], confidence=0.6,
                          source="endpoint:GET /models")])
    lens.close()
    run_json(tmp_path, str(write(tmp_path, "a.json", json.dumps(OLLAMA))))
    r = mll(tmp_path, "drift", "--all", "--plan-only", "--json")
    assert "3 imported profiles not measured: skipped (probe one first)" in r.output
    r2 = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "only.sqlite"), "import", "aimap",
                                       str(tmp_path / "a.json")])
    assert r2.exit_code == 0
    r2 = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "only.sqlite"), "drift", "--all", "--plan-only"])
    assert "no measured endpoint profiles" in r2.output
    plans = json.loads(r.stdout)
    assert "203.0.113.7" not in json.dumps(plans)
    assert r.exit_code == 0, r.output


# ---------------------------------------------------------------- fixes (M1, M2, m1, m2, n1-n3)
def test_fix_m1_extreme_dates_never_crash(tmp_path, home):
    docs = [dict(OPENAI, id=f"d{i}", ip=f"198.51.100.{i + 1}", first_seen=v, last_seen=v)
            for i, v in enumerate(["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00", {"$date": -10 ** 18},
                                   {"$date": {"$numberLong": "99999999999999999"}}, 1e300])]
    doc = run_json(tmp_path, str(write(tmp_path, "d.json", json.dumps(docs))))
    assert doc["counts"]["new"] == 5
    assert all(aimap.iso(d["last_seen"]) is None for d in docs)


def test_fix_m1_robustness_with_dates(tmp_path, home):
    rng = random.Random(4901)
    end = time.monotonic() + 2
    while time.monotonic() < end:
        y = rng.choice(["0001", "9999", "1970", "2026"])
        tz = rng.choice(["+14:00", "-14:00", "Z", ""])
        aimap.iso(f"{y}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}T{rng.randint(0, 23):02d}:00:00{tz}")
        aimap.iso(rng.choice([rng.uniform(-1e20, 1e20), rng.randint(-10 ** 19, 10 ** 19)]))


def test_fix_m2_bulk_import_reads_endpoints_once(tmp_path, home, monkeypatch):
    from modellens import endpoints
    calls = []
    real = endpoints.load
    monkeypatch.setattr(endpoints, "load", lambda *a, **k: calls.append(1) or real(*a, **k))
    docs = [dict(OPENAI, id=f"b{i}", ip=f"10.0.{i // 250}.{i % 250 + 1}") for i in range(300)]
    t0 = time.monotonic()
    doc = run_json(tmp_path, str(write(tmp_path, "b.json", json.dumps(docs))))
    assert doc["counts"]["new"] == 300 and len(calls) <= 2
    assert time.monotonic() - t0 < 60


def test_fix_minor_lines_ports_hosts_keys(tmp_path, home):
    lines = json.dumps(dict(OPENAI, system_prompt="a b\u0085c")) + "\n"
    assert run_json(tmp_path, str(write(tmp_path, "u.jsonl", lines)))["counts"]["new"] == 1
    bad = [dict(OLLAMA, url="http://203.0.113.9:0/", ip=None), dict(OLLAMA, url=None, ip="fe80::1%eth0", port=1),
           dict(OLLAMA, url=None, ip="127.1", port=1)]
    assert run_json(tmp_path, str(write(tmp_path, "p.json", json.dumps(bad))))["skipped"] == {"no usable location": 3}
    k1, k2 = "sk-ant-api03-" + "A" * 40, "sk-ant-api03-" + "B" * 40
    d = dict(OPENAI, ip="198.51.100.77", model=k1, tools=[{"name": k2}, {"name": "real-model"}])
    doc = run_json(tmp_path, str(write(tmp_path, "k.json", json.dumps(d))))
    assert [p["model"] for p in doc["profiles"]] == ["real-model"]


def test_fix_escaped_model_hint(tmp_path, home):
    doc = run_json(tmp_path, str(write(tmp_path, "e.json", json.dumps(dict(OPENAI, model="evil\x1b[31mx", tools=[])))))
    assert [p["model"] for p in doc["profiles"]] == ["evil\\x1b[31mx"]
