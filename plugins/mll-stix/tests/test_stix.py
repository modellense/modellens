# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-stix 0.1.0 (as amended by its "Revisions after review")."""
from __future__ import annotations

import builtins
import hashlib
import importlib.resources
import json
import os
import re
import stat
import subprocess
import sys
import tomllib
import uuid
from pathlib import Path

import pytest
from click.testing import CliRunner

import catalogue as cat
import mll_stix
import schemacheck
from mll_stix import bundle, check, ids, lineage, mapping
from modellens.plugin_api import ModelLens, Target

PLUGIN = Path(mll_stix.__file__).resolve().parent
ROOT = PLUGIN.parent
REPO = ROOT.parent.parent
E = cat.E
SDO_SRO = ("identity", "extension-definition", "infrastructure", "observed-data", "note", "relationship")


@pytest.fixture
def lens(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    cat.build(lz)
    yield lz
    lz.close()


def export(lens, pid, p=None):
    p = p or lens.get(pid)
    return bundle.export(p, cat.context(lens, p), mll_stix.__version__)


def doc_of(lens, pid, p=None) -> dict:
    return json.loads(export(lens, pid, p))


def objs(doc, typ, **match) -> list[dict]:
    return [o for o in doc["objects"] if o["type"] == typ and all(o.get(k) == v for k, v in match.items())]


def by_id(doc) -> dict:
    return {o["id"]: o for o in doc["objects"]}


def ext(obj) -> dict:
    return obj["extensions"][ids.EXTENSION_ID]


def model(doc, pid) -> dict:
    return by_id(doc)[ids.oid("software", f"software|{pid}")]


def snapshot_of(doc) -> dict:
    snaps = [o for o in objs(doc, "observed-data") if "mll_profile" in ext(o)]
    assert len(snaps) == 1
    return snaps[0]


def snap(doc) -> dict:
    return ext(snapshot_of(doc))["mll_profile"]


def digest_of(doc) -> str:
    """Work review R1: first 16 hex of sha256 over the canonical mll_profile payload without its
    producer block (computed here independently of the code)."""
    payload = {k: v for k, v in snap(doc).items() if k != "producer"}
    text = json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def fields(payload) -> dict:
    return {f["field"]: f for f in payload.get("fields", [])}


def save(lens, pid, target, evidence, **kw):
    p = cat.profile(pid, target, evidence, **kw)
    lens.store.save(p)
    return p


def strings(value):
    """Every string in a JSON value (keys too), and the strings inside `*_json` texts."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings(v)
            if isinstance(k, str) and k.endswith("_json") and isinstance(v, str):
                yield from strings(json.loads(v))
    elif isinstance(value, list):
        for v in value:
            yield from strings(v)
    elif isinstance(value, str):
        yield value


def keys(value, out=None) -> set:
    out = set() if out is None else out
    if isinstance(value, dict):
        for k, v in value.items():
            out.add(k)
            keys(v, out)
    elif isinstance(value, list):
        for v in value:
            keys(v, out)
    return out


# ---------------------------------------------------------------- S1: golden, determinism
def test_s1_golden_bytes_and_two_runs_identical(tmp_path):
    golden = json.loads(cat.GOLDEN.read_text())
    assert golden["mapping_version"] == ids.MAPPING_VERSION
    assert golden["versions"] == {"plugin": cat.FIXED_PLUGIN_VERSION, "core": cat.FIXED_CORE_VERSION}
    for text in golden["cases"].values():           # the golden never holds the real versions
        prod = snap(json.loads(text))["producer"]
        assert (prod["plugin_version"], prod["core_version"]) == (cat.FIXED_PLUGIN_VERSION, cat.FIXED_CORE_VERSION)
    first = cat.golden_texts(tmp_path / "a")
    assert {k: cat.normalised(v) for k, v in first.items()} == golden["cases"]
    second = cat.golden_texts(tmp_path / "b")
    assert second == first


def test_s1_golden_covers_the_planned_cases():
    golden = json.loads(cat.GOLDEN.read_text())["cases"]
    assert set(cat.CASES) <= set(golden)
    assert len([c for c in golden if c.startswith("core-")]) == 8


def _identity_run(tmp_path, name, **env):
    e = {k: v for k, v in os.environ.items() if k not in ("MODELLENS_DB", "MODELLENS_API_KEY")}
    e.update(env, MODELLENS_PLUGINS="none")
    out = tmp_path / f"{name}.json"
    r = subprocess.run([sys.executable, str(Path(cat.__file__)), str(tmp_path / f"{name}-golden.json"), str(out)],
                       env=e, capture_output=True, text=True, timeout=300, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    return out.read_text()


def test_s1_hash_seed_locale_and_time_zone_do_not_change_the_bytes(tmp_path):
    base = _identity_run(tmp_path, "base", PYTHONHASHSEED="0", LC_ALL="C", TZ="UTC")
    probe = subprocess.run([sys.executable, "-c", "import locale; locale.setlocale(locale.LC_ALL, 'de_DE.UTF-8')"],
                           capture_output=True, timeout=60)
    de = "de_DE.UTF-8" if probe.returncode == 0 else "C"
    other = _identity_run(tmp_path, "other", PYTHONHASHSEED="1", LC_ALL=de, TZ="Pacific/Chatham")
    assert other == base


# ---------------------------------------------------------------- S2: schema validation
def _bundle_level_expected(doc) -> list[str]:
    """Revision B1: bundle.json rejects note and extension-definition objects (an upstream schema defect); exactly
    those entries, nothing else."""
    return [f"$.objects[{i}]: matches none of anyOf" for i, o in enumerate(doc["objects"])
            if o["type"] in ("note", "extension-definition")]


def _mll_schema():
    path = importlib.resources.files("mll_stix") / "schemas" / ids.SCHEMA_FILE
    return schemacheck.MllSchema(Path(str(path)))


def validate_all(doc) -> None:
    v = schemacheck.Validator()
    assert v.bundle_errors(doc) == _bundle_level_expected(doc)
    for o in doc["objects"]:
        assert v.object_errors(o) == [], o["id"]
    m = _mll_schema()
    for o in doc["objects"]:
        for k, e in (o.get("extensions") or {}).items():
            assert k == ids.EXTENSION_ID
            assert m.errors(e) == [], (o["id"], m.errors(e))
    assert check.structure(doc) == []
    assert v.formats_seen <= set(schemacheck.FORMATS_CHECKED)


def test_s2_every_golden_case_validates(tmp_path):
    texts = cat.golden_texts(tmp_path)
    types = set()
    for case, text in texts.items():
        doc = json.loads(text)
        types |= {o["type"] for o in doc["objects"]}
        validate_all(doc)
    assert types == {"identity", "extension-definition", "software", "url", "infrastructure", "observed-data",
                     "relationship", "note"}


def test_s2_bundle_check_catches_a_software_without_name(lens):
    doc = doc_of(lens, cat.PUBLIC)
    i = next(i for i, o in enumerate(doc["objects"]) if o["type"] == "software")
    del doc["objects"][i]["name"]
    errors = schemacheck.Validator().bundle_errors(doc)
    assert f"$.objects[{i}]: matches none of anyOf" in errors
    assert errors != _bundle_level_expected(json.loads(export(lens, cat.PUBLIC)))
    assert check.structure(doc)


def _break(doc, fn):
    d = json.loads(json.dumps(doc))
    fn(d)
    return d


def _first(d, typ, pred=lambda o: True):
    return next(o for o in d["objects"] if o["type"] == typ and pred(o))


def _snap_obj(d):
    return _first(d, "observed-data", lambda o: "mll_profile" in o["extensions"][ids.EXTENSION_ID])


# (name, breaker, the OASIS schema or mll's extension schema can see it)
BREAKERS = [
    ("missing extension-definition",
     lambda d: d["objects"].remove(_first(d, "extension-definition")), False),
    ("dangling object_refs",
     lambda d: _snap_obj(d)["object_refs"].append("software--00000000-0000-5000-8000-000000000000"), False),
    ("null value", lambda d: _first(d, "infrastructure").update(description=None), True),
    ("empty list", lambda d: _snap_obj(d).update(object_refs=[]), True),
    ("confidence 101", lambda d: _first(d, "infrastructure").update(confidence=101), True),
    ("bad timestamp", lambda d: _first(d, "infrastructure").update(modified="2026-11-20T12:30:00Z"), True),
    ("uppercase extension property name",
     lambda d: _snap_obj(d)["extensions"][ids.EXTENSION_ID]["mll_profile"].update(Profile_ID="x"), True),
    ("derived-from between different types",
     lambda d: _first(d, "relationship", lambda o: o["relationship_type"] == "consists-of").update(
         relationship_type="derived-from"), False),
    ("nested null",
     lambda d: _snap_obj(d)["extensions"][ids.EXTENSION_ID]["mll_profile"]["producer"].update(plugin=None), True),
    ("nested empty dict",
     lambda d: _snap_obj(d)["extensions"][ids.EXTENSION_ID]["mll_profile"].update(guardrails={}), True),
    ("nested dashed key",
     lambda d: _snap_obj(d)["extensions"][ids.EXTENSION_ID]["mll_profile"]["producer"].update(**{"core-x": "y"}),
     True),
]


@pytest.mark.parametrize("name,fn,schema_sees", BREAKERS, ids=[b[0] for b in BREAKERS])
def test_s2_hand_broken_bundles_are_rejected(lens, name, fn, schema_sees):
    doc = doc_of(lens, cat.SUBST)
    assert check.structure(doc) == []
    broken = _break(doc, fn)
    assert check.structure(broken), name
    v, m = schemacheck.Validator(), _mll_schema()
    errs = [e for e in v.bundle_errors(broken) if e not in _bundle_level_expected(broken)]
    for o in broken["objects"]:
        errs += v.object_errors(o)
        for e in (o.get("extensions") or {}).values():
            errs += m.errors(e)
    assert bool(errs) is schema_sees, (name, errs)


def test_s2_mll_payloads_follow_the_stix_name_rules_recursively(tmp_path):
    rx = re.compile(r"^[a-z][a-z0-9_]{2,249}$")
    for text in cat.golden_texts(tmp_path).values():
        doc = json.loads(text)
        for o in doc["objects"]:
            for e in (o.get("extensions") or {}).values():
                for k in keys(e):
                    assert rx.match(k) and not k.endswith(("_hex", "_bin")), k


# ---------------------------------------------------------------- S3: deterministic ids
def test_s3_ids_are_uuid5_of_documented_names(lens):
    from modellens import plugin_api
    assert ids.MLL_STIX_NAMESPACE != ids.STIX_NAMESPACE
    assert ids.STIX_NAMESPACE == uuid.UUID("00abedb4-aa42-466c-9c01-fed23315a9b7")
    mv = ids.MAPPING_VERSION
    doc = doc_of(lens, cat.SUBST)
    p = lens.get(cat.SUBST)
    upd = bundle.stix_ts(p.updated_at)
    created = bundle.stix_ts(p.created_at)
    u5 = lambda t, n: f"{t}--{uuid.uuid5(ids.MLL_STIX_NAMESPACE, n)}"      # noqa: E731
    sw = u5("software", f"software|{cat.SUBST}")
    url = u5("url", "url|https://gateway.example.com/v1")
    infra = u5("infrastructure", f"infrastructure|{mv}|{cat.SUBST}")
    ident = u5("identity", "identity|ModelLens")
    expected = {ident, ids.EXTENSION_ID, sw, url, infra,
                u5("observed-data", f"observed-data|{mv}|snapshot|{cat.SUBST}|{upd}|{mll_stix.__version__}|"
                                    f"{plugin_api.core_version()}|{digest_of(doc)}"),
                u5("relationship", f"relationship|{mv}|consists-of|{infra}|{url}"),
                u5("relationship", f"relationship|{mv}|consists-of|{infra}|{sw}")}
    assert set(by_id(doc)) == expected
    assert doc["id"] == ids.bundle_id(doc["objects"])
    assert ids.EXTENSION_ID == "extension-definition--bcad80af-3951-4466-bfc3-7c5e097763bf"
    assert ids.MLL_STIX_NAMESPACE == uuid.UUID("2c5ffd98-d671-47d4-b8d1-2f34b006e65c")
    assert by_id(doc)[infra]["created"] == created and by_id(doc)[infra]["modified"] == upd
    assert [o["id"] for o in doc["objects"]] == sorted(o["id"] for o in doc["objects"])


def test_s3_updated_at_changes_versioned_objects_and_the_bundle_id_only(lens):
    a = doc_of(lens, cat.SUBST)
    p = lens.get(cat.SUBST)
    p.updated_at = "2026-11-21T00:00:00+00:00"
    lens.store.save(p)
    b = doc_of(lens, cat.SUBST)
    assert a["id"] != b["id"]
    same = {o["id"] for o in a["objects"] if o["type"] in ("identity", "extension-definition", "software", "url",
                                                            "infrastructure", "relationship")}
    assert same <= set(by_id(b))
    assert [by_id(a)[i] for i in sorted(same) if by_id(a)[i]["type"] != "infrastructure"] == \
        [by_id(b)[i] for i in sorted(same) if by_id(b)[i]["type"] != "infrastructure"]
    ia, ib = objs(a, "infrastructure")[0], objs(b, "infrastructure")[0]
    assert ia["id"] == ib["id"] and ib["modified"] == "2026-11-21T00:00:00.000000Z" and ia["modified"] != ib["modified"]
    # M1: two states never share a snapshot id
    assert snapshot_of(a)["id"] != snapshot_of(b)["id"]


def test_s3_a_new_producer_gives_a_new_snapshot_id_only(lens):
    """the snapshot id names the producer (plugin version, core version or "-"), so one stored state
    exported by two producers never gives two contents under one id+modified; every other id stays."""
    docs = {}
    for key, plugin, core in (("a", "1.0.0", "2.0.0"), ("plugin", "1.0.1", "2.0.0"), ("core", "1.0.0", "2.0.1"),
                              ("old-core", "1.0.0", None)):
        with cat.fixed_versions(plugin, core):
            docs[key] = doc_of(lens, cat.SUBST)
    p = lens.get(cat.SUBST)
    upd = bundle.stix_ts(p.updated_at)
    mv = ids.MAPPING_VERSION
    expected = {"a": "1.0.0|2.0.0", "plugin": "1.0.1|2.0.0", "core": "1.0.0|2.0.1", "old-core": "1.0.0|-"}
    for key, doc in docs.items():
        name = f"observed-data|{mv}|snapshot|{cat.SUBST}|{upd}|{expected[key]}|{digest_of(doc)}"
        assert snapshot_of(doc)["id"] == f"observed-data--{uuid.uuid5(ids.MLL_STIX_NAMESPACE, name)}", key
        validate_all(doc)
    snaps = {snapshot_of(d)["id"] for d in docs.values()}
    assert len(snaps) == 4
    others = [{o["id"] for o in d["objects"] if o["id"] != snapshot_of(d)["id"]} for d in docs.values()]
    assert all(o == others[0] for o in others)
    for typ in ("software", "url", "infrastructure"):          # same ids and the same content
        objs_a = objs(docs["a"], typ)
        assert objs_a and all(objs(d, typ) == objs_a for d in docs.values()), typ
    assert ids.snapshot_id("x", upd, "1", None, "d") == ids.snapshot_id("x", upd, "1", "-", "d")


def test_r1_snapshot_id_follows_catalogue_dependent_content(lens):
    """Work review R1: the snapshot's lineage block depends on other profiles. Through real Store.save/delete: a child
    added or the parent removed gives a new snapshot id (modified stays updated_at); an unchanged catalogue keeps it."""
    a = doc_of(lens, cat.PARENT)
    assert snapshot_of(doc_of(lens, cat.PARENT))["id"] == snapshot_of(a)["id"]          # unchanged catalogue
    lens.store.save(cat.profile("571500002001", cat.file_target("/m/new-child.safetensors"), [
        E("lineage.parent", cat.PARENT, 1.0, "lineage:modify")]))
    b = doc_of(lens, cat.PARENT)
    assert snap(b)["lineage"]["children"] == sorted([cat.CHILD, "571500002001"])
    assert snapshot_of(b)["id"] != snapshot_of(a)["id"]
    assert snapshot_of(b)["modified"] == snapshot_of(a)["modified"] == bundle.stix_ts(lens.get(cat.PARENT).updated_at)
    c1 = doc_of(lens, cat.CHILD)
    assert snap(c1)["lineage"]["parent_status"] == "in the catalogue"
    assert lens.store.delete(cat.PARENT)
    c2 = doc_of(lens, cat.CHILD)
    assert snap(c2)["lineage"]["parent_status"] == "removed"
    assert snapshot_of(c2)["id"] != snapshot_of(c1)["id"]
    assert snapshot_of(c2)["modified"] == snapshot_of(c1)["modified"]
    assert snapshot_of(doc_of(lens, cat.CHILD))["id"] == snapshot_of(c2)["id"]
    for d in (a, b, c1, c2):
        validate_all(d)


def test_s3_mapping_version_changes_sdo_and_sro_ids_only(lens, monkeypatch):
    a = doc_of(lens, cat.ENDPOINT)
    monkeypatch.setattr(ids, "MAPPING_VERSION", ids.MAPPING_VERSION + 1)
    b = doc_of(lens, cat.ENDPOINT)
    for typ in ("identity", "extension-definition", "software"):
        assert {o["id"] for o in objs(a, typ)} == {o["id"] for o in objs(b, typ)}, typ
    for typ in ("infrastructure", "relationship", "observed-data"):
        assert {o["id"] for o in objs(a, typ)}.isdisjoint({o["id"] for o in objs(b, typ)}), typ


def test_s3_a_neighbour_object_equals_the_sco_of_its_own_export(lens):
    child = doc_of(lens, cat.CHILD)
    parent = doc_of(lens, cat.PARENT)
    assert model(child, cat.PARENT) == model(parent, cat.PARENT)
    assert model(parent, cat.CHILD) == model(child, cat.CHILD)
    assert ext(model(child, cat.PARENT))["mll_model"]["profile_id"] == cat.PARENT


# ---------------------------------------------------------------- S4: confidence
@pytest.mark.parametrize("c,expected,text", [
    (0, 0, "0"), (1, 100, "1"), (0.5, 50, "0.5"), (0.125, 13, "0.125"), (0.005, 1, "0.005"), (0.015, 2, "0.015"),
    (0.994999, 99, "0.994999"), (0.995, 100, "0.995"), (-0.0, 0, "-0.0"), (1e-7, 0, "1e-07"), (1.0, 100, "1.0"),
    (float("nan"), None, "nan"), (float("inf"), None, "inf"), (float("-inf"), None, "-inf"), (-0.1, None, "-0.1"),
    (1.2, None, "1.2"), (2, None, "2"), (True, None, "True"), ("0.5", None, "0.5"), (None, None, "None")])
def test_s4_confidence_mapping(c, expected, text):
    got, shown = mapping.confidence(c)
    assert got == expected and shown == text
    if got is not None:
        assert type(got) is int and 0 <= got <= 100 and str(got) != "-0"


def test_s4_field_entries_carry_stix_confidence_or_invalid(lens):
    p = save(lens, "571500000a01", cat.file_target("/m/x.safetensors"), [
        E("architecture.type", "LlamaForCausalLM", 0.6, "config.json:architectures")])
    p.fields["architecture.type"].confidence = float("nan")
    p.fields["architecture.format"] = p.fields["architecture.type"].model_copy(update={"confidence": 0.125,
                                                                                          "value": "safetensors"})
    f = fields(snap(doc_of(lens, p.id, p)))
    assert "stix_confidence" not in f["architecture.type"]
    assert f["architecture.type"]["confidence_status"] == "invalid"
    assert f["architecture.type"]["mll_confidence"] == "nan"
    assert f["architecture.format"]["stix_confidence"] == 13 and f["architecture.format"]["mll_confidence"] == "0.125"
    assert "confidence" not in f["architecture.format"]          # n2: never the STIX common property name


# ---------------------------------------------------------------- S5: secrets and the location
SHAPE_SAMPLES = ["sk-live0123456789abcdefXYZ", "hf_0123456789abcdefABCDEF", "ghp_0123456789abcdefghijABCD",
                 "github_pat_0123456789abcdefghij_XYZ", "Bearer abcdefgh123456789"]
STUB_KEY = "stubkey.zz9.plural.z.alpha"        # not a SHAPES shape: only the environment can scrub it
LEAKY_URL = "https://u:p@h.example:8443/v1?api-key=x#f"


def leaky(lens, pid="571500000b01"):
    p = save(lens, pid, Target(kind="endpoint", location=LEAKY_URL, model_hint=f"m-{STUB_KEY}", api_style="openai"), [
        E("identity.name", f"name {SHAPE_SAMPLES[0]}", 0.9, "endpoint:response.model"),
        E("training.license", f"key {SHAPE_SAMPLES[1]} and {STUB_KEY}", 0.6, f"src {SHAPE_SAMPLES[2]}"),
        E("training.license", f"alt {SHAPE_SAMPLES[3]}", 0.4, "config.json:license"),
        E("deployment.capabilities", [*SHAPE_SAMPLES, STUB_KEY, {SHAPE_SAMPLES[4]: STUB_KEY}], 0.9,
          "listing:openrouter"),
        E("deployment.server", "x-api-key" + f": {STUB_KEY}", 0.5, "endpoint:headers"),
        E("deployment.drift", [{"signal": "host", "from": SHAPE_SAMPLES[0], "to": STUB_KEY}], 0.9, "drift:compare"),
        E("deployment.drift_checked_at", "2026-11-20T12:30:00+00:00", 0.9, "drift:compare"),
    ])
    return p


def test_s5_no_secret_user_info_query_or_fragment_survives(lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", STUB_KEY)
    p = leaky(lens)
    text = export(lens, p.id)
    for s in [*SHAPE_SAMPLES, STUB_KEY, "u:p", "api-key=", "?api-key", "#f", "=x"]:
        assert s not in text, s
    doc = json.loads(text)
    for s in strings(doc):
        for bad in [*SHAPE_SAMPLES, STUB_KEY, "u:p@", "api-key=x", "#f"]:
            assert bad not in s, (bad, s)
    assert [o["value"] for o in objs(doc, "url")] == ["https://h.example:8443/v1"]
    assert snap(doc)["host_class"] == "public"
    assert ext(model(doc, p.id))["mll_model"]["host_class"] == "public"
    assert not re.search(r"key-[0-9a-f]{12}", text)
    validate_all(doc)


@pytest.mark.parametrize("location,env", [
    ("https://tenantkey12345.h.example/v1", "tenantkey12345"),
    ("https://sk-live0123456789abcdefXYZ.h.example/v1", None),
    ("https://TenantKey12345.h.example/v1", "TenantKey12345"),          # R11: a mixed-case key in the host
    ("https://tenantkey12345.h.example/v1", "TenantKey12345"),          # R11: compared case-insensitively
    ("https://x.sk-live0123456789abcdefXYZ.example/v1", None)])         # R11: a key shape that is not the first label
def test_r3_a_secret_in_the_host_omits_the_url(lens, monkeypatch, location, env):
    if env:
        monkeypatch.setenv("MODELLENS_API_KEY", env)
    pid = "5715000021" + hashlib.sha256((location + str(env)).encode()).hexdigest()[:2]
    save(lens, pid, Target(kind="endpoint", location=location, model_hint="m", api_style="openai"), [])
    text = export(lens, pid)
    doc = json.loads(text)
    assert objs(doc, "url") == [] and snap(doc)["url_omitted_reason"] == "the location contains a secret"
    secret = (env or "sk-live0123456789abcdefXYZ").lower()
    assert secret not in text.lower()
    assert snap(doc)["host_class"] == "public"
    validate_all(doc)


@pytest.mark.parametrize("path", ["/v1/TenantKey12345", "/v1/tenantkey12345", "/TENANTKEY12345/v1"])
def test_r11_a_key_in_the_path_drops_the_path(lens, monkeypatch, path):
    monkeypatch.setenv("MODELLENS_API_KEY", "TenantKey12345")
    pid = "5715000022" + hashlib.sha256(path.encode()).hexdigest()[:2]
    save(lens, pid, Target(kind="endpoint", location="https://h.example" + path, model_hint="m",
                           api_style="openai"), [])
    text = export(lens, pid)
    doc = json.loads(text)
    assert [u["value"] for u in objs(doc, "url")] == ["https://h.example/"] and snap(doc)["url_path_dropped"] is True
    assert "tenantkey12345" not in text.lower()
    validate_all(doc)


def test_s5_shaped_secrets_are_scrubbed_without_the_environment(lens):
    p = leaky(lens, "571500000b02")
    text = export(lens, p.id)
    for s in SHAPE_SAMPLES:
        assert s not in text, s
    assert STUB_KEY in text           # documented (D2 note): only MODELLENS_API_KEY can scrub a key with no shape


def test_s5_no_key_alias_and_no_prompt_or_plugin_content_in_any_bundle(tmp_path):
    for case, text in cat.golden_texts(tmp_path).items():
        assert not re.search(r"key-[0-9a-f]{12}", text), case
        for s in ("PROMPT-TEXT-MUST-NOT-APPEAR", "REPLY-TEXT-MUST-NOT-APPEAR", "SYSTEM-PROMPT-MUST-NOT-APPEAR",
                  "ALTERNATIVE-PROMPT-MUST-NOT-APPEAR", "PLUGIN-CONTENT-MUST-NOT-APPEAR",
                  "UNMAPPED-CONTENT-MUST-NOT-APPEAR", "/Users/someone", "Explain step by step",
                  "You are a helpful assistant for ACME"):
            assert s not in text, (case, s)


# ---------------------------------------------------------------- S6: adversarial strings
RAW = ("\x1b", "\x85", "\x9b", "‮", "​", "\x00", "\r")
STIX_SHAPED = json.dumps({"type": "malware", "id": "malware--00000000-0000-4000-8000-000000000000",
                          "spec_version": "2.1", "name": "evil"})
EXT_KEY = "extension-definition--00000000-0000-4000-8000-000000000000"
BIG = "a" * (1024 * 1024)


def adversarial(lens, pid="571500000c01"):
    return save(lens, pid, Target(kind="endpoint", location="https://bad.example/v1", model_hint="m‮\x1b",
                                  api_style="openai"), [
        E("identity.name", "name‮​\x00\x1b[31m", 0.9, "endpoint:response.model"),
        E("deployment.capabilities", {"type": "x", "id": "y", "created_by_ref": "z", "extensions": {EXT_KEY: 1},
                                      "spec_version": "9", "x_evil": STIX_SHAPED, EXT_KEY: {"x_evil": 1},
                                      "‮key": "​value", "k\x1b": "v",
                                      SHAPE_SAMPLES[0]: "one", SHAPE_SAMPLES[1]: "two"}, 0.9, "listing:openrouter"),
        E("deployment.upstream_providers", [f"p{i}" for i in range(10000)], 0.9, "listing:openrouter"),
        E("deployment.listed_tokenizer", BIG, 0.5, "listing:openrouter"),
        E("deployment.listing_findings", [STIX_SHAPED, {"__mll_pairs__": [["a", 1]]}, {"rate": float("nan")}],
          0.6, "listing:openrouter"),
        E("training.license", {"\x1b": 1, "\\x1b": 2}, 0.5, "config.json:license"),
        E("architecture.parameters", float("inf"), 0.5, "config.json:n_params"),
    ])


def _raw_controls(doc) -> list:
    return [s for s in strings(doc) if any(ch in s for ch in RAW)]


def test_s6_adversarial_strings_stay_inert_text(lens):
    p = adversarial(lens)           # exported in memory: the store writes NaN/inf as null (pydantic), m4 needs them
    text = export(lens, p.id, p)
    assert text.isascii()
    doc = json.loads(text)
    assert not _raw_controls(doc)
    assert sorted(o["type"] for o in doc["objects"]) == sorted(
        ["identity", "extension-definition", "software", "url", "infrastructure", "observed-data",
         "relationship", "relationship"])
    allowed = check.ALLOWED_KEYS
    for k in keys(doc):
        assert k in allowed or k == ids.EXTENSION_ID, k
    dep = fields(ext(objs(doc, "infrastructure")[0])["mll_deployment"])
    caps = json.loads(dep["deployment.capabilities"]["value_json"])
    pairs = caps["__mll_pairs__"]                                   # m1/R8: the two sk-/hf_ keys collide as ***
    assert [k for k, _ in pairs].count("***") == 2 and sorted(v for k, v in pairs if k == "***") == ["one", "two"]
    assert ["x_evil", STIX_SHAPED] in pairs and [EXT_KEY, {"x_evil": 1}] in pairs
    assert ["\\u202ekey", "\\u200bvalue"] in pairs
    assert json.loads(dep["deployment.upstream_providers"]["value_json"]) == [f"p{i}" for i in range(10000)]
    assert json.loads(dep["deployment.listed_tokenizer"]["value_json"]) == BIG
    findings = json.loads(dep["deployment.listing_findings"]["value_json"])
    assert findings[0] == STIX_SHAPED
    assert findings[1] == {"__mll_pairs__": [["__mll_pairs__", [["a", 1]]]]}       # m1: a forged marker is wrapped
    assert findings[2] == {"rate": "nan"}                                        # m4
    lic = json.loads(fields(snap(doc))["training.license"]["value_json"])
    assert lic == {"__mll_pairs__": [["\\x1b", 1], ["\\x1b", 2]]}                # m1: escape_control collisions too
    assert json.loads(fields(snap(doc))["architecture.parameters"]["value_json"]) == "inf"
    assert model(doc, p.id)["name"] == "name\\u202e\\u200b\\x00\\x1b[31m"
    assert "\\u202e" in objs(doc, "infrastructure")[0]["name"]
    validate_all(doc)


def test_s6_value_json_is_strict_json(lens):
    p = adversarial(lens, "571500000c02")
    doc = doc_of(lens, p.id)

    def strict(s):
        return json.loads(s, parse_constant=lambda c: (_ for _ in ()).throw(ValueError(c)))
    for o in doc["objects"]:
        for e in (o.get("extensions") or {}).values():
            for k, v in _walk_items(e):
                if k.endswith("_json"):
                    strict(v)


def _walk_items(value):
    if isinstance(value, dict):
        for k, v in value.items():
            yield k, v
            yield from _walk_items(v)
    elif isinstance(value, list):
        for v in value:
            yield from _walk_items(v)


@pytest.mark.parametrize("location,value,dropped", [
    ("https://h.example/v1/‮", "https://h.example/", True),
    ("https://h.example/a b", "https://h.example/", True),
    ("https://h.example/a\\b", "https://h.example/", True),
    ("https://h.example/bücher", "https://h.example/", True),
    ("https://h.example/a%20b", "https://h.example/", True),
    ("https://bücher.example/v1", "https://xn--bcher-kva.example/v1", False),
    ("https://API.Example.COM:443/v1/chat", "https://api.example.com:443/v1/chat", False),
    ("https://h.example/" + "a" * 33, "https://h.example/", True),
    ("https://h.example/v1/acct-123456", "https://h.example/", True),
    ("https://h.example/v1/AbCdEfGhIjKl", "https://h.example/", True),
    ("https://h.example/v1/abcdef123456", "https://h.example/", True),
    ("https://h.example/openai/deployments/gpt-4o", "https://h.example/openai/deployments/gpt-4o", False),
    ("http://[2606:4700::1111]:8080/v1", "http://[2606:4700::1111]:8080/v1", False),
    ("https://h.example", "https://h.example/", False),
    ("https://h.example/v1?x=1#y", "https://h.example/v1", False),
    ("https://h.example/v1/", "https://h.example/v1/", False),           # R5: the stored trailing slash is kept
    ("https://h.example/../v1", "https://h.example/", True),             # R5: dot segments drop the path
    ("https://h.example/./v1", "https://h.example/", True),
    ("https://h.example/a//b", "https://h.example/", True),              # an empty segment: dropped, never collapsed
    ("https://h.example//v1", "https://h.example/", True),               # R12: a leading // too
])
def test_s6_m2_url_values_are_rfc3986_and_paths_conservative(lens, location, value, dropped):
    pid = "5715000d" + hashlib.sha256(location.encode()).hexdigest()[:4]
    save(lens, pid, Target(kind="endpoint", location=location, model_hint="m", api_style="openai"), [])
    doc = doc_of(lens, pid)
    urls = objs(doc, "url")
    assert [u["value"] for u in urls] == [value]
    assert schemacheck.format_ok("uri", value) and check.is_uri(value)
    assert snap(doc).get("url_path_dropped", False) is dropped
    validate_all(doc)


UNUSUAL_HOSTS = [   # inet_aton spellings, trailing dots, IPv4-mapped IPv6, shared address space
    ("http://127.1:8000/v1", "loopback"), ("http://2130706433/v1", "loopback"), ("http://0x7f000001/", "loopback"),
    ("http://0177.0.0.1/v1", "loopback"), ("http://localhost./v1", "loopback"), ("http://api.localhost./v1", "loopback"),
    ("http://10.1/v1", "private"), ("http://192.168.1.1./v1", "private"), ("http://[::ffff:127.0.0.1]/v1", "loopback"),
    ("http://[::ffff:10.0.0.1]:9/v1", "private"), ("http://100.64.0.1/v1", "private"), ("http://0.0.0.0/v1", "private"),
    ("http://[::]/v1", "private")]


@pytest.mark.parametrize("location,cls", UNUSUAL_HOSTS)
def test_r2_host_class_of_unusual_spellings(location, cls):
    assert bundle.host_class(location) == cls


@pytest.mark.parametrize("location", ["http://1.2.3.4.5/v1", "http://08.1/v1", "http://h.123/v1", "http://0x1g/v1"])
def test_r2_doubtful_hosts_get_no_url(lens, location):
    pid = "5715000f" + hashlib.sha256(location.encode()).hexdigest()[:4]
    save(lens, pid, Target(kind="endpoint", location=location, model_hint="m", api_style="openai"), [])
    doc = doc_of(lens, pid)
    assert objs(doc, "url") == [] and snap(doc)["url_omitted_reason"]
    validate_all(doc)


@pytest.mark.parametrize("location", ["http://127.0.0.1:8001/v1", "http://localhost:1/v1", "http://10.0.0.5/v1",
                                      "http://[::1]:8002/v1", "http://192.168.1.4/v1/x", "http://api.localhost/v1",
                                      *(loc for loc, _ in UNUSUAL_HOSTS)])
def test_m2_loopback_and_private_hosts_get_no_url(lens, location):
    pid = "5715000e" + hashlib.sha256(location.encode()).hexdigest()[:4]
    save(lens, pid, Target(kind="endpoint", location=location, model_hint="m", api_style="openai"), [])
    doc = doc_of(lens, pid)
    assert objs(doc, "url") == []
    assert snapshot_of(doc)["object_refs"] == [model(doc, pid)["id"]]
    assert snap(doc)["host_class"] in ("loopback", "private")
    host = location.split("//")[1].split("/")[0]
    assert host not in json.dumps(doc)
    validate_all(doc)


# ---------------------------------------------------------------- S7: lineage
def test_s7_lineage_cases(lens):
    removed = doc_of(lens, cat.ORPHAN)
    assert objs(removed, "relationship") == [] and len(objs(removed, "software")) == 1
    assert snap(removed)["lineage"]["parent_status"] == "removed"
    assert snap(removed)["lineage"]["parent_id"] == cat.REMOVED_PARENT
    assert [n["abstract"] for n in objs(removed, "note")] == ["lineage parent removed"]
    assert cat.REMOVED_PARENT not in json.dumps([o for o in removed["objects"] if o["type"] != "observed-data"
                                                 and o["type"] != "note"])
    selfp = doc_of(lens, cat.SELFP)
    assert objs(selfp, "relationship") == [] and snap(selfp)["lineage"]["parent_status"] == "cycle"
    assert [n["abstract"] for n in objs(selfp, "note")] == ["lineage cycle"]
    a = doc_of(lens, cat.CYC_A)
    rels = objs(a, "relationship", relationship_type="derived-from")
    pairs = sorted((r["source_ref"], r["target_ref"]) for r in rels)
    sa, sb = model(a, cat.CYC_A)["id"], model(a, cat.CYC_B)["id"]
    assert pairs == sorted([(sa, sb), (sb, sa)])
    assert snap(a)["lineage"]["cycle"] is True and [n["abstract"] for n in objs(a, "note")] == ["lineage cycle"]
    child = doc_of(lens, cat.CHILD)
    (rel,) = objs(child, "relationship", relationship_type="derived-from")
    assert rel["source_ref"] == model(child, cat.CHILD)["id"] and rel["target_ref"] == model(child, cat.PARENT)["id"]
    assert rel["description"] == (f"base-model-steered (profile {cat.CHILD}) is derived from base-model "
                                  f"(profile {cat.PARENT})")
    assert snap(child)["lineage"]["parent_id"] == cat.PARENT
    assert snap(child)["lineage"]["parent_status"] == "in the catalogue"
    parent = doc_of(lens, cat.PARENT)
    assert snap(parent)["lineage"]["children"] == [cat.CHILD]     # base_profile children are not edges
    merged = doc_of(lens, cat.MERGED)
    assert snap(merged)["lineage"]["base_profile"] == cat.PARENT
    assert snap(merged)["lineage"]["base_profile_status"] == "in the catalogue"
    assert objs(merged, "relationship") == []
    for d in (removed, selfp, a, child, parent, merged):
        validate_all(d)


def test_s7_not_an_id_parent_is_not_in_the_catalogue(lens):
    p = save(lens, "571500000f01", cat.file_target("/m/x.safetensors"), [
        E("lineage.parent", "not-an-id", 1.0, "lineage:modify")])
    doc = doc_of(lens, p.id)
    assert snap(doc)["lineage"]["parent_status"] == "not in the catalogue"
    assert objs(doc, "relationship") == []


def test_s7_deep_chain_one_level_and_bounded_store_calls(lens):
    prev = None
    chain = []
    for i in range(1000):
        pid = f"57151{i:07x}"
        ev = [E("identity.name", f"m{i}", 0.6, "config.json:_name_or_path")]
        if prev:
            ev.append(E("lineage.parent", prev, 1.0, "lineage:modify"))
        p = cat.profile(pid, cat.file_target(f"/m/{i}.safetensors"), ev)
        lens.store.save(p)
        chain.append(pid)
        prev = pid
    store = lens.store
    calls = {"get": 0, "removal_children": 0}
    real_get, real_rc = store.get, store.removal_children

    def get(pid):
        calls["get"] += 1
        return real_get(pid)

    def rc(pid, *a, **k):
        calls["removal_children"] += 1
        return real_rc(pid, *a, **k)
    for pid, n_neighbours in ((chain[500], 2), (chain[-1], 1)):
        p = lens.get(pid)
        ctx = cat.context(lens, p)
        calls.update(get=0, removal_children=0)
        store.get, store.removal_children = get, rc
        try:
            doc = json.loads(bundle.export(p, ctx, mll_stix.__version__))
        finally:
            store.get, store.removal_children = real_get, real_rc
        assert len(objs(doc, "software")) == 1 + n_neighbours
        assert calls == {"get": n_neighbours, "removal_children": 1}


def test_m3_unmapped_plugin_and_excluded_fields_are_presence_only(lens):
    doc = doc_of(lens, cat.EXPER)
    f = fields(snap(doc))
    assert f["identity.mystery_field"]["kind"] == "unmapped" and "value_json" not in f["identity.mystery_field"]
    assert f["costx.estimate_note"]["kind"] == "plugin" and "value_json" not in f["costx.estimate_note"]
    assert f["costx.estimate_note"]["sources"] == [cat.COSTX_SOURCE]
    ep = doc_of(lens, cat.ENDPOINT)
    g = fields(snap(ep))
    for name in ("guardrails.system_prompt", "guardrails.discrepancies"):
        assert g[name]["kind"] == "excluded"
        assert "value_json" not in g[name] and "alternatives_json" not in g[name]
    assert snap(ep)["guardrails"] == {"discrepancy_count": 1, "discrepancy_categories": ["bio"]}


def test_user_corrected_host_is_excluded(lens):
    p = save(lens, "571500001003", Target(kind="endpoint", location="https://h.example/v1", model_hint="m",
                                          api_style="openai"), [
        E("deployment.host", "internal-gw.corp.example", 1.0, "user")])
    text = export(lens, p.id)
    assert "internal-gw" not in text
    dep = fields(ext(objs(json.loads(text), "infrastructure")[0])["mll_deployment"])
    assert dep["deployment.host"]["kind"] == "excluded"


def test_r4_alternative_sources_are_path_reduced(lens):
    p = save(lens, "571500002201", cat.file_target("/m/x.safetensors"), [
        E("identity.name", "model-a", 0.8, "config.json:name"),
        E("identity.name", "model-b", 0.5, "forensics:/Users/alice/z")])
    text = export(lens, p.id)
    assert "/Users/alice" not in text
    alts = json.loads(fields(snap(json.loads(text)))["identity.name"]["alternatives_json"])
    assert any("forensics:z" in a.get("sources", []) for a in alts)


def test_r7_lineage_paths_are_reduced(lens):
    p = save(lens, "571500002202", cat.file_target("/m/x.safetensors"), [
        E("lineage.parent", "/Users/someone/models/p", 1.0, "user"),
        E("lineage.base_profile", "/Users/someone/models/b", 1.0, "user")])
    doc = doc_of(lens, p.id)
    lin = snap(doc)["lineage"]
    assert lin["parent_id"] == "p" and lin["base_profile"] == "b"
    assert lin["parent_status"] == "not in the catalogue" and "/Users/someone" not in json.dumps(doc)


def test_paths_are_reduced(lens):
    doc = doc_of(lens, cat.HFFILE)
    f = fields(snap(doc))
    assert json.loads(f["training.base_model"]["value_json"]) == "base-1b" and f["training.base_model"]["path_reduced"]
    assert json.loads(f["training.datasets"]["value_json"]) == ["fineweb-edu", "data.jsonl"]
    assert snap(doc)["file_name"] == "model.safetensors"
    assert ext(model(doc, cat.HFFILE))["mll_model"] == {"profile_id": cat.HFFILE, "target_kind": "file",
                                                        "file_name": "model.safetensors"}
    assert model(doc, cat.HFFILE)["name"] == "acme-ai/Tiny-LM-1B"
    assert "/Users/someone" not in json.dumps(doc)


# ---------------------------------------------------------------- S9: empty profiles
def test_s9_empty_profiles(lens):
    doc = doc_of(lens, cat.EMPTY_FILE)
    assert model(doc, cat.EMPTY_FILE)["name"] == "model.safetensors"
    p = save(lens, "571500001101", cat.file_target("/"), [])
    doc = doc_of(lens, p.id)
    sw = model(doc, p.id)
    assert sw["name"] == "unknown" and snap(doc)["name_source"] == "none"
    assert sorted(o["type"] for o in doc["objects"]) == ["extension-definition", "identity", "observed-data",
                                                         "software"]
    assert "fields" not in snap(doc) and "lineage" not in snap(doc)
    validate_all(doc)
    ep = doc_of(lens, cat.EMPTY)
    assert objs(ep, "note") == [] and model(ep, cat.EMPTY)["name"] == "unknown"
    validate_all(ep)


# ---------------------------------------------------------------- S10: drift and D6 (B2)
def test_s10_drift_checks_dated_from_history(lens):
    doc = doc_of(lens, cat.ENDPOINT)
    checks = sorted((o for o in objs(doc, "observed-data") if "mll_drift" in ext(o)), key=lambda o: o["created"])
    history_ts = [bundle.stix_ts(ts) for ts, _ in lens.profile_history(cat.ENDPOINT)]
    assert [c["first_observed"] for c in checks] == history_ts[1:]
    assert all(c["first_observed"] == c["last_observed"] == c["created"] == c["modified"] for c in checks)
    assert json.loads(ext(checks[0])["mll_drift"]["changes_json"]) == []
    assert json.loads(ext(checks[1])["mll_drift"]["changes_json"])[0]["signal"] == "host"
    assert all(json.loads(ext(c)["mll_drift"]["model_status_json"]) == {"served": True} for c in checks)
    assert snap(doc)["drift_checks"] == 2 and "history_rows_ignored" not in snap(doc)
    assert not [o for o in objs(doc_of(lens, cat.HFFILE), "observed-data") if "mll_drift" in ext(o)]


def test_s10_b2_history_through_store_save_keeps_the_newest_check(tmp_path):
    lz = ModelLens(tmp_path / "db2.sqlite", tmp_path / "out2")
    try:
        loc = Target(kind="endpoint", location="http://127.0.0.1:9/v1", model_hint="m", api_style="openai")
        first = cat.profile("571500001201", loc, [E("identity.name", "m", 0.9, "endpoint:response.model"),
                                                  E("deployment.drift", [], 0.9, "drift:compare"),
                                                  E("deployment.drift_checked_at", "2026-11-19T00:00:00+00:00",
                                                    0.9, "drift:compare")], updated=T_A)
        lz.store.save(first)
        second = cat.profile("571500001201", loc, [E("identity.name", "m", 0.9, "endpoint:response.model"),
                                                   E("deployment.drift", [{"signal": "host", "from": "a", "to": "b"}],
                                                     0.9, "drift:compare"),
                                                   E("deployment.drift_checked_at", "2026-11-20T00:00:00+00:00",
                                                     0.9, "drift:compare")], updated=T_B)
        lz.store.save(second)
        stored = lz.get(second.id)
        doc = json.loads(bundle.export(stored, cat.context(lz, stored), mll_stix.__version__))
        checks = [o for o in objs(doc, "observed-data") if "mll_drift" in ext(o)]
        assert len(checks) == 2 and "history_rows_ignored" not in snap(doc)
        assert any(json.loads(ext(c)["mll_drift"]["changes_json"]) for c in checks)       # the newest check
        # D6: the first state exported while a later row exists: the later row is ignored and counted
        doc = json.loads(bundle.export(first, cat.context(lz, stored), mll_stix.__version__))
        checks = [o for o in objs(doc, "observed-data") if "mll_drift" in ext(o)]
        assert len(checks) == 1 and snap(doc)["history_rows_ignored"] == 1
    finally:
        lz.close()


T_A, T_B = "2026-11-19T00:00:00+00:00", "2026-11-20T00:00:00+00:00"


# ---------------------------------------------------------------- S11: timestamps
def test_s11_never_the_wall_clock(lens, monkeypatch):
    import time
    from datetime import datetime as real_dt
    before = export(lens, cat.ENDPOINT)

    class Frozen(real_dt):
        @classmethod
        def now(cls, tz=None):
            return real_dt(2099, 1, 1, tzinfo=tz)

        @classmethod
        def utcnow(cls):
            return real_dt(2099, 1, 1)
    monkeypatch.setattr(bundle, "datetime", Frozen)
    monkeypatch.setattr(time, "time", lambda: 4102444800.0)
    assert export(lens, cat.ENDPOINT) == before


def test_s11_m7_six_fractional_digits_even_for_zero_microseconds(lens):
    p = save(lens, "571500001301", cat.file_target("/m/x.safetensors"), [], updated="2026-11-01T10:00:00+00:00",
             created="2026-11-01T10:00:00+00:00")
    doc = doc_of(lens, p.id)
    assert snapshot_of(doc)["created"] == "2026-11-01T10:00:00.000000Z"
    assert snap(doc)["updated_at"] == "2026-11-01T10:00:00.000000Z"
    assert bundle.stix_ts("2026-11-01T12:00:00+02:00") == "2026-11-01T10:00:00.000000Z"
    assert bundle.stix_ts("2026-11-01T10:00:00") == "2026-11-01T10:00:00.000000Z"       # naive = UTC, never local
    assert bundle.stix_ts("2026-11-01T10:00:00Z") == "2026-11-01T10:00:00.000000Z"


def test_s11_updated_before_created_is_adjusted(lens):
    p = save(lens, "571500001302", Target(kind="endpoint", location="http://127.0.0.1:1/v1", model_hint="m",
                                          api_style="openai"), [], updated=T0_EARLY, created=cat.T1)
    doc = doc_of(lens, p.id)
    infra = objs(doc, "infrastructure")[0]
    assert infra["created"] == infra["modified"] == bundle.stix_ts(cat.T1)
    assert snap(doc)["timestamps_adjusted"] is True
    validate_all(doc)


T0_EARLY = "2026-10-01T00:00:00+00:00"


def test_s11_unparseable_stored_time_refuses(lens, tmp_path):
    p = save(lens, "571500001303", cat.file_target("/m/x.safetensors"), [], updated="yesterday")
    with pytest.raises(ValueError, match="structural check failed"):
        export(lens, p.id)
    target = tmp_path / "never.stix.json"
    r = _cli(lens, "show", p.id, "--format", "stix", "-o", str(target))
    assert r.exit_code == 1 and "exporter stix failed" in r.output and not target.exists()


# ---------------------------------------------------------------- S12: weights are never read
def test_s12_file_profile_never_reads_the_weight_file(lens, monkeypatch, tmp_path):
    weight = tmp_path / "weights" / "model.safetensors"
    weight.parent.mkdir()
    weight.write_bytes(b"\x00" * 64)
    p = save(lens, "571500001401", Target(kind="file", location=str(weight)), [
        E("architecture.format", "safetensors", 1.0, "file:extension")])
    ctx = cat.context(lens, lens.get(p.id))
    real_open, real_read = builtins.open, Path.read_bytes
    touched = []

    def guarded_open(f, *a, **k):
        if str(f) == str(weight):
            touched.append(f)
            raise AssertionError("weight file opened")
        return real_open(f, *a, **k)

    def guarded_read(self):
        if str(self) == str(weight):
            touched.append(self)
            raise AssertionError("weight file read")
        return real_read(self)
    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(Path, "read_bytes", guarded_read)
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: (_ for _ in ()).throw(AssertionError("read_text")))
    doc = json.loads(bundle.export(lens.get(p.id), ctx, mll_stix.__version__))
    assert touched == [] and objs(doc, "infrastructure") == [] and objs(doc, "url") == []
    assert str(tmp_path) not in json.dumps(doc)


# ---------------------------------------------------------------- S13: copied logic pinned to mll-cyclonedx
def _cdx():
    return pytest.importorskip("mll_cyclonedx", reason="mll-cyclonedx not installed (the release installs every extra)")


def test_s13_mapping_tables_equal_cyclonedx():
    _cdx()
    from mll_cyclonedx import mapping as cm
    assert mapping.ROWS.keys() == cm.ROWS.keys()
    assert {k: v[0] for k, v in mapping.ROWS.items()} == {k: v[0] for k, v in cm.ROWS.items()}
    assert mapping.CORE_NAMESPACES == cm.CORE_NAMESPACES
    assert mapping.PATH_ELEMENT_FIELDS == cm.PATH_ELEMENT_FIELDS


def test_s13_kind_of_host_class_cleaner_and_lineage_equal_cyclonedx(lens, monkeypatch):
    _cdx()
    from mll_cyclonedx import bom as cb, lineage as cl, mapping as cm
    every = {f for pid in cat.CASES.values() for f in lens.get(pid).fields}
    every |= {"identity.new_thing", "costx.note", "eval.x.accuracy", "fingerprint.y", "pack.z"}
    for f in every:
        assert mapping.kind_of(f)[0] == cm.kind_of(f)[0], f
    for loc in ("http://[::1]:8000/v1", "http://localhost:8000/v1", "http://api.localhost/v1", "http://127.0.0.2/v1",
                "http://10.0.0.5:8000/v1", "http://192.168.1.4/v1", "http://169.254.1.1/v1",
                "https://api.example.com/v1", LEAKY_URL, "https://user:pw@10.1.2.3:9/v1", "http://[bad", "",
                *(loc for loc, _ in UNUSUAL_HOSTS), "http://1.2.3.4.5/v1", "http://08.1/v1"):
        assert bundle.host_class(loc) == cb.host_class(loc), loc
    monkeypatch.setenv("MODELLENS_API_KEY", STUB_KEY)
    mine, theirs = bundle.Cleaner(), cb.Cleaner()
    samples = [*RAW, *SHAPE_SAMPLES, STUB_KEY, STIX_SHAPED, EXT_KEY, "x_evil", "name‮​\x00\x1b[31m", BIG,
               "/Users/someone/x", "file:/a/b"]
    for s in samples:
        assert mine.s(s) == theirs.s(s)
        assert bundle.is_path(s) == cb.is_path(s) and bundle.last_component(s) == cb.last_component(s)
        assert bundle.source_text(s) == cb.source_text(s)
    for pid in cat.CASES.values():
        a, b = lineage.read(lens.get(pid), lens.store), cl.read(lens.get(pid), lens.store)
        assert (a.parent_id, a.parent_status, a.children, a.cycle, a.base_profile, a.base_profile_found) == \
            (b.parent_id, b.parent_status, b.children, b.cycle, b.base_profile, b.base_profile_found), pid
        assert {k: r for k, (_, r) in a.neighbours.items()} == {k: r for k, (_, r) in b.neighbours.items()}


# ---------------------------------------------------------------- S14: golden discipline (m10)
def test_s14_content_hash_is_pinned_per_mapping_version(tmp_path):
    table = json.loads(cat.HASHES.read_text())
    golden = json.loads(cat.GOLDEN.read_text())
    assert golden["mapping_version"] == ids.MAPPING_VERSION
    assert str(ids.MAPPING_VERSION) in table["sdo_sro"]
    texts = cat.golden_texts(tmp_path)
    assert cat.sdo_sro_hash(texts) == table["sdo_sro"][str(ids.MAPPING_VERSION)]
    # the golden itself carries the same content
    assert cat.sdo_sro_hash({k: v for k, v in golden["cases"].items()}) == table["sdo_sro"][str(ids.MAPPING_VERSION)]
    assert cat.object_hash(bundle.identity_object()) == table["identity"][ids.IDENTITY_CREATED]
    assert cat.object_hash(dict(ids.EXTENSION)) == table["extension-definition"][ids.SCHEMA_VERSION]


# ---------------------------------------------------------------- S15: the extension definition
def test_s15_extension_definition_constant_and_shipped_schema():
    e = ids.EXTENSION
    assert e["type"] == "extension-definition" and e["id"] == ids.EXTENSION_ID
    assert e["extension_types"] == ["property-extension"] and "extension_properties" not in e
    assert e["version"] == ids.SCHEMA_VERSION == "1.0.1"
    assert f"mll_stix/schemas/{ids.SCHEMA_FILE}" in e["schema"] and "mll_profile" in e["schema"]
    assert ids.SCHEMA_FILE == "mll-model-profile-1.0.1.json"
    assert e["created"] == ids.EXTENSION_CREATED and e["modified"] == ids.EXTENSION_MODIFIED     # 1.0.1
    assert e["created_by_ref"] == bundle.identity_object()["id"] and e["description"]
    shipped = importlib.resources.files("mll_stix") / "schemas" / ids.SCHEMA_FILE
    schema = json.loads(shipped.read_text(encoding="utf-8"))
    assert schema["version"] == ids.SCHEMA_VERSION and schema["$id"] == ids.SCHEMA_ID
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert "Apache-2.0" in schema["description"]
    assert schemacheck.Validator().object_errors(dict(e)) == []
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert meta["tool"]["setuptools"]["package-data"]["mll_stix"] == ["schemas/*.json"]


def test_s15_extension_schema_rejects_bad_payloads():
    m = _mll_schema()
    good = {"extension_type": "property-extension", "mll_model": {"profile_id": "571500000001", "target_kind": "file"}}
    assert m.errors(good) == []
    for bad in ({"extension_type": "property-extension"},
                {"extension_type": "new-sdo", "mll_model": good["mll_model"]},
                {**good, "mll_drift": {"changes_json": "[]"}},
                {"extension_type": "property-extension", "mll_model": {"profile_id": "x", "target_kind": "file",
                                                                        "extra_key": 1}},
                {"extension_type": "property-extension", "mll_model": {"profile_id": "x", "target_kind": "boat"}}):
        assert m.errors(bad), bad


# ---------------------------------------------------------------- S16: licence, metadata, docs
def test_s16_licence_readme_changelog():
    assert "Apache License" in (ROOT / "LICENSE").read_text() and "Copyright 2026 Filip Palian" in (ROOT / "NOTICE").read_text()
    readme = (ROOT / "README.md").read_text()
    assert "LLM/AI assistance" in readme and "## Licence" in readme
    assert "| STIX object |" in readme                       # the mapping table
    for phrase in ("derived-from", "not validated with a reference validator", "ROUND_HALF_UP",
                   "bundle.json", "mll-model-profile-1.0.1.json", "__mll_pairs__", "MODELLENS_API_KEY",
                   "application/stix+json;version=2.1"):
        assert phrase in readme, phrase
    log = (ROOT / "CHANGELOG.md").read_text()
    assert "## [Unreleased]" in log
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text())
    assert meta["project"]["name"] == "mll-stix" and meta["project"]["license"] == "Apache-2.0"
    assert meta["project"]["entry-points"]["modellens.plugins"] == {"stix": "mll_stix:plugin"}
    notices = (REPO / "THIRD_PARTY_NOTICES").read_text()
    assert "plugins/mll-stix/tests/schema" in notices and "OASIS" in notices


def test_plugin_imports_only_plugin_api_and_never_cyclonedx():
    for py in PLUGIN.rglob("*.py"):
        text = py.read_text()
        for m in re.findall(r"^\s*(?:from|import)\s+(modellens[\w.]*)", text, re.M):
            assert m == "modellens.plugin_api", (py.name, m)
        assert "mll_cyclonedx" not in text, py.name


def test_stdlib_only():
    allowed = set(sys.stdlib_module_names) | {"modellens", "mll_stix"}
    for py in PLUGIN.rglob("*.py"):
        for m in re.findall(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", py.read_text(), re.M):
            assert m in allowed or m == "__future__", (py.name, m)


def test_no_generated_at_and_core_version_gated(lens, monkeypatch):
    src = "".join(py.read_text() for py in PLUGIN.rglob("*.py"))
    assert "generated_at" not in src                         # m7
    from modellens import plugin_api
    doc = doc_of(lens, cat.EMPTY_FILE)
    assert snap(doc)["producer"] == {"plugin": "mll-stix", "plugin_version": mll_stix.__version__,
                                     "core": "ModelLens", "core_version": plugin_api.core_version()}
    monkeypatch.delattr(plugin_api, "core_version")         # an older core: degrade, never fail (O3)
    doc = doc_of(lens, cat.EMPTY_FILE)
    assert "core_version" not in snap(doc)["producer"]
    validate_all(doc)


def test_exporter_raises_when_its_check_fails(lens, monkeypatch):
    monkeypatch.setattr(check, "structure", lambda doc: ["forced"])
    with pytest.raises(ValueError, match="structural check failed: forced"):
        export(lens, cat.CHILD)


def test_output_is_canonical_ascii_json(lens):
    for pid in cat.CASES.values():
        text = export(lens, pid)
        assert text.isascii() and text.endswith("}\n")
        assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        doc = json.loads(text)
        assert set(doc) == {"type", "id", "objects"} and doc["type"] == "bundle"
        assert all(o["spec_version"] == "2.1" for o in doc["objects"])
        for o in doc["objects"]:
            if o["type"] in SDO_SRO and o["type"] != "identity":
                assert o["created_by_ref"] == bundle.identity_object()["id"], o["id"]      # m9


# ---------------------------------------------------------------- K4 + m13: through the core (entry point, strict)
def _cli(lens, *args):
    from modellens import cli
    return CliRunner().invoke(cli.main, list(args), obj=lens)


def test_k4_show_format_stix_and_output_file(lens, tmp_path):
    r = _cli(lens, "show", cat.HFFILE, "--format", "stix")
    assert r.exit_code == 0, r.output
    assert r.stdout == export(lens, cat.HFFILE)
    target = tmp_path / "b.stix.json"
    r = _cli(lens, "show", cat.HFFILE, "--format", "stix", "-o", str(target))
    assert r.exit_code == 0 and r.stdout == ""
    assert target.read_text() == export(lens, cat.HFFILE) and stat.S_IMODE(target.stat().st_mode) == 0o600
    r = _cli(lens, "show", cat.HFFILE, "--format", "stix", "-o", str(target))
    assert r.exit_code == 1 and "exists" in r.output
    r = _cli(lens, "show", cat.ENDPOINT, "--format", "stix", "-o", str(target), "--overwrite")
    assert r.exit_code == 0 and target.read_text() == export(lens, cat.ENDPOINT)
    link = tmp_path / "link.stix.json"
    link.symlink_to(tmp_path / "elsewhere.json")
    r = _cli(lens, "show", cat.HFFILE, "--format", "stix", "-o", str(link), "--overwrite")
    assert r.exit_code == 1 and "symlink" in r.output and not (tmp_path / "elsewhere.json").exists()
    folder = tmp_path / "adir"
    folder.mkdir()
    r = _cli(lens, "show", cat.HFFILE, "--format", "stix", "-o", str(folder))
    assert r.exit_code == 1 and "directory" in r.output
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o500)
    try:
        r = _cli(lens, "show", cat.HFFILE, "--format", "stix", "-o", str(ro / "x.stix.json"))
        assert r.exit_code == 1 and not (ro / "x.stix.json").exists()
    finally:
        ro.chmod(0o700)
    r = _cli(lens, "show", cat.HFFILE, "--format", "stix", "--evidence")
    assert r.exit_code == 2


def test_k4_ambiguous_prefix_exits_like_show_and_writes_nothing(lens, tmp_path):
    """K4: as `show` exits today on an ambiguous prefix. That is exit 1 (a ClickException listing the matches), not
    the 2 the plan's parenthesis says (question for); nothing is written."""
    target = tmp_path / "amb.stix.json"
    plain = _cli(lens, "show", "5715")
    r = _cli(lens, "show", "5715", "--format", "stix", "-o", str(target))
    assert r.exit_code == plain.exit_code == 1 and not target.exists() and r.stdout == ""
    assert "5715" in r.output


def test_k4_doctor_and_help_name_the_exporter(lens):
    r = _cli(lens, "doctor")
    assert "stix (application/stix+json, .stix.json)" in r.output
    r = _cli(lens, "show", "--help")
    assert "stix (mll-stix)" in " ".join(r.output.split())


def test_k4_export_writes_nothing_and_sends_nothing(lens, tmp_path):
    import sqlite3
    db = Path(lens.store.path)

    def snapshot():
        files = {str(p.relative_to(tmp_path)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in sorted(tmp_path.rglob("*")) if p.is_file()}
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        dump = {t: sorted(map(repr, con.execute(f"SELECT * FROM {t}"))) for t in tables}
        con.close()
        return files, dump
    before = snapshot()
    out = tmp_path.parent / (tmp_path.name + "-bundles")
    out.mkdir()
    for case, pid in cat.CASES.items():
        assert _cli(lens, "show", pid, "--format", "stix").exit_code == 0
        assert _cli(lens, "show", pid, "--format", "stix", "-o", str(out / f"{case}.stix.json")).exit_code == 0
    assert snapshot() == before and len(os.listdir(out)) == len(cat.CASES)


def test_m13_bundle_over_64_mib_is_refused_and_nothing_written(lens, tmp_path):
    p = save(lens, "571500001501", cat.file_target("/m/x.safetensors"), [
        E("training.license", "​" * 9_000_000, 0.5, "config.json:license")])
    target = tmp_path / "huge.stix.json"
    r = _cli(lens, "show", p.id, "--format", "stix", "-o", str(target))
    assert r.exit_code == 1 and "64 MiB" in r.output and not target.exists()
    assert not [f for f in os.listdir(tmp_path) if f.startswith(".mll-export-")]


def test_plugin_is_loaded_by_the_core_with_its_exporter():
    from modellens import plugins
    plugins.discover()
    name, ex = plugins.exporters()["stix"]
    assert name == "stix" and ex.media_type == "application/stix+json" and ex.suffix == ".stix.json"
    assert mll_stix.plugin.api == 2 and mll_stix.PLUGIN_API == 2
    assert mll_stix.MEDIA_TYPE == "application/stix+json" and mll_stix.SUFFIX == ".stix.json"




# ---------------------------------------------------------------- V1: exporters never block a core release
# mll-stix's own field coverage, mirroring mll-cyclonedx C2/R3. A core field
# without a mapping row (or a new core namespace) is exported presence-only and warns here, never fails.
WRITE_RE = re.compile(r"""(?:Evidence\(\s*field=|\bE\(\s*|\bfield=)f?["']([a-z_]+)\.""")


def _core_sources():
    import modellens
    core = Path(modellens.__file__).resolve().parent
    return {py: py.read_text(encoding="utf-8") for py in core.rglob("*.py")}


def _plugin_prefixes() -> set:
    from modellens import plugins
    plugins.discover()
    return {px for p in plugins.active() for px in (getattr(p, "source_prefixes", None) or ())}


def unknown_namespaces() -> set:
    from modellens import schemas
    found = {ns for text in _core_sources().values() for ns in WRITE_RE.findall(text)}
    found |= {f.split(".", 1)[0] for f in schemas.PROFILE_FIELDS}
    assert {"forensics", "eval", "behavior", "identity"} <= found      # the scan sees them
    return found - set(mapping.CORE_NAMESPACES) - _plugin_prefixes()


def unmapped_core_fields() -> list:
    from modellens import schemas
    found = {ns for text in _core_sources().values() for ns in WRITE_RE.findall(text)}
    namespaces = sorted((found | {f.split(".", 1)[0] for f in schemas.PROFILE_FIELDS}) & set(mapping.CORE_NAMESPACES))
    literal = re.compile(r"[\"']((?:" + "|".join(namespaces) + r")\.[a-z_]+)[\"']")
    fields_ = set(schemas.PROFILE_FIELDS)
    for text in _core_sources().values():
        fields_ |= set(literal.findall(text))
    return sorted(f for f in fields_ if not mapping.has_row(f))


def test_v1_every_known_core_field_has_a_mapping_row():
    cat.warn_unmapped(unmapped_core_fields())
    assert mapping.kind_of("identity.new_thing")[0] == mapping.UNMAPPED
    assert mapping.kind_of("costx.note")[0] == mapping.PLUGIN


def test_v1_every_namespace_the_core_writes_is_known():
    for ns in sorted(unknown_namespaces()):
        cat.warn_unmapped([f"{ns}.*"])


def test_a3_a_new_core_field_warns_and_does_not_fail(monkeypatch):
    from modellens import schemas
    monkeypatch.setattr(schemas, "PROFILE_FIELDS", (*schemas.PROFILE_FIELDS, "identity.fake_new_field"))
    real = _core_sources()
    monkeypatch.setitem(globals(), "_core_sources", lambda: {
        **real, Path("fake.py"): 'E("deployment.fake_scanned", 1, 0.9, "probe:x")\nE("newns.fake", 1, 0.9, "x")'})
    with pytest.warns(cat.UnmappedCoreField) as rec:
        test_v1_every_known_core_field_has_a_mapping_row()
        test_v1_every_namespace_the_core_writes_is_known()
    said = {str(w.message) for w in rec}
    assert {"identity.fake_new_field: exported presence-only", "deployment.fake_scanned: exported presence-only",
            "newns.*: exported presence-only"} <= said


def test_a3_a_new_derived_core_field_leaves_the_golden_passing_with_a_warning(tmp_path, monkeypatch):
    from modellens import refine
    from modellens.plugin_api import Evidence
    real = refine.derive
    monkeypatch.setattr(refine, "derive", lambda p: [*real(p), Evidence(field="identity.fake_new_field", value="x",
                                                                         confidence=0.5, source="derived:fake")])
    assert "identity.fake_new_field" in cat.endpoint_profile().fields
    with pytest.warns(cat.UnmappedCoreField, match="identity.fake_new_field: exported presence-only"):
        test_s1_golden_bytes_and_two_runs_identical(tmp_path)


def test_a3_the_export_of_an_unmapped_core_field_is_presence_only(lens):
    p = save(lens, "57150000f001", Target(kind="endpoint", location="http://127.0.0.1:9/v1"), [
        E("identity.fake_new_field", "SECRET-VALUE-NEVER-EXPORTED", 0.7, "probe:x"),
        E("newns.fake", "OTHER-VALUE-NEVER-EXPORTED", 0.7, "probe:x")])
    text = export(lens, p.id)
    assert "SECRET-VALUE" not in text and "OTHER-VALUE" not in text
    f = fields(snap(json.loads(text)))
    assert f["identity.fake_new_field"]["kind"] == "unmapped" and "value_json" not in f["identity.fake_new_field"]
    assert f["newns.fake"]["kind"] == "plugin" and "value_json" not in f["newns.fake"]


# ---------------------------------------------------------------- core 0.47.1 (backlog 190): host details never exported
HOST_SENTINELS = ("abuse@rir-sentinel.example", "noc@registrar-sentinel.example", "Sentinelton", "Sentinel Region",
                  "Sentinel Holder Org", "Sentinel Registrar", "64599", "198.51.100.77")


def _seed_host_details(host):
    """A full host-details store for `host` (role mailboxes, city, ASN, holder, registrar): hostinfo never feeds a
    profile, so none of it may reach an export."""
    from modellens.hostinfo import store as hstore
    hstore.write({
        "host_lookup": [{"host": host, "looked_at": "2026-12-01T00:00:00+00:00", "domain": "example.com", "status": "ok",
                         "addresses": [{"address": "198.51.100.77", "class": "public"}], "note": None}],
        "ip_rdap": [{"address": "198.51.100.77", "cidr": "198.51.100.0/24", "name": "SENTINEL-NET",
                     "holder": "Sentinel Holder Org", "country": "NZ", "country_source": "network",
                     "registry": "https://rdap.example/", "looked_at": "2026-12-01T00:00:00+00:00", "result": "ok",
                     "city": "Sentinelton", "city_region": "Sentinel Region", "asns": [64599], "reader": 2,
                     "contacts": [{"role": "abuse", "email": "abuse@rir-sentinel.example"}]}],
        "domain_rdap": [{"domain": "example.com", "ldh_name": "example.com", "registrar": "Sentinel Registrar",
                         "looked_at": "2026-12-01T00:00:00+00:00", "result": "ok", "reader": 2,
                         "contacts": [{"role": "abuse", "email": "noc@registrar-sentinel.example"}]}]})
    from modellens import hostinfo
    doc = hostinfo.view(host)
    assert doc and "Sentinelton" in json.dumps(doc)          # the store really holds them


def test_backlog190_no_host_details_in_any_export(lens):
    for pid in cat.CASES.values():
        p = lens.get(pid)
        if p.target.kind == "endpoint":
            host = (p.target.location.split("://", 1)[-1].split("/", 1)[0].rsplit(":", 1)[0]).strip("[]")
            _seed_host_details(host)
    for pid in cat.CASES.values():
        out = export(lens, pid)
        assert not any(s in out for s in HOST_SENTINELS), pid
