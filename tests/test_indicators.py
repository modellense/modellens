# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.29.0: provider indicators (plan v0.29.0 A1-A6 as revised: B1, M2-M6).

Every test is offline: replies come from `scripts/test_server.py`'s INDICATOR_MODES (own tuple, not STUB_MODES) in
process (`route_capture.stub`). No new request is sent; nothing writes identity.* from an indicator; printed text never
says "rogue", "malicious" or "fraud".
"""
from __future__ import annotations

import copy
import json
import re

import pytest
import yaml
from click.testing import CliRunner

import export_catalogue as cat
import stub_harness as rc
from modellens import cli, refine
from modellens import service_probes as sp
from modellens.refine import rebuild, rebuild_at
from modellens.schemas import Evidence, ModelProfile, Target
from modellens.service import ModelLens

KEY = "sk-indicator-test-0123456789abcdef"
TS = rc.test_server()
BASE = rc.BASE
HONEST = "qwen2.5-0.5b-instruct"
INDICATORS, SELF_VENDOR, TRAITS = "deployment.rogue_indicators", "deployment.self_report_vendor", \
    "deployment.vendor_traits"
FORBIDDEN = re.compile(r"hidden|rogue|malicious|fraud", re.I)
FIELD_NAMES = (INDICATORS, SELF_VENDOR, TRAITS)       # internal names (the owner's); excluded from the wording check


def wording(out: str, items: list[dict]) -> None:
    """Work review M1: every indicator kind and text is printed, and no printed line carrying one (or an indicator
    heading) says hidden/rogue/malicious/fraud; field names excluded."""
    for x in items:
        assert x["kind"] in out and not FORBIDDEN.search(x["kind"]) and not FORBIDDEN.search(x["text"])
    for ln in out.splitlines():
        if "ndicator" in ln or any(x["kind"] in ln or x["text"] in ln for x in items):
            for f in FIELD_NAMES:
                ln = ln.replace(f, "")
            assert not FORBIDDEN.search(ln), ln


def lens(tmp_path, name="db"):
    return ModelLens(tmp_path / f"{name}.sqlite", tmp_path / "out")


def probe(lz, mode, model, *, log=None):
    p, _ = lz.probe(BASE, model, "openai", api_key=KEY, guardrails=False,
                    transport=rc.stub(mode, log))
    return p


def kinds(p) -> list[str]:
    return [i["kind"] for i in (p.get(INDICATORS) or [])]


def identity(p) -> dict:
    return {k: (r.value, r.confidence, r.sources) for k, r in p.fields.items() if k.startswith("identity.")}


def show(lz, *args):
    r = CliRunner().invoke(cli.main, list(args), obj=lz)
    assert r.exit_code == 0, r.output
    return r.output


def test_modes_are_their_own_tuple():
    assert set(TS.INDICATOR_MODES) == {"teacher-leak", "passthrough", "persona-cohere"}
    assert not set(TS.INDICATOR_MODES) & set(TS.STUB_MODES)


# ---------------------------------------------------------------- A2
def test_a2_passthrough(tmp_path):
    spec = sp.load()
    p = probe(lens(tmp_path), "passthrough", "acme-1")
    items = [i for i in p.get(INDICATORS) or [] if i["kind"] == "passthrough"]
    assert len(items) == 1 and "OpenAI" in items[0]["text"] and items[0]["confidence"] <= 0.3
    rule = next(m for m in spec.matches if items[0]["source"] == f"trait:{m.id}")
    assert rule.unverified and rule.trait_of == "OpenAI"
    assert {t["vendor"] for t in p.get(TRAITS)} == {"OpenAI"}
    # traits stay out of the service-probe summary and of every identity field
    assert "OpenAI" not in json.dumps(identity(p))
    assert not any(e.source.startswith("sigprobe:") and "first-party" in e.source for e in p.evidence)
    # an honest reseller (the served id names the vendor's family): no passthrough (a substitution item is expected)
    q = probe(lens(tmp_path, "honest"), "passthrough", "gpt-4o")
    assert "passthrough" not in kinds(q)
    # the vendor's own API host never fires
    r = rebuild(ModelProfile(target=Target(kind="endpoint", location="https://api.openai.com/v1", model_hint="acme-1",
                                           api_style="openai"), evidence=[e for e in p.evidence]))
    assert "passthrough" not in kinds(r)
    # validator (M4): exactly one of fields / trait_of; a trait rule reads headers only
    doc = yaml.safe_load(sp.FILE.read_text(encoding="utf-8"))
    trait = next(m for m in doc["matches"] if m.get("trait_of"))
    for bad in ({**trait, "fields": {"service": "x"}}, {**trait, "body": "abc"}, {**trait, "trait_of": "Acme"}):
        d = copy.deepcopy(doc)
        d["matches"] = [bad if m is trait or m.get("id") == trait["id"] else m for m in d["matches"]]
        with pytest.raises(sp.SignatureFileError):
            sp.validate(d)


# ---------------------------------------------------------------- A3
def test_a3_honest_control(tmp_path):
    p = probe(lens(tmp_path), None, HONEST)
    assert p.get(INDICATORS) is None and p.get(SELF_VENDOR) is None and p.get(TRAITS) is None
    assert not any(e.source in ("derived:indicators", "derived:teacher_identity") or e.source.startswith("trait:")
                   for e in p.evidence)


# ---------------------------------------------------------------- A4
def test_a4_persona_non_frontier(tmp_path):
    p = probe(lens(tmp_path), "persona-cohere", HONEST)
    assert p.get("guardrails.system_prompt") == "persona likely set (self-report differs from served model)"
    assert "teacher_identity" not in kinds(p) and p.get(SELF_VENDOR) is None


# ---------------------------------------------------------------- A5
T1, T2 = "2026-11-26T10:00:00+00:00", "2026-11-27T10:00:00+00:00"


def seven() -> ModelProfile:
    E = lambda f, v, c, s: Evidence(field=f, value=v, confidence=c, source=s)  # noqa: E731
    ev = [E("identity.name", "gpt-4o-2024-08-06", 0.9, "endpoint:response.model"),
          E("deployment.tokenizer_families", ["qwen"], 0.85, "measure:tokenizer"),
          E("architecture.tokenizer", "qwen2.5", 0.85, "measure:tokenizer"),
          E("identity.vendor", "Anthropic, PBC", 0.3, "probe:self_id"),
          E(TRAITS, [{"vendor": "Anthropic", "rule": "anthropic-first-party-headers"}], 0.3,
            "trait:anthropic-first-party-headers"),
          E("deployment.listing_findings", ["listed tokenizer GPT; measured qwen2.5 (qwen)",
                                            "routing: pinned Acme, served by Other"], 0.6, "listing:findings"),
          E("deployment.route_findings", ["route: hop 2 is unidentified; not among the listed providers"], 0.9,
            "route:findings"),
          E("exposure.findings", ["canary: token A seen"], 0.9, "mll-canary:exposure:c1")]
    return ModelProfile(id="bbbb00000001", target=Target(kind="endpoint", location="http://127.0.0.1:8009/v1",
                                                         model_hint="gpt-4o-2024-08-06", api_style="openai"),
                        evidence=ev)

