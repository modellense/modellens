# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.60.0 (owner report 2026-12-10): Probe all never writes two lines the `--targets` reader treats as one
target. The owner's catalogue held `…/api/gateway/chat/completions` and `…/api/gateway/` without a model: one target
once the CLI cuts the chat path (`endpoint.chat_url_base`), so the part was refused ("Lines 213 and 248 name the same
target"). Pure reads; nothing is sent."""
from __future__ import annotations

import pytest

from modellens import probeall, service
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

E = Evidence
KILO = ("https://api.kilo.ai/api/gateway", "https://api.kilo.ai/api/gateway/chat/completions",
        "https://api.kilo.ai/api/gateway/", "https://api.kilo.ai:443/api/gateway/")


def keyless_ev(model):
    return [E(field="deployment.recon", value="keyless", confidence=0.9, source="keyless:recon")]


@pytest.fixture
def lens(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield lens
    lens.close()


def save(lens, location, model):
    lens.store.save(build_profile(Target(kind="endpoint", location=location, model_hint=model, api_style="openai"),
                                  keyless_ev(model)))


def test_owner_kilo_rows_give_one_keyless_line(lens):
    save(lens, KILO[0], "kilo-auto/efficient")
    save(lens, KILO[1], None)
    save(lens, KILO[2], None)
    save(lens, KILO[3], "liquid/lfm-3-1.7b:free")
    save(lens, KILO[0], "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free")
    doc = probeall.build(lens, keyed=False, key="")
    lines = [ln for p in doc["parts"] for ln in p["lines"]]
    ids = [service.target_identity(*(ln.split(" ", 1) + [None])[:2], "openai") for ln in lines]
    assert len(ids) == len(set(ids)) == 4
    assert doc["skipped"]["duplicate"] == 1


@pytest.mark.parametrize("a,b", [(KILO[1], KILO[2]), (KILO[0], KILO[3]), (KILO[1], KILO[0])])
def test_target_identity_matches_the_cli_rule(a, b):
    assert service.target_identity(a, None, "openai") == service.target_identity(b, None, "openai")
    assert service.target_identity(a, "m", "openai") != service.target_identity(b, None, "openai")
