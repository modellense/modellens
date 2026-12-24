# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.23.1: a full keyed probe keeps the earlier `keyless:*` evidence its own keyless stage did not re-measure
.

Every sequence names the model (a keyless look and a keyed probe share a profile only with the same model).
Bodies of keyless replies are the owner's recordings of 2026-11-20 (tests/fixtures/fld/records/keyless-models-2026-11-20/)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from modellens.detectors import endpoint as ep
from modellens.refine import add_user_corrections, rebuild
from modellens.schemas import Evidence
from modellens.service import ModelLens, _plugin_source
from modellens.testing import FakeAPI
from root_paths_off import _pre_0560_root_paths  # noqa: F401,E402  (recorded exception v0.56.0)

ROOT = Path(__file__).resolve().parents[1]
REC = ROOT / "tests/fixtures/fld/records/keyless-models-2026-11-20"
KEY = "sk-test-0123456789abcdefghij"
ANTH_URL = "http://127.0.0.1:1"                      # Anthropic style (api_style given)
OAI_URL = "http://127.0.0.1:1/v1"
ANTH_MODEL, OAI_MODEL = "claude-x-1", "gpt-4o-2024-08-06"
ANTH_LISTING = {"data": [{"type": "model", "id": ANTH_MODEL, "display_name": "Claude X", "created_at": "2026-01-01"}],
                "has_more": False, "first_id": ANTH_MODEL, "last_id": ANTH_MODEL}
ANTH_401 = json.loads((REC / "m_anthropic.txt").read_text())
MOONSHOT_401 = json.loads((REC / "m_moonshot.txt").read_text())
NOT_FOUND = (404, {}, {"_text": "404 page not found"})


def _keyed(headers) -> bool:
    return any(k.lower() in ("authorization", "x-api-key") for k in (headers or {}))


class API:
    """A keyed listing, a keyless reply (a tuple, or an exception to raise) and FakeAPI chats."""

    def __init__(self, served, listing, nokey=None):
        self.listing, self.nokey, self.inner = listing, nokey, FakeAPI(served=served)
        self.log: list[tuple[str, str, bool]] = []

    def __call__(self, method, url, headers, body):
        self.log.append((method, url, _keyed(headers)))
        if method == "GET" and "/models" in url and "/models/" not in url:
            if not _keyed(headers) and self.nokey is not None:
                if isinstance(self.nokey, Exception):
                    raise self.nokey
                return self.nokey
            return self.listing
        if method == "GET":
            return NOT_FOUND
        return self.inner(method, url, headers, body)


def anth_api(nokey=(401, {}, ANTH_401), listing=(200, {}, ANTH_LISTING)):
    return API(ANTH_MODEL, listing, nokey)


def oai_api(nokey=(401, {}, MOONSHOT_401), listing=None):
    return API(OAI_MODEL, listing or (200, {}, {"data": [{"id": OAI_MODEL}]}), nokey)


class Lens0230(ModelLens):
    """The 0.23.0 store path of `probe`: earlier evidence is kept only for KEEP_ON_RESCAN sources and
    plugin evidence the run did not replace; every `keyless:*` entry is erased. Work review F5: it receives evidence
    after `_keyless_kept`, so it mirrors 0.23.0 only where that filter drops nothing (intensity 0, a new target, no
    keyless evidence), which is where these tests use it."""

    def _upsert(self, target, evidence, keep=None, scope=None, before_save=None):
        replaced = {e.source for e in evidence}     # 0.55.0: the exposure hook passes through (it reads, never keeps)
        return ModelLens._upsert(self, target, evidence, lambda e: _plugin_source(e.source) and e.source not in replaced,
                                 before_save=before_save)


def lens(tmp_path, cls=ModelLens, name="db.sqlite"):
    return cls(tmp_path / name, tmp_path / "out")


def keyless_probe(lz, url=ANTH_URL, model=ANTH_MODEL, style="anthropic", api=None):
    p, _ = lz.probe(url, model, style, transport=api or anth_api(), no_key=True)
    return p


def keyed_probe(lz, url=ANTH_URL, model=ANTH_MODEL, style="anthropic", api=None, intensity=0):
    return lz.probe(url, model, style, transport=api or anth_api(), api_key=KEY, guardrails=False,
                    intensity=intensity)


def kl(p, *, recon=True):
    """The profile's keyless entries as comparable tuples."""
    return [(e.field, e.value, e.confidence, e.source) for e in p.evidence
            if e.source.startswith("keyless:") and (recon or e.source != "keyless:recon")]


def field(p, name):
    r = p.fields.get(name)
    return None if r is None else (r.value, r.confidence)


def comparable(p):
    def value(e):    # v0.29.0: an indicator's date is its run's save time (like updated_at), not a result
        if e.source == "derived:indicators" and isinstance(e.value, list):
            return [{**x, "date": "<save time>"} for x in e.value]
        if e.source == "measure:timing" and isinstance(e.value, dict):     # v0.32.0: its run's time, not a result
            return {**e.value, "measured_at": "<run time>"}
        if e.field == "deployment.listing_read":                           # v0.70.0: its run's time, not a result
            return "<run time>"
        return e.value
    return [(e.field, json.dumps(value(e), sort_keys=True, default=str), e.confidence, e.source, e.note)
            for e in p.evidence]


# ================================================================ test 1 (+ M1 exact values, m2 comparison with 0.23.0)

def test_1_keyless_then_keyed_at_intensity_0_keeps_keyless_findings(tmp_path):
    lz = lens(tmp_path)
    p0 = keyless_probe(lz)
    assert p0.get("deployment.recon") == "keyless"
    before = kl(p0, recon=False)
    assert ("deployment.auth", "required (x-api-key)", 0.8, "keyless:auth") in before
    assert {s for *_, s in before} == {"keyless:auth", "keyless:nokey-anthropic"}
    p1, d = keyed_probe(lz)
    assert p1.id == p0.id and "keyless" not in d                   # intensity 0: no keyless request was sent
    assert kl(p1) == before                                        # values and confidences equal; recon gone (n2)
    assert "deployment.recon" not in p1.fields
    srcs = {e.source for e in p1.evidence}
    assert {"endpoint:GET /models", "endpoint:response.model", "sigprobe:anthropic-models-listing"} <= srcs
    # the exact field values (auth restored; vendor noisy-OR). v0.44.3 (H7): the kept keyless match
    # outranks the keyed softmatch (it was "Anthropic-style API", 0.3 before)
    assert field(p1, "deployment.auth") == ("required (x-api-key)", 0.8)
    assert field(p1, "deployment.service") == ("Anthropic API", 0.9)
    assert field(p1, "identity.vendor") == ("Anthropic", 0.9)
    lz.close()


def test_1_control_0230_store_path_loses_them(tmp_path):
    """The same sequence through 0.23.0's store path: what the patch changes, field by field."""
    old = lens(tmp_path, Lens0230)
    keyless_probe(old)
    q1, _ = keyed_probe(old)
    assert kl(q1) == []
    assert field(q1, "deployment.auth") is None
    assert field(q1, "deployment.service") == ("Anthropic-style API", 0.3)
    assert field(q1, "identity.vendor") == ("Anthropic", 0.85)
    old.close()
    new = lens(tmp_path, name="new.sqlite")
    keyless_probe(new)
    p1, _ = keyed_probe(new)
    keyed_only = [t for t in comparable(p1) if not t[3].startswith("keyless:")]
    assert keyed_only == comparable(q1)            # beyond the kept keyless entries, the stored evidence is 0.23.0's
    new.close()


# ================================================================ test 2 (+ M2: a stage with a reply replaces)

def test_2_keyed_at_intensity_1_with_another_rule_replaces_keyless_entries(tmp_path):
    lz = lens(tmp_path)
    keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(401, {}, ANTH_401)))
    p1, d = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(401, {}, MOONSHOT_401)), intensity=1)
    assert d["keyless"]["status"] == 401
    srcs = {s for *_, s in kl(p1)}
    assert "keyless:nokey-moonshot" in srcs and "keyless:nokey-anthropic" not in srcs
    assert [e.value for e in p1.evidence if e.field == "deployment.auth"] == ["required (unknown scheme)"]
    lz.close()


def test_m2_404_keyless_reply_replaces_with_this_runs_unknown(tmp_path):
    lz = lens(tmp_path)
    keyless_probe(lz)
    p1, d = keyed_probe(lz, api=anth_api(nokey=NOT_FOUND), intensity=1)
    assert d["keyless"]["status"] == 404
    assert "keyless:nokey-anthropic" not in {s for *_, s in kl(p1)}
    assert [(e.value, e.confidence) for e in p1.evidence if e.field == "deployment.auth"] == [("unknown", 0.5)]
    assert field(p1, "deployment.auth") == ("unknown", 0.5)
    lz.close()


@pytest.mark.parametrize("nokey", [ConnectionError("connection reset"), (302, {"location": "http://elsewhere/"}, {}),
                                   (429, {}, {"error": {"type": "rate_limit_error", "message": "slow down"}}),
                                   (503, {}, {"error": {"type": "overloaded_error", "message": "overloaded"}})],
                         ids=["transport-error", "unfollowed-redirect", "429-F1", "503-F1"])
def test_m2_keyless_stage_without_a_reply_keeps_earlier_entries(tmp_path, nokey):
    lz = lens(tmp_path)
    before = kl(keyless_probe(lz), recon=False)
    p1, d = keyed_probe(lz, api=anth_api(nokey=nokey), intensity=1)
    assert d["keyless"]["sent"] + d["keyless"]["errors"] >= 1          # the stage ran (a request was attempted)
    assert kl(p1) == before                                            # a failed stage keeps its evidence
    assert field(p1, "deployment.auth") == ("required (x-api-key)", 0.8)
    assert sum(1 for e in p1.evidence if e.field == "deployment.auth") == 1
    assert "deployment.recon" not in p1.fields
    lz.close()


def test_m2_keyless_stage_without_a_reply_on_a_new_target_stores_as_0230(tmp_path):
    p, _ = keyed_probe(lens(tmp_path), api=anth_api(nokey=ConnectionError("reset")), intensity=1)
    q, _ = keyed_probe(lens(tmp_path, Lens0230, "old.sqlite"), api=anth_api(nokey=ConnectionError("reset")), intensity=1)
    assert comparable(p) == comparable(q)
    assert field(p, "deployment.auth") is None           # v0.44.3 (H8): no answer stores no auth (was "unknown", 0.5)


# ================================================================ test 3

def test_3_keyed_keyless_keyed_keeps_auth_and_drops_recon(tmp_path):
    lz = lens(tmp_path)
    p0, _ = keyed_probe(lz)
    assert "deployment.auth" not in p0.fields
    p1 = keyless_probe(lz)
    assert p1.id == p0.id and field(p1, "deployment.auth") == ("required (x-api-key)", 0.8)
    p2, _ = keyed_probe(lz)
    assert field(p2, "deployment.auth") == ("required (x-api-key)", 0.8)
    assert "deployment.recon" not in p2.fields
    assert not any(e.source == "keyless:recon" for e in p2.evidence)
    lz.close()


# ================================================================ test 4 (+ m2: compared with 0.23.0's store path)

def _with_user_and_plugin(lz, pid):
    p = add_user_corrections(lz.get(pid), {"identity.family": "my-family"})
    p.evidence.append(Evidence(field="toypack.tokenizer.verdict", value="asked 4", confidence=0.6,
                               source="toypack:toy:tokenizer"))
    return lz.store.save(rebuild(p))


def test_4_without_keyless_evidence_stores_what_0230_stores(tmp_path):
    out = []
    for cls, name in ((ModelLens, "new.sqlite"), (Lens0230, "old.sqlite")):
        lz = lens(tmp_path, cls, name)
        p0, _ = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api())
        _with_user_and_plugin(lz, p0.id)
        p1, _ = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api())
        assert not kl(p1)
        out.append(p1)
        lz.close()
    new, old = out
    assert comparable(new) == comparable(old)
    untimed = lambda p: {f: field(p, f) for f in p.fields
                         if f not in ("deployment.timing", "deployment.listing_read")}   # noqa: E731 (run time)
    assert untimed(new) == untimed(old)
    assert field(new, "identity.family") == ("my-family", 1.0)
    assert field(new, "toypack.tokenizer.verdict") == ("asked 4", 0.6)


def test_4_user_corrections_and_plugin_evidence_kept_next_to_keyless(tmp_path):
    lz = lens(tmp_path)
    p0 = keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api())
    p0 = _with_user_and_plugin(lz, p0.id)
    user = [e for e in p0.evidence if e.source == "user"]
    plugin = [e for e in p0.evidence if e.source.startswith("toypack:")]
    p1, _ = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api())
    assert [e for e in p1.evidence if e.source == "user"] == user
    assert [e for e in p1.evidence if e.source.startswith("toypack:")] == plugin
    assert field(p1, "deployment.auth") == ("required (unknown scheme)", 0.8)
    lz.close()


# ================================================================ B1: the listing belongs to the listing stage

OPEN_LISTING = {"object": "list", "data": [{"id": OAI_MODEL}, {"id": "m-2"}, {"id": "m-3"}]}


def test_b1_differing_listings_keyed_listing_wins_as_in_0230(tmp_path):
    out = []
    for cls, name in ((ModelLens, "new.sqlite"), (Lens0230, "old.sqlite")):
        lz = lens(tmp_path, cls, name)
        p0 = keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING)))
        assert field(p0, "deployment.available_models") == ([OAI_MODEL, "m-2", "m-3"], 0.9)
        assert field(p0, "deployment.auth") == ("public listing", 0.9)
        p1, _ = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING)))
        assert not any(e.source == "keyless:GET /models" for e in p1.evidence)
        out.append(p1)
        lz.close()
    new, old = out
    assert field(new, "deployment.available_models") == field(old, "deployment.available_models") == ([OAI_MODEL], 0.9)
    assert field(new, "deployment.auth") == ("public listing", 0.9)            # the keyless stage itself is kept


def test_b1_keyless_listing_kept_when_the_keyed_run_read_no_listing(tmp_path):
    lz = lens(tmp_path)
    keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING)))
    p1, _ = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING), listing=NOT_FOUND))
    srcs = {e.source for e in p1.evidence}
    assert "endpoint:GET /models" not in srcs and not any(s.startswith("listing:") for s in srcs)
    assert "keyless:GET /models" in srcs
    assert field(p1, "deployment.available_models") == ([OAI_MODEL, "m-2", "m-3"], 0.9)
    lz.close()


@pytest.mark.parametrize("listing", [NOT_FOUND, (200, {}, {"data": []})], ids=["404", "empty"])
def test_f2_fresh_auth_answer_drops_an_earlier_public_listing(tmp_path, listing):
    """Work review F2: the keyless stage answered with an auth other than "public listing", so the list an earlier
    unauthenticated request read is gone, even though the keyed run read no listing ids (as `_store_partial`)."""
    lz = lens(tmp_path)
    keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING)))
    p1, d = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(401, {}, MOONSHOT_401), listing=listing),
                        intensity=1)
    assert d["keyless"]["auth"] == "required (unknown scheme)"
    assert not any(e.source == "keyless:GET /models" for e in p1.evidence)
    assert "deployment.available_models" not in p1.fields
    assert field(p1, "deployment.auth") == ("required (unknown scheme)", 0.8)
    lz.close()


def test_f2_public_listing_answer_keeps_the_keyless_list_when_no_listing_was_read(tmp_path):
    lz = lens(tmp_path)
    keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING)))
    p1, d = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api(nokey=(200, {}, OPEN_LISTING), listing=NOT_FOUND),
                        intensity=1)
    assert d["keyless"]["auth"] == "public listing"
    assert field(p1, "deployment.available_models") == ([OAI_MODEL, "m-2", "m-3"], 0.9)
    lz.close()


# ================================================================ test 5: refine and --pack-only (reviewer n1)

def test_5_refine_keeps_keyless_entries(tmp_path):
    lz = lens(tmp_path)
    keyless_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api())
    p1, _ = keyed_probe(lz, OAI_URL, OAI_MODEL, "openai", oai_api())
    before = kl(p1)
    assert before
    p2, _ = lz.correct(p1.id, {"identity.version": "9"})       # 0.40.0: refine only corrects; a save keeps them
    assert kl(p2) == before
    lz.close()


# ================================================================ n1: one fix point for CLI, REST and mll-gui

def test_n1_cli_sequence_keeps_auth(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from modellens import cli
    api = anth_api()
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: False, raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    db = str(tmp_path / "cli.sqlite")
    base = ["--db", db, "probe", ANTH_URL, "--model", ANTH_MODEL, "--style", "anthropic"]
    r = CliRunner().invoke(cli.main, base + ["--no-key"])
    assert r.exit_code == 0, r.output
    r = CliRunner().invoke(cli.main, base + ["--no-guardrails"], env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 0, r.output
    lz = ModelLens(db, tmp_path / "out")
    p = lz.store.find_by_target("endpoint", ANTH_URL, ANTH_MODEL)
    assert field(p, "deployment.auth") == ("required (x-api-key)", 0.8) and "deployment.recon" not in p.fields
    lz.close()
