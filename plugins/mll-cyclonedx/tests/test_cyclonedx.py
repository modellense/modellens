# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-cyclonedx 0.1.0."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path

import pytest
from click.testing import CliRunner

import catalogue as cat
import mll_cyclonedx
import schemacheck
from mll_cyclonedx import bom, check, mapping
from modellens.plugin_api import Evidence, ModelLens, ModelProfile, Target, rebuild

PLUGIN = Path(mll_cyclonedx.__file__).resolve().parent
ROOT = PLUGIN.parent


@pytest.fixture
def lens(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    cat.build(lz)
    yield lz
    lz.close()


def export(lens, pid, version=None):
    p = lens.get(pid)
    return bom.export(p, cat.context(lens, p), version or mll_cyclonedx.__version__)


def doc_of(lens, pid) -> dict:
    return json.loads(export(lens, pid))


def props(doc, where="component") -> dict[str, list[str]]:
    src = doc["metadata"]["component"]["properties"] if where == "component" else doc["metadata"]["properties"]
    out: dict[str, list[str]] = {}
    for pr in src:
        out.setdefault(pr["name"], []).append(pr["value"])
    return out


def save(lens, pid, target, evidence, **kw):
    p = cat.profile(pid, target, evidence, **kw)
    lens.store.save(p)
    return p


E = cat.E
COSTX_SOURCE, TOYX_SOURCE = cat.COSTX_SOURCE, cat.TOYX_SOURCE


# ---------------------------------------------------------------- C1: golden, determinism, serial
def test_c1_golden_bytes_and_two_runs_identical(lens):
    golden = json.loads(cat.GOLDEN.read_text())["cases"]
    cat.warn_unmapped(cat.drop_new_unmapped(lens, cat.golden_unmapped()))
    first = cat.exports(lens)
    assert {k: cat.normalised(v) for k, v in first.items()} == golden
    assert cat.exports(lens) == first


def test_c1_serial_is_the_uuid5_of_the_document_without_it(lens):
    from modellens.plugin_api import core_version
    for case, pid in cat.CASES.items():
        doc = doc_of(lens, pid)
        assert doc["serialNumber"] == bom.serial(doc), case
        assert doc["metadata"]["tools"]["components"] == [          # X1: sorted by name
            {"type": "application", "name": "ModelLens", "version": core_version()},
            {"type": "application", "name": "mll-cyclonedx", "version": mll_cyclonedx.__version__}]


# ---------------------------------------------------------------- X1-X3 (mll-cyclonedx 0.1.1)
def test_x1_without_the_core_accessor_the_tools_are_unchanged(lens, monkeypatch):
    from modellens import plugin_api
    monkeypatch.delattr(plugin_api, "core_version")         # a core before 0.25.0: degrade, never fail
    doc = doc_of(lens, cat.ENDPOINT)
    assert doc["metadata"]["tools"]["components"] == [
        {"type": "application", "name": "mll-cyclonedx", "version": mll_cyclonedx.__version__}]
    assert check.structure(doc) == [] and schemacheck.validate(doc) == []


def test_m14_structural_check_accepts_the_core_entry_and_nothing_else(lens):
    good = doc_of(lens, cat.CHILD)
    assert check.structure(good) == []
    bad = json.loads(json.dumps(good))
    bad["metadata"]["tools"]["components"].append({"type": "application", "name": "other", "version": "1"})
    assert check.structure(bad)


def test_c1_serial_changes_exactly_when_the_bytes_change(lens):
    a = json.loads(export(lens, cat.ENDPOINT))
    assert json.loads(export(lens, cat.ENDPOINT))["serialNumber"] == a["serialNumber"]
    b = json.loads(export(lens, cat.ENDPOINT, version="9.9.9"))
    assert b["serialNumber"] != a["serialNumber"]
    p = lens.get(cat.ENDPOINT)
    p.updated_at = "2026-11-21T00:00:00+00:00"
    lens.store.save(p)
    c = json.loads(export(lens, cat.ENDPOINT))
    assert c["serialNumber"] != a["serialNumber"] and c["metadata"]["timestamp"] == "2026-11-21T00:00:00Z"
    # a neighbour's change changes the parent's BOM (M1)
    before = json.loads(export(lens, cat.PARENT))
    child = lens.get(cat.CHILD)
    child.updated_at = "2026-11-22T00:00:00+00:00"
    lens.store.save(child)
    after = json.loads(export(lens, cat.PARENT))
    assert after["serialNumber"] != before["serialNumber"] and after["metadata"]["timestamp"] == "2026-11-22T00:00:00Z"


def test_c1_output_is_canonical_ascii_json(lens):
    for pid in cat.CASES.values():
        text = export(lens, pid)
        assert text.isascii() and text.endswith("}\n")
        assert text == json.dumps(json.loads(text), sort_keys=True, indent=2, ensure_ascii=True) + "\n"
        doc = json.loads(text)
        names = [(p["name"], p["value"]) for p in doc["metadata"]["component"]["properties"]]
        assert names == sorted(names)
        assert [c["bom-ref"] for c in doc["components"]] == sorted(c["bom-ref"] for c in doc["components"])
        assert [d["ref"] for d in doc["dependencies"]] == sorted(d["ref"] for d in doc["dependencies"])


# ---------------------------------------------------------------- O2: the schema
def test_o2_schema_files_match_their_provenance():
    text = (ROOT / "tests" / "schema" / "PROVENANCE.md").read_text()
    rows = re.findall(r"\| `([^`]+)` \| (\d+) \| `([0-9a-f]{64})` \|", text)
    assert len(rows) == 5
    for name, size, sha in rows:
        data = (ROOT / "tests" / "schema" / name).read_bytes()
        assert len(data) == int(size) and hashlib.sha256(data).hexdigest() == sha, name
    assert "5fee6af48d43c751dc6a5b31138f06af2b10bac5" in text


def test_o2_every_golden_case_validates_against_the_cyclonedx_17_schema(lens):
    v = schemacheck.Validator()
    golden = json.loads(cat.GOLDEN.read_text())["cases"]
    for case, pid in cat.CASES.items():
        assert v.errors(doc_of(lens, pid)) == [], case
        g = json.loads(golden[case])
        g["serialNumber"] = bom.serial(g)
        assert v.errors(g) == [], case
    assert v.formats_seen <= set(schemacheck.FORMATS_CHECKED)


def test_o2_schema_is_test_data_not_shipped():
    assert not list(PLUGIN.rglob("*.schema.json"))
    notices = (ROOT.parent.parent / "THIRD_PARTY_NOTICES").read_text()
    assert "plugins/mll-cyclonedx/tests/schema/bom-1.7.schema.json" in notices and "Apache-2.0" in notices


# ---------------------------------------------------------------- C2: mapping drift
# namespaces come from the code, never from a list kept beside the mapping. Every field the core
# writes is an `Evidence(field=...)` / `E(...)` first argument or a `field=` keyword (f-strings: the part before the
# first dot), plus the dict-key form of attach_forensics; a found namespace must be a core namespace or a plugin prefix.
WRITE_RE = re.compile(r"""(?:Evidence\(\s*field=|\bE\(\s*|\bfield=)f?["']([a-z_]+)\.""")


def _core_sources():
    import modellens
    core = Path(modellens.__file__).resolve().parent
    for name in ("drift.py", "listings.py", "service.py"):
        assert (core / name).exists()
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
    fields = set(schemas.PROFILE_FIELDS)
    for text in _core_sources().values():
        fields |= set(literal.findall(text))
    return sorted(f for f in fields if not mapping.has_row(f))


def test_r3_every_namespace_the_core_writes_is_known():
    """a new core namespace warns (its fields export presence-only as plugin fields)."""
    for ns in sorted(unknown_namespaces()):
        cat.warn_unmapped([f"{ns}.*"])


def test_c2_every_known_core_field_has_a_mapping_row():
    """a core field without a row warns, never fails (it exports presence-only)."""
    cat.warn_unmapped(unmapped_core_fields())
    for f in ("eval.mmlu.accuracy", "behavior.mmlu.truncation_rate", "behavior.x.repetition_rate",
              "forensics.edit_type", "forensics.compared_to"):
        assert mapping.has_row(f), f
    assert mapping.kind_of("identity.new_thing")[0] == mapping.UNMAPPED
    assert mapping.kind_of("costx.note")[0] == mapping.PLUGIN


def _fake_core_field(monkeypatch):
    """A3: a new core field in schemas.PROFILE_FIELDS, one only the source scan sees and a new
    namespace."""
    from modellens import schemas
    monkeypatch.setattr(schemas, "PROFILE_FIELDS", (*schemas.PROFILE_FIELDS, "identity.fake_new_field"))
    real = _core_sources()
    monkeypatch.setitem(globals(), "_core_sources", lambda: {
        **real, Path("fake.py"): 'E("deployment.fake_scanned", 1, 0.9, "probe:x")\nE("newns.fake", 1, 0.9, "x")'})


def test_a3_a_new_core_field_warns_and_does_not_fail(monkeypatch):
    _fake_core_field(monkeypatch)
    with pytest.warns(cat.UnmappedCoreField) as rec:
        test_c2_every_known_core_field_has_a_mapping_row()
        test_r3_every_namespace_the_core_writes_is_known()
    said = {str(w.message) for w in rec}
    assert {"identity.fake_new_field: exported presence-only", "deployment.fake_scanned: exported presence-only",
            "newns.*: exported presence-only"} <= said


def test_a3_a_new_derived_core_field_leaves_the_golden_passing_with_a_warning(tmp_path, monkeypatch):
    from modellens import refine
    real = refine.derive
    monkeypatch.setattr(refine, "derive", lambda p: [*real(p), Evidence(field="identity.fake_new_field", value="x",
                                                                         confidence=0.5, source="derived:fake")])
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    cat.build(lz)
    assert any("identity.fake_new_field" in lz.get(pid).fields for pid in cat.CASES.values())
    with pytest.warns(cat.UnmappedCoreField, match="identity.fake_new_field: exported presence-only"):
        test_c1_golden_bytes_and_two_runs_identical(lz)
    assert "identity.fake_new_field" not in lz.get(cat.ENDPOINT).fields         # left out for the comparison only
    lz.close()


def test_a3_the_export_of_an_unmapped_core_field_is_presence_only(lens):
    p = save(lens, "cdx0000000f1", Target(kind="endpoint", location="http://127.0.0.1:9/v1"), [
        E("identity.fake_new_field", "SECRET-VALUE-NEVER-EXPORTED", 0.7, "probe:x"),
        E("newns.fake", "OTHER-VALUE-NEVER-EXPORTED", 0.7, "probe:x")])
    text = export(lens, p.id)
    assert "SECRET-VALUE" not in text and "OTHER-VALUE" not in text
    pr = props(json.loads(text))
    assert pr["mll:unmapped:identity.fake_new_field"] == ["present"]
    assert pr["mll:plugin-field:newns.fake"] == ["present"]


def test_r3_forensics_fields_are_exported_and_compared_to_paths_reduced(lens):
    p = save(lens, "cdx0000000g1", Target(kind="file", location="/m/child/model.safetensors"), [
        E("forensics.anomalies", 2, 1.0, "forensics:inspect"),
        *(E(f"forensics.{k}", v, 1.0, "forensics:/Users/someone/models/parent/model.safetensors") for k, v in (
            ("edit_type", "low-rank"), ("scope", "layers 3-5"), ("weights_changed", True),
            ("weights_changed_pct", 1.25), ("tensors_changed", 6), ("layers_touched", [3, 4, 5]),
            ("compared_to", "/Users/someone/models/parent/model.safetensors"), ("max_energy_rank", 4)))])
    text = export(lens, p.id)
    assert "/Users/someone" not in text
    pr = props(json.loads(text))
    assert pr["mll:field:forensics.edit_type"] == ["low-rank"] and pr["mll:field:forensics.anomalies"] == ["2"]
    assert pr["mll:field:forensics.layers_touched"] == ["[3,4,5]"] and pr["mll:field:forensics.max_energy_rank"] == ["4"]
    assert pr["mll:field:forensics.compared_to"] == ["model.safetensors"]
    assert pr["mll:path-reduced:forensics.compared_to"] == ["true"]
    assert json.loads(pr["mll:source:forensics.edit_type"][0]) == ["forensics:model.safetensors"]
    assert not [n for n in pr if n.startswith("mll:plugin-field:forensics")]


def test_r4_dataset_paths_are_reduced_in_the_property_as_in_the_model_card(lens):
    p = save(lens, "cdx0000000g2", Target(kind="file", location="/m/x.safetensors"), [
        E("training.datasets", ["/Users/someone/private/data.jsonl", "/home/x/y.csv", "c4"], 0.6,
          "config.json:datasets")])
    text = export(lens, p.id)
    assert "/Users/someone" not in text and "/home/x" not in text
    doc = json.loads(text)
    pr = props(doc)
    assert json.loads(pr["mll:field:training.datasets"][0]) == ["data.jsonl", "y.csv", "c4"]
    assert pr["mll:path-reduced:training.datasets"] == ["true"]
    assert [d["name"] for d in doc["metadata"]["component"]["modelCard"]["modelParameters"]["datasets"]] == [
        "data.jsonl", "y.csv", "c4"]


def test_m3_unmapped_core_and_plugin_fields_are_presence_only(lens):
    text = export(lens, cat.EXPER)
    assert "UNMAPPED-CONTENT-MUST-NOT-APPEAR" not in text and "PLUGIN-CONTENT-MUST-NOT-APPEAR" not in text
    pr = props(json.loads(text))
    assert pr["mll:unmapped:identity.mystery_field"] == ["present"]
    assert pr["mll:plugin-field:costx.estimate_note"] == ["present"]
    assert pr["mll:source:costx.estimate_note"] == [json.dumps([COSTX_SOURCE])]
    assert "mll:field:costx.estimate_note" not in pr and "mll:field:identity.mystery_field" not in pr


def test_r4_alternative_sources_are_path_reduced(lens):
    """0.1.1."""
    p = save(lens, "cdx0000000h2", Target(kind="file", location="/m/x.safetensors"), [
        E("identity.name", "model-a", 0.8, "config.json:name"),
        E("identity.name", "model-b", 0.5, "forensics:/Users/alice/z")])
    text = export(lens, p.id)
    assert "/Users/alice" not in text
    alts = json.loads(props(json.loads(text))["mll:alternatives:identity.name"][0])
    assert any("forensics:z" in a.get("sources", []) for a in alts)


def test_m9_sources_keep_their_stored_order(lens):
    p = save(lens, "cdx0000000d2", Target(kind="file", location="/m/x.safetensors"), [
        E("architecture.type", "LlamaForCausalLM", 0.6, "config.json:architectures"),
        E("architecture.type", "LlamaForCausalLM", 0.7, "gguf:general.architecture")])
    stored = lens.get(p.id).fields["architecture.type"].sources
    assert json.loads(props(doc_of(lens, p.id))["mll:source:architecture.type"][0]) == stored


# ---------------------------------------------------------------- C5: lineage
def test_c5_lineage_cases(lens):
    removed = doc_of(lens, cat.ORPHAN)
    assert removed["components"] == [] and removed["dependencies"] == [
        {"ref": "mll:profile:" + cat.ORPHAN, "dependsOn": []}]
    assert props(removed)["mll:lineage:parent-status"] == ["not in the catalogue (removed)"]
    selfp = doc_of(lens, cat.SELFP)
    assert selfp["components"] == [] and props(selfp)["mll:lineage:parent-status"][0].startswith("cycle")
    a = doc_of(lens, cat.CYC_A)
    assert [c["bom-ref"] for c in a["components"]] == ["mll:profile:" + cat.CYC_B]
    assert props({"metadata": {"component": a["components"][0]}})["mll:lineage:role"] == ["child,parent"]
    assert {d["ref"]: d["dependsOn"] for d in a["dependencies"]} == {
        "mll:profile:" + cat.CYC_A: ["mll:profile:" + cat.CYC_B], "mll:profile:" + cat.CYC_B: ["mll:profile:" + cat.CYC_A]}
    assert "mll:warning:lineage-cycle" in props(a, "metadata")
    child = doc_of(lens, cat.CHILD)
    assert child["metadata"]["component"]["pedigree"]["notes"] == (
        f"made by steer from {cat.PARENT} (job job-0001, status accepted)")
    parent = doc_of(lens, cat.PARENT)
    assert [c["bom-ref"] for c in parent["components"]] == ["mll:profile:" + cat.CHILD]   # base_profile: no edge
    merged = doc_of(lens, cat.MERGED)
    assert props(merged)["mll:lineage:base-profile"] == [cat.PARENT]
    assert props(merged)["mll:lineage:base-profile-status"] == ["in the catalogue"]
    for d in (removed, selfp, a, child, parent, merged):
        assert check.structure(d) == []


def test_r13_lineage_paths_are_reduced(lens):
    """0.1.1: a path-valued lineage.parent / base_profile is reduced to its last part
    everywhere (properties and fields), as in mll-stix."""
    p = save(lens, "cdx0000000h3", Target(kind="file", location="/m/x.safetensors"), [
        E("lineage.parent", "/Users/someone/models/p", 1.0, "user"),
        E("lineage.base_profile", "/Users/someone/models/b", 1.0, "user")])
    text = export(lens, p.id)
    assert "/Users/someone" not in text
    pr = props(json.loads(text))
    assert pr["mll:lineage:parent"] == ["p"] and pr["mll:lineage:base-profile"] == ["b"]


def test_c5_one_level_only_and_no_recursion(lens):
    save(lens, "cdx0000000e1", Target(kind="file", location="/m/g.safetensors"), [
        E("lineage.parent", cat.CHILD, 1.0, "lineage:modify")])
    parent = doc_of(lens, cat.PARENT)
    assert [c["bom-ref"] for c in parent["components"]] == ["mll:profile:" + cat.CHILD]


# ---------------------------------------------------------------- C6: drift
def test_c6_drift_checks_dated_from_history(lens):
    pr = props(doc_of(lens, cat.ENDPOINT))
    checks = [json.loads(v) for v in pr["mll:drift:check"]]
    history_ts = [ts for ts, _ in lens.profile_history(cat.ENDPOINT)]
    assert [c["at"] for c in checks] == history_ts[1:]
    assert checks[0]["changes"] == [] and checks[1]["changes"][0]["signal"] == "host"
    assert all(c["model_status"] == {"served": True} for c in checks)
    assert "mll:drift:check" not in props(doc_of(lens, cat.HFFILE))


# ---------------------------------------------------------------- C7: secrets, control characters, paths
SHAPE_SAMPLES = ["sk-live0123456789abcdefXYZ", "hf_0123456789abcdefABCDEF", "ghp_0123456789abcdefghijABCD",
                 "github_pat_0123456789abcdefghij_XYZ", "Bearer abcdefgh123456789"]
STUB_KEY = "stubkey.zz9.plural.z.alpha"        # not a SHAPES shape: only the environment can scrub it
HEADER_FORM = "x-api-key" + f": {STUB_KEY}"


def adversarial(lens, pid="cdx0000000f1"):
    return save(lens, pid, Target(kind="file", location="/Users/someone/models/x"), [
        E("identity.name", "/Users/someone/models/x", 0.7, "config.json:_name_or_path"),
        E("training.base_model", "/Users/someone/models/base", 0.6, "adapter_config.json:base_model_name_or_path"),
        E("identity.version", "1\x1b[31m\r\x00", 0.6, "config.json:version"),
        E("training.license", f"key {SHAPE_SAMPLES[0]} and {STUB_KEY}", 0.6, f"src {SHAPE_SAMPLES[1]}"),
        E("deployment.capabilities", [*SHAPE_SAMPLES, STUB_KEY, "\x85", "\x9b", "\u202e", "\x1b",
                                       {"k\x1b": "v\u202e"}], 0.9, "listing:openrouter"),
        E("deployment.server", HEADER_FORM, 0.5, "endpoint:headers"),
        E("guardrails.system_prompt", "SECRET PROMPT ONE", 0.6, "probe:system_prompt"),
        E("guardrails.system_prompt", "SECRET PROMPT TWO", 0.5, "probe:system_prompt_two"),
        E("toyx.\x1bname", "value", 0.5, TOYX_SOURCE),
    ])


RAW = ("\x1b", "\x85", "\x9b", "\u202e", "\x00", "\r")


def raw_controls(value) -> list:
    """Every string in the document (and in property values that are JSON) holding a raw control/bidi character."""
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in raw_controls(k) + raw_controls(v)]
    if isinstance(value, list):
        return [x for v in value for x in raw_controls(v)]
    if isinstance(value, str):
        found = [value] if any(ch in value for ch in RAW) else []
        if value[:1] in "[{":
            try:
                return found + raw_controls(json.loads(value))
            except ValueError:
                pass
        return found
    return []


def test_c7_no_secret_control_character_or_prompt_survives(lens, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", STUB_KEY)
    p = adversarial(lens)
    text = export(lens, p.id)
    for s in [*SHAPE_SAMPLES, STUB_KEY, "SECRET PROMPT", "/Users/someone"]:
        assert s not in text, s
    assert text.isascii()
    doc = json.loads(text)
    assert not raw_controls(doc)            # no string anywhere (nor inside a JSON property value) holds one raw
    pr = props(doc)
    findings = json.loads(pr["mll:field:deployment.capabilities"][0])
    assert len(findings) == 11
    for item in findings:
        raw = json.dumps(item, ensure_ascii=False)
        assert not any(ch in raw for ch in ("\x1b", "\x85", "\x9b", "\u202e"))
    assert doc["metadata"]["component"]["name"] == "x" and pr["mll:path-reduced:name"] == ["true"]
    assert pr["mll:field:training.base_model"] == ["base"] and pr["mll:path-reduced:training.base_model"] == ["true"]
    assert pr["mll:present:guardrails.system_prompt"] == ["true"]
    assert "mll:alternatives:guardrails.system_prompt" not in pr
    assert any(n.startswith("mll:plugin-field:toyx.\\x1bname") for n in pr)
    assert schemacheck.validate(doc) == []


def test_c7_shaped_key_is_scrubbed_without_the_environment(lens):
    p = adversarial(lens, "cdx0000000f2")
    text = export(lens, p.id)
    for s in SHAPE_SAMPLES:
        assert s not in text, s
    assert STUB_KEY in text           # documented: only MODELLENS_API_KEY can scrub a key with no known shape


# ---------------------------------------------------------------- C8: lists are never cut
def test_c8_ten_thousand_items_in_full(lens):
    p = save(lens, "cdx0000000f3", Target(kind="endpoint", location="http://127.0.0.1:1/v1", model_hint="m",
                                          api_style="openai"), [
        E("deployment.available_models", [f"model-{i}" for i in range(10000)], 0.9, "endpoint:GET /models")])
    pr = props(doc_of(lens, p.id))
    assert json.loads(pr["mll:field:deployment.available_models"][0]) == [f"model-{i}" for i in range(10000)]


# ---------------------------------------------------------------- C9: empty profile (control)
def test_c9_empty_profile(lens):
    doc = doc_of(lens, cat.EMPTY)
    comp = doc["metadata"]["component"]
    assert comp["name"] == "unknown" and props(doc)["mll:name-source"] == ["none"]
    assert "modelCard" not in comp and "pedigree" not in comp and doc["components"] == []
    assert "mll:drift:check" not in props(doc) and check.structure(doc) == []


# ---------------------------------------------------------------- C10: endpoint privacy, host class (B1)
def test_c10_base_url_and_host_never_appear(lens):
    url = "https://u:p@h.example:8443/v1?api-key=x#f"
    p = save(lens, "cdx0000000f4", Target(kind="endpoint", location=url, model_hint="m", api_style="openai"), [
        E("identity.name", "m", 0.9, "endpoint:response.model"),
        E("deployment.host", "internal-gw.corp.example", 1.0, "user")])
    text = export(lens, p.id)
    for s in ("u:p", "h.example", "8443", "api-key", "?api-key=x", "#f", "internal-gw", "corp.example", "/v1"):
        assert s not in text, s
    pr = props(json.loads(text))
    assert pr["mll:endpoint:host-class"] == ["public"]
    assert pr["mll:present:deployment.host"] == ["true"] and "mll:field:deployment.host" not in pr


@pytest.mark.parametrize("url,cls", [
    ("http://[::1]:8000/v1", "loopback"), ("http://localhost:8000/v1", "loopback"), ("http://api.localhost/v1", "loopback"),
    ("http://127.0.0.2/v1", "loopback"), ("http://10.0.0.5:8000/v1", "private"), ("http://192.168.1.4/v1", "private"),
    ("http://169.254.1.1/v1", "private"), ("https://api.example.com/v1", "public"),
    ("https://u:p@h.example:8443/v1?api-key=x#f", "public"), ("https://user:pw@10.1.2.3:9/v1", "private"),
    ("https://api.anthropic.com/v1", "public"),
    # 0.1.1: inet_aton spellings, trailing dots, IPv4-mapped IPv6, shared address space
    ("http://127.1:8000/v1", "loopback"), ("http://2130706433/v1", "loopback"), ("http://0x7f000001/", "loopback"),
    ("http://0177.0.0.1/v1", "loopback"), ("http://localhost./v1", "loopback"), ("http://10.1/v1", "private"),
    ("http://192.168.1.1./v1", "private"), ("http://[::ffff:127.0.0.1]/v1", "loopback"),
    ("http://[::ffff:10.0.0.1]:9/v1", "private"), ("http://100.64.0.1/v1", "private"),
    ("http://0.0.0.0/v1", "private")])
def test_b1_host_class_without_dns(url, cls):
    assert bom.host_class(url) == cls


# ---------------------------------------------------------------- C11: the structural check
def test_c11_structure_rejects_broken_documents(lens):
    good = doc_of(lens, cat.CHILD)
    assert check.structure(good) == []

    def broken(fn):
        d = json.loads(json.dumps(good))
        fn(d)
        return check.structure(d)
    assert broken(lambda d: d.pop("bomFormat"))
    assert broken(lambda d: d["dependencies"].append({"ref": "mll:profile:nowhere", "dependsOn": []}))
    assert broken(lambda d: d["components"].append(dict(d["components"][0])))
    assert broken(lambda d: d["metadata"]["component"]["properties"].append({"name": "x", "value": 1}))
    assert broken(lambda d: d.update(serialNumber="urn:uuid:NOT-A-UUID"))
    assert broken(lambda d: d["metadata"]["component"].update(extra=1))
    assert broken(lambda d: d["metadata"].update(timestamp="yesterday"))
    assert broken(lambda d: d["metadata"]["component"].update(purl="pkg:npm/x"))


def test_c11_exporter_raises_when_its_check_fails(lens, monkeypatch):
    monkeypatch.setattr(check, "structure", lambda doc: ["forced"])
    with pytest.raises(ValueError, match="structural check failed: forced"):
        export(lens, cat.CHILD)


# ---------------------------------------------------------------- C12: weights are never read; no hashes
def test_c12_file_profile_never_reads_the_weight_file(lens, monkeypatch, tmp_path):
    import builtins
    weight = tmp_path / "weights" / "model.safetensors"
    weight.parent.mkdir()
    weight.write_bytes(b"\x00" * 64)
    p = save(lens, "cdx0000000f5", Target(kind="file", location=str(weight)), [
        E("architecture.format", "safetensors", 1.0, "file:extension")])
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
    doc = doc_of(lens, p.id)
    assert touched == [] and "hashes" not in doc["metadata"]["component"]
    assert props(doc)["mll:file:name"] == ["model.safetensors"] and str(tmp_path) not in json.dumps(doc)


def test_d10_purl_only_from_the_hf_cache_path(lens):
    hf = doc_of(lens, cat.HFFILE)["metadata"]["component"]
    assert hf["purl"] == "pkg:huggingface/acme-ai/Tiny-LM-1B@a1b2c3d4e5"
    p = lens.get(cat.HFFILE)                 # a user correction of the name: no purl (m12)
    p.evidence.append(Evidence(field="identity.name", value="acme-ai/Other", confidence=1.0, source="user"))
    lens.store.save(rebuild(p))
    assert "purl" not in doc_of(lens, cat.HFFILE)["metadata"]["component"]
    listing = save(lens, "cdx0000000f6", Target(kind="endpoint", location="http://127.0.0.1:1/v1", model_hint="m",
                                                api_style="openai"), [
        E("identity.hf_repo", "org/model", 0.5, "listing:openrouter")])
    doc = doc_of(lens, listing.id)
    assert "purl" not in doc["metadata"]["component"] and props(doc)["mll:field:identity.hf_repo"] == ["org/model"]


# ---------------------------------------------------------------- C13 + packaging
def test_c13_licence_readme_changelog():
    assert "Apache License" in (ROOT / "LICENSE").read_text() and "Copyright 2026 Filip Palian" in (ROOT / "NOTICE").read_text()
    readme = (ROOT / "README.md").read_text()
    assert "LLM/AI assistance" in readme and "## Licence" in readme
    assert "validated against the CycloneDX 1.7 JSON schema" in readme
    log = (ROOT / "CHANGELOG.md").read_text()
    assert "## [Unreleased]" in log


def test_plugin_imports_only_plugin_api():
    for py in PLUGIN.rglob("*.py"):
        for m in re.findall(r"^\s*(?:from|import)\s+(modellens[\w.]*)", py.read_text(), re.M):
            assert m == "modellens.plugin_api", (py.name, m)


def test_stdlib_only():
    import sys
    allowed = set(sys.stdlib_module_names) | {"modellens", "mll_cyclonedx"}
    for py in PLUGIN.rglob("*.py"):
        for m in re.findall(r"^\s*(?:from|import)\s+([A-Za-z_]\w*)", py.read_text(), re.M):
            assert m in allowed or m == "__future__", (py.name, m)


# ---------------------------------------------------------------- through the core (entry point, strict)
def _cli(lens, *args):
    from modellens import cli
    return CliRunner().invoke(cli.main, list(args), obj=lens)


def test_cli_show_format_cyclonedx_and_output_file(lens, tmp_path):
    r = _cli(lens, "show", cat.HFFILE, "--format", "cyclonedx")
    assert r.exit_code == 0, r.output
    assert r.stdout == export(lens, cat.HFFILE)
    target = tmp_path / "bom.cdx.json"
    r = _cli(lens, "show", cat.HFFILE, "--format", "cyclonedx", "-o", str(target))
    assert r.exit_code == 0 and r.stdout == ""
    assert target.read_text() == export(lens, cat.HFFILE) and stat.S_IMODE(target.stat().st_mode) == 0o600
    r = _cli(lens, "show", cat.HFFILE, "--format", "cyclonedx", "--evidence")
    assert r.exit_code == 2


def test_cli_doctor_and_help_name_the_exporter(lens):
    r = _cli(lens, "doctor")
    assert "exporters: cyclonedx (application/vnd.cyclonedx+json, .cdx.json)" in r.output
    r = _cli(lens, "show", "--help")
    assert "cyclonedx (mll-cyclonedx)" in " ".join(r.output.split())


def test_cli_export_writes_nothing_and_sends_nothing(lens, tmp_path):
    import sqlite3
    db = Path(lens.store.path)

    def snap():
        files = {str(p.relative_to(tmp_path)): hashlib.sha256(p.read_bytes()).hexdigest()
                 for p in sorted(tmp_path.rglob("*")) if p.is_file()}
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        dump = {t: sorted(map(repr, con.execute(f"SELECT * FROM {t}"))) for t in tables}
        con.close()
        return files, dump
    before = snap()
    out = tmp_path.parent / (tmp_path.name + "-boms")
    out.mkdir()
    for case, pid in cat.CASES.items():
        assert _cli(lens, "show", pid, "--format", "cyclonedx").exit_code == 0
        assert _cli(lens, "show", pid, "--format", "cyclonedx", "-o", str(out / f"{case}.cdx.json")).exit_code == 0
    assert snap() == before and len(os.listdir(out)) == len(cat.CASES)


def test_m8_shell_use_then_show_cyclonedx_to_a_file(lens, tmp_path, monkeypatch):
    import io

    from modellens import cli, shell as sh
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist"))
    out, err = io.StringIO(), io.StringIO()
    s = sh.Shell(lens, group=cli.main, out=out, err=err)
    target = tmp_path / "s.cdx.json"
    assert s.run_lines([f"use {cat.ENDPOINT}", f"show --format cyclonedx -o {target}"]) == 0, err.getvalue()
    assert target.read_text() == export(lens, cat.ENDPOINT)
    assert s.run_lines([f"use {cat.ENDPOINT}", "show --format cyclonedx"]) == 0
    assert export(lens, cat.ENDPOINT) in out.getvalue()


def test_plugin_is_loaded_by_the_core_with_its_exporter():
    from modellens import plugins
    plugins.discover()
    name, ex = plugins.exporters()["cyclonedx"]
    assert name == "cyclonedx" and ex.media_type == "application/vnd.cyclonedx+json" and ex.suffix == ".cdx.json"
    assert mll_cyclonedx.plugin.api == 2 and mll_cyclonedx.PLUGIN_API == 2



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
