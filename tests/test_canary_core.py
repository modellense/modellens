# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.28.0 (plan v0.28.0 §2 + revisions M1-M3): the core side of canaries, plugins off.

- `exposure.` is a core namespace: written only through `plugin_api.add_exposure`, merged as a union across sources
  (each campaign's source replaces only its own entries), never hidden by a user correction (A7), and `exposure` is a
  reserved source prefix (M2).
- Registered secrets (M3): plugins give token forms as data and exact literals; the core builds linear patterns, and
  `scrub`, the store (writes and reads) and REST responses mask them (A6, core part)."""
from __future__ import annotations

import json
import re
import time
import types

import pytest

from modellens import cli as _cli  # noqa: F401  (imported here, with plugins off: toy plugins below never reach cli.main)
from modellens import plugin_api, plugins, refine, schemas, secrets
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

ZONE = "cz.example"
TOKEN = "abcdefghijklmnopqrstuvwxyz"            # 26 characters of a-z (a valid form, not a real token)
TOKEN2 = "234567abcdefghijklmnopqrst"
DNS = f"t{TOKEN}.{ZONE}"
HTTP = f"https://hooks.example/c/{TOKEN2}"
IMAGE = f"https://img.example/i/{TOKEN}.png"
SECRET = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
FORMS = [{"name": "dns", "prefix": "t", "alphabet": "a-z2-7", "length": 26, "suffix": "." + ZONE},
         {"name": "http", "prefix": "/c/", "alphabet": "a-z2-7", "length": 26, "suffix": ""},
         {"name": "image", "prefix": "/i/", "alphabet": "a-z2-7", "length": 26, "suffix": ".png"}]


@pytest.fixture
def registered(monkeypatch):
    monkeypatch.setattr(secrets, "_SOURCES", [lambda: (FORMS, [SECRET])])
    return FORMS


def _lens(tmp_path) -> ModelLens:
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


def _endpoint(lz, ev=()):
    return lz.upsert(Target(kind="endpoint", location="http://127.0.0.1:1/v1", model_hint="m", api_style="openai"),
                     [Evidence(field="identity.name", value="m", confidence=0.6, source="endpoint:response.model"),
                      *ev])


class _Toy:
    name, version, api, source_prefixes = "toycanary", "0.0.1", 2, frozenset({"toyc"})


@pytest.fixture
def toy(monkeypatch):
    mod = types.ModuleType("mll_toy_canary")
    mod.plugin = _Toy()
    monkeypatch.setitem(__import__("sys").modules, "mll_toy_canary", mod)
    monkeypatch.setenv("MODELLENS_PLUGINS", "mll_toy_canary")
    plugins._STATE["key"] = None
    plugins.discover(use_entry_points=False)
    return mod.plugin


# ---------------------------------------------------------------- exposure (M1, M2, A7)
def test_exposure_is_a_core_field_and_reserved_prefix():
    assert "exposure.findings" in schemas.PROFILE_FIELDS
    assert "exposure" in refine.CORE_SOURCE_PREFIXES
    assert "exposure." in refine.NO_USER_OVERRIDE
    assert not any(str(x).startswith("exposure") for x in refine.LATEST_WINS)          # M1: a union, not latest


def test_m2_a_plugin_cannot_declare_the_exposure_prefix(monkeypatch):
    mod = types.ModuleType("mll_toy_exposure")
    mod.plugin = type("P", (), {"name": "toyexp", "version": "1", "api": 2, "source_prefixes": {"exposure"}})()
    monkeypatch.setitem(__import__("sys").modules, "mll_toy_exposure", mod)
    monkeypatch.setenv("MODELLENS_PLUGINS", "mll_toy_exposure")
    plugins._STATE["key"] = None
    assert plugins.discover(use_entry_points=False) == []
    info = plugins.info_for("toyexp")
    assert info.status == "refused" and "used by the core" in info.reason


def test_m2_add_evidence_never_writes_exposure(tmp_path, toy):
    lz = _lens(tmp_path)
    p = _endpoint(lz)
    for e in (Evidence(field="exposure.findings", value=["x"], confidence=0.9, source="toyc:L:claim"),
              Evidence(field="exposure.findings", value=["x"], confidence=0.9, source="exposure:L:claim")):
        with pytest.raises(ValueError):
            lz.add_evidence(p.id, [e], plugin="toycanary")
    assert "exposure.findings" not in lz.get(p.id).fields


def test_add_exposure_validates_and_replaces_only_its_own_source(tmp_path, toy):
    lz = _lens(tmp_path)
    p = _endpoint(lz)
    for bad in ({"findings": "x", "campaign": "c1"}, {"findings": [1], "campaign": "c1"},
                {"findings": ["x"], "campaign": "C 1"}, {"findings": ["x"] * 201, "campaign": "c1"}):
        with pytest.raises(ValueError):
            plugin_api.add_exposure(lz, p.id, bad["findings"], plugin="toycanary", campaign=bad["campaign"])
    with pytest.raises(ValueError):
        plugin_api.add_exposure(lz, p.id, ["x"], plugin="nosuch", campaign="c1")
    plugin_api.add_exposure(lz, p.id, ["canary: token A seen", "canary: token B seen"], plugin="toycanary",
                            campaign="c1")
    plugin_api.add_exposure(lz, p.id, ["canary: token C seen\x1b[2J"], plugin="toycanary", campaign="c2")
    q = lz.get(p.id)
    f = q.fields["exposure.findings"]
    assert f.value == ["canary: token A seen", "canary: token B seen", "canary: token C seen\\x1b[2J"]
    assert f.confidence == 0.9 and f.sources == ["toyc:exposure:c1", "toyc:exposure:c2"]
    # M1: a later report for c1 replaces only c1's entries; c2's finding stays
    plugin_api.add_exposure(lz, p.id, ["canary: token A seen again"], plugin="toycanary", campaign="c1")
    assert lz.get(p.id).fields["exposure.findings"].value == ["canary: token A seen again",
                                                               "canary: token C seen\\x1b[2J"]
    # an empty list removes that campaign's entries only (no hit is not a result to store)
    plugin_api.add_exposure(lz, p.id, [], plugin="toycanary", campaign="c1")
    assert lz.get(p.id).fields["exposure.findings"].value == ["canary: token C seen\\x1b[2J"]


def test_a7_a_user_correction_never_hides_exposure_and_a_probe_keeps_it(tmp_path, toy):
    lz = _lens(tmp_path)
    p = _endpoint(lz)
    plugin_api.add_exposure(lz, p.id, ["canary: token A seen"], plugin="toycanary", campaign="c1")
    for value in ([], ["nothing to see"]):            # what `mll refine MODEL_ID --set exposure.findings=…` stores
        lz.store.save(refine.add_user_corrections(lz.get(p.id), {"exposure.findings": value}))
    assert lz.get(p.id).fields["exposure.findings"].value == ["canary: token A seen"]
    q = _endpoint(lz)                                    # an upsert of the same target (as a new probe does)
    assert q.id == p.id and lz.get(p.id).fields["exposure.findings"].value == ["canary: token A seen"]


def test_exposure_merge_is_a_union_with_fixed_confidence():
    ev = [Evidence(field="exposure.findings", value=["b", "a"], confidence=0.2, source="x:exposure:c1"),
          Evidence(field="exposure.findings", value=["c"], confidence=0.99, source="x:exposure:c2"),
          Evidence(field="exposure.findings", value=["hide"], confidence=1.0, source="user")]
    r = refine.merge(ev)["exposure.findings"]
    assert r.value == ["a", "b", "c"] and r.confidence == 0.9 and r.sources == ["x:exposure:c1", "x:exposure:c2"]


def test_show_prints_exposure_after_security(tmp_path, toy):
    from click.testing import CliRunner

    from modellens import cli
    lz = _lens(tmp_path)
    p = _endpoint(lz, [Evidence(field="security.findings", value=["s1"], confidence=1.0, source="file:x")])
    plugin_api.add_exposure(lz, p.id, ["canary: token A seen"], plugin="toycanary", campaign="c1")
    lz.close()
    out = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "show", p.id]).output
    assert out.index("  security") < out.index("  exposure") and "canary: token A seen" in out


# ---------------------------------------------------------------- registered secrets (M3)
def test_forms_are_data_and_validated():
    ok = FORMS[0]
    assert secrets.form_problem(ok) is None and secrets.form_pattern(ok) is not None
    for bad in ({**ok, "alphabet": ".*"}, {**ok, "length": 5}, {**ok, "length": True}, {**ok, "prefix": "a b"},
                {**ok, "prefix": "", "suffix": ""}, {**ok, "extra": 1}, {**ok, "suffix": "x" * 300}, "t[a-z]{26}"):
        assert secrets.form_problem(bad) is not None and secrets.form_pattern(bad) is None
    rx = secrets.form_pattern({**ok, "suffix": ".a+b(c)"})
    assert rx.search("tABCDEFGHIJKLMNOPQRSTUVWXYZ.a+b(c)") and not rx.search(f"t{TOKEN}.aab(c)")


def test_scrub_masks_registered_forms_and_literals(registered):
    text = f"x {DNS} y {HTTP} z {IMAGE} key {SECRET} upper T{TOKEN.upper()}.CZ.EXAMPLE"
    out = secrets.scrub(text)
    assert TOKEN not in out.lower() and TOKEN2 not in out and SECRET not in out
    assert out.count("<canary>") == 4 and "***" in out
    assert plugin_api.scrub(text) == out
    assert secrets.scrub(f"t{TOKEN}.other.example") == f"t{TOKEN}.other.example"      # another zone: not ours


def test_without_sources_scrub_is_unchanged(monkeypatch):
    monkeypatch.setattr(secrets, "_SOURCES", [])
    assert secrets.scrub(DNS) == DNS and secrets.scrub_tree({"a": [DNS]}) == {"a": [DNS]}


def test_a_failing_source_never_breaks_scrub(monkeypatch):
    def boom():
        raise RuntimeError("x")
    monkeypatch.setattr(secrets, "_SOURCES", [boom, lambda: ([{"bad": 1}], [None, "short", 5])])
    assert secrets.scrub(DNS) == DNS


@pytest.mark.quiet
def test_built_patterns_are_linear_on_8_mib():
    for form in secrets.SAMPLE_FORMS:
        rx = secrets.form_pattern(form)
        worst = ("t" + "a" * 25) * (8 * 1024 * 1024 // 26)                # a near-match at every position
        t0 = time.perf_counter()
        rx.sub("<canary>", worst)
        assert time.perf_counter() - t0 < 2.0, form


def test_store_scrubs_every_string_it_writes(tmp_path, registered):
    lz = _lens(tmp_path)
    p = _endpoint(lz, [
        Evidence(field="identity.name", value=f"model {DNS}", confidence=0.3, source="probe:self_id", note=HTTP),
        Evidence(field="deployment.listing_findings", value=[f"desc {IMAGE}", {"k": SECRET}], confidence=0.5,
                 source="listing:openrouter"),
        Evidence(field="guardrails.system_prompt", value=f"you are {DNS}", confidence=0.4, source="probe:system")])
    raw = (tmp_path / "db.sqlite").read_bytes()
    for s in (TOKEN, TOKEN2, SECRET):
        assert s.encode() not in raw
    assert b"<canary>" in raw
    assert TOKEN not in json.dumps(p.model_dump())                     # the returned profile too


def test_store_reads_scrub_data_written_before(tmp_path, monkeypatch):
    lz = _lens(tmp_path)
    monkeypatch.setattr(secrets, "_SOURCES", [])
    p = _endpoint(lz, [Evidence(field="guardrails.system_prompt", value=f"you are {DNS}", confidence=0.4,
                                source="probe:system")])
    assert TOKEN.encode() in (tmp_path / "db.sqlite").read_bytes()      # written before any source was registered
    monkeypatch.setattr(secrets, "_SOURCES", [lambda: (FORMS, [SECRET])])
    for q in (lz.get(p.id), lz.store.find_by_target("endpoint", p.target.location, "m"),
              lz.store.history_profiles(p.id)[0][1]):
        assert TOKEN not in json.dumps(q.model_dump())
    assert TOKEN not in json.dumps(lz.store.history(p.id))
    from starlette.testclient import TestClient

    from modellens.api import create_app
    c = TestClient(create_app(lz))
    for path in (f"/models/{p.id}", f"/models/{p.id}?full=1", "/models", f"/models/{p.id}/history"):
        r = c.get(path)
        assert r.status_code == 200 and TOKEN not in r.text, path


def test_bundle_masks_a_canary_and_is_not_refused(registered):
    from modellens import service_probes as sp
    doc = sp.bundle({"models_list": [{"method": "GET", "status": 200, "headers": {"server": "x"},
                                      "text": f"{{\"note\": \"see {HTTP} and {DNS}\"}}"}]},
                    base_url="http://127.0.0.1:1/v1", api_style="openai", model="m", key=None, matched=[],
                    softmatched=[], contributor=None, mll_version="0")
    text = json.dumps(doc)
    assert TOKEN not in text and TOKEN2 not in text and "<canary>" in text


# ---------------------------------------------------------------- plugin groups with request subcommands
def test_marked_subcommands_of_a_plugin_group_get_plan_only(monkeypatch):
    import click

    from modellens import cli

    @click.group("toygrp")
    def grp():
        """toy"""

    @grp.command("send")
    def send():
        """toy send"""
        with plugin_api.request_scope("toygrp send", "http://127.0.0.1:1/v1", "openai", "m", None,
                                      [plugin_api.PlannedStage("x", 1, 1, ("hi",), 1)]):
            raise AssertionError("never reached in plan-only")

    send.mll_sends_requests = True
    mod = types.ModuleType("mll_toy_grp")
    mod.plugin = type("P", (), {"name": "toygrp", "version": "1", "api": 2, "commands": lambda self: [grp]})()
    monkeypatch.setitem(__import__("sys").modules, "mll_toy_grp", mod)
    monkeypatch.setenv("MODELLENS_PLUGINS", "mll_toy_grp")
    plugins._STATE["key"] = None
    g = cli.build_group(plugins.discover(use_entry_points=False))
    sub = g.commands["toygrp"].commands["send"]
    assert sub is not send and any(q.name == "plan_only" for q in sub.params)
    assert not any(q.name == "plan_only" for q in send.params)             # the plugin's own object is untouched
    assert getattr(sub, "mll_label", None) == "toygrp send"
    from click.testing import CliRunner
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        r = CliRunner().invoke(g, ["--db", f"{d}/db.sqlite", "toygrp", "send", "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    doc = json.loads(r.output)
    assert doc["command"] == "toygrp send" and doc["targets"][0]["requests_max"] == 1


def test_cap_request_option_tightens_only():
    from modellens import hooks
    with hooks.cli_scope({"cost": {"max_cost": 0.5}}):
        with plugin_api.cap_request_option("cost", "max_cost", 1.0):
            assert hooks._CLI.get()["options"]["cost"]["max_cost"] == 0.5
        with plugin_api.cap_request_option("cost", "max_cost", 0.1):
            assert hooks._CLI.get()["options"]["cost"]["max_cost"] == 0.1
        assert hooks._CLI.get()["options"]["cost"]["max_cost"] == 0.5
    with plugin_api.cap_request_option("cost", "max_cost", 0.2):
        assert hooks._CLI.get()["options"] == {"cost": {"max_cost": 0.2}}
    assert hooks._CLI.get() is None


def test_regex_free_names_in_plugin_api():
    for n in ("add_exposure", "cap_request_option", "routing"):
        assert n in plugin_api.__all__ and hasattr(plugin_api, n)
    assert re.compile  # noqa: B018 (keeps the import honest)


def test_review_m2_add_exposure_confidence(tmp_path, toy):
    lz = _lens(tmp_path)
    p = _endpoint(lz)
    for bad in (0.95, 0.0, True, "0.6"):
        with pytest.raises(ValueError):
            plugin_api.add_exposure(lz, p.id, ["x"], plugin="toycanary", campaign="c1", confidence=bad)
    plugin_api.add_exposure(lz, p.id, ["ambiguous"], plugin="toycanary", campaign="c1-aws", confidence=0.6)
    assert lz.get(p.id).fields["exposure.findings"].confidence == 0.6
    plugin_api.add_exposure(lz, p.id, ["certain"], plugin="toycanary", campaign="c1")
    assert lz.get(p.id).fields["exposure.findings"].confidence == 0.9


def test_review_m6_corrections_of_protected_fields_are_refused(tmp_path):
    lz = _lens(tmp_path)
    p = lz.upsert(Target(kind="file", location=str(tmp_path / "m")),
                  [Evidence(field="identity.name", value="m", confidence=0.6, source="file:x")])
    for field in ("exposure.findings", "security.findings"):
        with pytest.raises(ValueError, match="no user correction overrides"):
            lz.correct(p.id, {field: []})



# ---------------------------------------------------------------- field trial: a secret known by hash only
AWS_LIKE = "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY/+"          # 40 characters of the base64 alphabet


def test_hashed_literals_mask_exact_runs_without_the_secret(monkeypatch):
    import hashlib
    item = {"name": "aws", "sha256": hashlib.sha256(AWS_LIKE.encode()).hexdigest(), "length": 40,
            "alphabet": "base64"}
    assert secrets.hashed_problem(item) is None
    for bad in ({**item, "sha256": "X" * 64}, {**item, "length": 8}, {**item, "alphabet": "a-z"}, {**item, "x": 1}):
        assert secrets.hashed_problem(bad) is not None
    monkeypatch.setattr(secrets, "_SOURCES", [lambda: ([], [], [item, {"bad": 1}])])
    text = f"AWS_SECRET_ACCESS_KEY={AWS_LIKE}\nother {AWS_LIKE[::-1]} longer {AWS_LIKE}A \"{AWS_LIKE}\""
    out = secrets.scrub(text)
    assert out.count("***") == 2 and AWS_LIKE[::-1] in out and f"{AWS_LIKE}A" in out
    assert secrets.scrub_tree({"k": [AWS_LIKE]}) == {"k": ["***"]}


@pytest.mark.quiet
def test_hashed_pattern_is_linear_on_8_mib_of_its_alphabet():
    rx = secrets.hashed_pattern("base64", 40)
    hs = frozenset({"0" * 64})
    for unit in ("A", "Ab+/0" * 7 + "-", "x" * 40 + " "):         # one long run; many runs of the exact length
        text = (unit * (8 * 1024 * 1024 // len(unit) + 1))[:8 * 1024 * 1024]
        t0 = time.perf_counter()
        rx.sub(lambda m: "***" if m[0] in hs else m[0], text)
        assert time.perf_counter() - t0 < 3.0, unit[:10]
