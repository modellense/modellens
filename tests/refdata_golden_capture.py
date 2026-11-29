# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The A6 golden of plan mll-aa 0.1.0 (core 0.31.1): every `mll refdata` command's output and the price check, without
mll-aa, captured from the unchanged 0.31.0 code (tests/golden/refdata-v0.31.0.json).

Reproducible on any day and machine: the clock is frozen at FROZEN (every `datetime.now`/`date.today` mll reads), the
home is a temporary folder (its path printed as <HOME>), profile IDs (random) are printed as <P1>, <P2>, ... and the
models.dev replies come in process from `scripts/test_server.py` (the trimmed copy of the owner-approved record).
Plugins are off. Regenerate (only at a release that is meant to change these bytes):
    uv run python tests/refdata_golden_capture.py --write
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "refdata-v0.31.0.json"
FROZEN = _dt.datetime(2026, 11, 26, 12, 0, 0, tzinfo=_dt.timezone.utc)
MODELSDEV_URL = "http://127.0.0.1:9/api.json"
BASES = ("http://127.0.0.1:9/a/v1", "http://127.0.0.1:9/b/v1", "http://127.0.0.1:9/c/v1", "http://127.0.0.1:9/d/v1",
         "http://127.0.0.1:9/e/v1")
REF_FIELDS = ("deployment.reference_model", "deployment.reference_price", "deployment.price_ratio",
              "deployment.rogue_indicators")


class _FrozenDatetime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return FROZEN if tz is not None else FROZEN.replace(tzinfo=None)

    @classmethod
    def utcnow(cls):
        return FROZEN.replace(tzinfo=None)


class _FrozenDate(_dt.date):
    @classmethod
    def today(cls):
        return FROZEN.date()


@contextlib.contextmanager
def frozen_clock():
    """Every `datetime`/`date` name bound to the real classes (the datetime module and each loaded modellens module)
    points at the frozen ones while inside."""
    real = {"datetime": _dt.datetime, "date": _dt.date}
    fake = {"datetime": _FrozenDatetime, "date": _FrozenDate}
    patched = []
    mods = [_dt] + [m for n, m in list(sys.modules.items()) if n.startswith("modellens") and m is not None]
    for m in mods:
        for name in ("datetime", "date"):
            if getattr(m, name, None) is real[name]:
                setattr(m, name, fake[name])
                patched.append((m, name))
    try:
        yield
    finally:
        for m, name in patched:
            setattr(m, name, real[name])


def _stub_transport(body=None):
    """models.dev from the test server's in-process app (or a fixed body), honouring the client's max_bytes."""
    from modellens.detectors import endpoint as ep
    sys.path.insert(0, str(ROOT / "tests"))
    import stub_harness as rc
    from starlette.testclient import TestClient
    client = TestClient(rc.test_server().make_stub_app(mode="refdata-modelsdev", max_requests=2000))

    def transport(method, url, headers, req_body, max_bytes=ep.MAX_LISTING_BYTES):
        if body is not None:
            raw = json.dumps(body).encode()
            return 200, {}, ep.parse_body(raw[:max_bytes], len(raw) > max_bytes)
        r = client.request(method, urlsplit(url).path, json=req_body, headers=headers)
        raw, cut = ep.read_capped(iter([r.content]), max_bytes)
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, ep.parse_body(raw, cut)
    return transport


def _sonnet(price: float) -> dict:
    return {"anthropic": {"id": "anthropic", "models": {"claude-sonnet-4-5": {
        "id": "claude-sonnet-4-5", "name": "Claude Sonnet 4.5", "canonical_model_id": "anthropic/claude-sonnet-4-5",
        "cost": {"input": price, "output": 15}}}}}


def capture() -> dict:
    """{step: {"exit": code, "out": text}} and the price check's stored fields, normalised."""
    from click.testing import CliRunner

    from modellens import cli, plugins
    from modellens.detectors import endpoint as ep
    from modellens.refdata import store as rs
    from modellens.schemas import Evidence, Target
    from modellens.service import ModelLens

    tmp = Path(tempfile.mkdtemp(prefix="mll-refdata-golden-"))
    home = tmp / "home"
    env = {"MODELLENS_HOME": str(home), "MODELLENS_PLUGINS": "none",
           "MODELLENS_REFDATA_SNAPSHOT": str(ROOT / "modellens" / "refdata" / "snapshot.json"),
           "MODELLENS_REFDATA_MODELSDEV_URL": MODELSDEV_URL}
    saved = {k: os.environ.get(k) for k in [*env, "MODELLENS_DB", "MODELLENS_API_KEY"]}
    os.environ.update(env)
    for k in ("MODELLENS_DB", "MODELLENS_API_KEY"):
        os.environ.pop(k, None)
    plugins._STATE["key"] = None
    rs._CACHE.clear()
    out: dict = {}
    pids: list[str] = []
    real_transport = ep.requests_transport

    def norm(text: str) -> str:
        text = text.replace(str(home), "<HOME>").replace(str(tmp), "<TMP>")
        for i, pid in enumerate(pids):
            text = text.replace(pid, f"<P{i + 1}>")
        return text

    lens = ModelLens(tmp / "db.sqlite", tmp / "out")

    def run(step: str, *args, transport=None) -> None:
        ep.requests_transport = transport or real_transport
        try:
            r = CliRunner().invoke(cli.main, list(args), obj=lens, catch_exceptions=False)
        finally:
            ep.requests_transport = real_transport
        rs._CACHE.clear()
        out[step] = {"argv": [norm(a) for a in args], "exit": r.exit_code, "out": norm(r.output)}

    def profile(served: str, base: str, prompt: str | None = None, completion: str | None = None,
                unit: str = "USD per token"):
        ev = [Evidence(field="identity.name", value=served, confidence=0.9, source="endpoint:response.model")]
        if prompt is not None:
            ev.append(Evidence(field="deployment.listed_price", value={"prompt": prompt, "completion": completion,
                                                                       "unit": unit},
                               confidence=0.6, source="listing:openrouter", note="listed by the endpoint"))
        p = lens._upsert(Target(kind="endpoint", location=base, model_hint=served, api_style="openai"), ev)
        pids.append(p.id)
        return p

    def fields(step: str) -> None:
        out[step] = {}
        for i, pid in enumerate(pids):
            p = lens.get(pid)
            out[step][f"<P{i + 1}>"] = json.loads(norm(json.dumps({k: p.get(k) for k in REF_FIELDS}, sort_keys=True,
                                                                   default=str)))

    try:
        with frozen_clock():
            run("status-snapshot", "refdata", "status")
            run("status-snapshot-json", "refdata", "status", "--json")
            run("diff-none", "refdata", "diff")
            run("plan-only", "refdata", "update", "--plan-only")
            run("plan-only-json", "refdata", "update", "--plan-only", "--json")
            run("plan-only-creators", "refdata", "update", "--source", "creators", "--plan-only")
            run("unknown-source", "refdata", "update", "--source", "nosuch")
            # the price check from the shipped snapshot (no refdata.sqlite yet)
            profile("gpt-4o", BASES[0], "0.00000025", "0.000001")             # 10% of 2.50/10.00
            profile("gpt-4o", BASES[1], "0.0000015", "0.000006")              # 60%
            profile("gpt-4o", BASES[2], "0.000003", "0.000012", unit="not stated")
            profile("claude-haiku-4.5", BASES[3])
            profile("no-such-model-zz", BASES[4])
            fields("price-check-snapshot")
            run("update", "refdata", "update", transport=_stub_transport())
            run("update-again", "refdata", "update", transport=_stub_transport())
            run("status", "refdata", "status")
            run("status-json", "refdata", "status", "--json")
            fields("price-check-store")
            for name in ("claude-haiku-4.5", "gpt-4o", "deepseek-v4-pro", "no-such-model-zz", "claude"):
                run(f"show-{name}", "refdata", "show", name)
                run(f"show-{name}-json", "refdata", "show", name, "--json")
            for i in range(len(pids)):
                run(f"show-P{i + 1}", "refdata", "show", pids[i])
            run("show-P1-json", "refdata", "show", pids[0], "--json")
            run("map", "refdata", "map", pids[4], "anthropic/claude-haiku-4-5")
            run("map-again", "refdata", "map", pids[4], "anthropic/claude-haiku-4-5")
            run("map-unknown", "refdata", "map", pids[4], "nosuch/model")
            run("show-P5-mapped", "refdata", "show", pids[4])
            fields("price-check-mapped")
            run("unmap", "refdata", "unmap", pids[4])
            run("diff", "refdata", "diff")
            run("diff-json", "refdata", "diff", "--json")
            run("update-sonnet-conflict", "refdata", "update", "--source", "models.dev",
                transport=_stub_transport(_sonnet(4.00)))
            run("show-sonnet-conflict", "refdata", "show", "claude-sonnet-4-5")
            run("show-sonnet-conflict-json", "refdata", "show", "claude-sonnet-4-5", "--json")
            run("diff-after-conflict", "refdata", "diff")
            run("status-after-conflict", "refdata", "status")
            run("show-P1-text", "show", pids[0])
            run("triage", "triage")
            fields("price-check-final")
    finally:
        lens.close()
        ep.requests_transport = real_transport
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        plugins._STATE["key"] = None
        rs._CACHE.clear()
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)
    return out


def dumps(doc: dict) -> str:
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n"


if __name__ == "__main__":
    os.environ["MODELLENS_PLUGINS"] = "none"
    doc = capture()
    if "--write" in sys.argv:
        GOLDEN.write_text(dumps(doc), encoding="utf-8")
        print(f"wrote {GOLDEN} ({len(doc)} steps)")
    else:
        sys.stdout.write(dumps(doc))
