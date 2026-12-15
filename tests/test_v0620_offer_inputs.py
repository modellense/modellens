# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.62.0 (A, AT1): the input kinds of free offers, from the reference data, and the same lookup for a saved
`:free` model. No network; the shipped snapshot or a made-up view."""
from __future__ import annotations

import json

import pytest
from click.testing import CliRunner

from modellens import cli, inputs, plugin_api
from modellens.free import store as fs
from modellens.free import views as fviews
from modellens.refdata import match
from modellens.refine import build_profile
from modellens.schemas import Evidence, Target

ROUTER = "https://openrouter.ai/api/v1"
KNOWN = "google/gemma-4-31b-it"


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_REFDATA_SNAPSHOT", raising=False)     # the shipped snapshot
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    return tmp_path / "home"


def offer(model, source="openrouter", provider="P", **kw):
    o = {k: None for k in fviews.PUBLIC}
    o.update(source=source, model=model, provider=provider, endpoint=source, basis="free_id", price_in="0", price_out="0",
             status="current", last_checked="2026-12-15T00:00:00+00:00", **kw)
    return o


def kinds(items):
    return [i["kind"] for i in items]


def test_the_free_tag_is_not_part_of_the_name():
    v, idx = inputs.offer_view()
    plain, tagged = inputs.offer_inputs(KNOWN, v, idx), inputs.offer_inputs(KNOWN + ":free", v, idx)
    assert plain and plain == tagged and "image" in kinds(plain)
    assert all(i["state"] == "yes" and i["source"] == "models.dev" for i in plain)
    assert inputs.offer_inputs(KNOWN + ":free", v) == tagged                         # without the shared index


@pytest.mark.parametrize("model", ["all", "openrouter/free", ":free", "", None, 7, "nobody/never-heard-of-it:free",
                                   KNOWN + ":nitro:x"])
def test_unknown_ids_say_nothing(model):
    v, idx = inputs.offer_view()
    assert inputs.offer_inputs(model, v, idx) == []
    assert inputs.offer_inputs(model, None) == []


def test_a_source_that_may_not_be_passed_on_never_shows(monkeypatch):
    v, idx = inputs.offer_view()
    rid = match.lookup(v, KNOWN)[0]
    monkeypatch.setattr(type(v), "redistributable", lambda self, s: False)
    assert inputs.listed(v, rid) == [] and inputs.offer_inputs(KNOWN, v, idx) == []


def rows(monkeypatch, offers):
    srcs = {o["source"]: {"redistributable": 1} for o in offers}
    monkeypatch.setattr(fs, "read", lambda: (srcs, offers, []))


def test_free_list_rows_carry_inputs_and_the_text_does_not_change(monkeypatch, tmp_path):
    anon = offer("all", source="tiers", provider="ovhcloud", facts={"access": "anonymous", "free": False})
    rows(monkeypatch, [offer(KNOWN + ":free"), offer("x/unknown:free"), anon])
    d = fviews.list_doc()
    assert [(o["model"], bool(o["inputs"])) for o in d["offers"]] == [(KNOWN + ":free", True), ("x/unknown:free", False)]
    assert [o["inputs"] for o in d["anonymous"]] == [[]]
    run = lambda *a: CliRunner().invoke(cli.main, ["--db", str(tmp_path / "t.db"), "free", "list", *a])  # noqa: E731
    assert json.loads(run("--json").output)["offers"][0]["inputs"][0] == {"kind": "text", "state": "yes", "source": "models.dev"}
    text = run().output
    assert KNOWN in text and "models.dev" not in text and "inputs" not in text


def test_a_damaged_reference_store_gives_empty_inputs(monkeypatch, home):
    home.mkdir(parents=True)
    (home / "refdata.sqlite").write_bytes(b"not a database, long enough to be read as one" * 40)
    assert inputs.offer_view() == (None, None)
    rows(monkeypatch, [offer(KNOWN + ":free")])
    assert fviews.list_doc()["offers"][0]["inputs"] == []


def prof(hint, ev=()):
    return build_profile(Target(kind="endpoint", location=ROUTER, model_hint=hint, api_style="openai"), list(ev))


def test_a_saved_free_model_uses_the_same_lookup_and_stays_as_it_is():
    p = prof(KNOWN + ":free")
    before = p.model_dump_json()
    got = plugin_api.profile_inputs(p)
    assert "image" in kinds(got) and p.model_dump_json() == before
    assert p.get("deployment.reference_model") is None
    assert plugin_api.profile_inputs(prof(KNOWN)) == []          # only the tag: an unmatched plain id is refdata's business
    no = prof(KNOWN + ":free", [Evidence(field="deployment.media_support", value={"image-in": {"status": "refused"}},
                                         confidence=0.8, source="measure:media")])
    assert {i["kind"]: (i["state"], i["source"]) for i in plugin_api.profile_inputs(no)}["image"] == ("no", "measured")
