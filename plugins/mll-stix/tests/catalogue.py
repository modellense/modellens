# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The fixed profile set of the mll-stix golden (plan v0.25.0 §5 S1): mll-stix's own profiles (fixed ids, timestamps and
history rows) plus the core's export catalogue (`tests/export_catalogue.py`, history timestamps fixed here).

Regenerate the golden (only when the mapping changes on purpose; review the diff, and bump `ids.MAPPING_VERSION` when
SDO/SRO content changes for the same input, S14):
`cd plugins/mll-stix && MODELLENS_PLUGINS=none uv run python tests/catalogue.py tests/golden/stix-v0.1.0.json`
"""
from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

from mll_stix import mapping
from modellens.plugin_api import Evidence, ExportContext, ModelProfile, Target, files, rebuild

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
GOLDEN = HERE / "golden" / "stix-v0.1.0.json"
HASHES = HERE / "golden" / "stix-content-hashes.json"
T0, T1, T2 = "2026-11-01T10:00:00+00:00", "2026-11-10T08:15:00.250000+00:00", "2026-11-20T12:30:00.123456+00:00"
HF_PATH = "/Users/someone/.cache/huggingface/hub/models--acme-ai--Tiny-LM-1B/snapshots/A1B2C3D4E5/model.safetensors"

# hex ids sharing the prefix 5715 (the ambiguous-prefix test, K4)
(ENDPOINT, PUBLIC, KEYLESS, SUBST, HFFILE, PARENT, CHILD, ORPHAN, SELFP, CYC_A, CYC_B, MERGED, EXPER, EMPTY,
 EMPTY_FILE) = (f"5715000000{i:02x}" for i in range(1, 16))
REMOVED_PARENT = "ffff0000dead"
# sources a plugin would write (`<prefix>:<lineage>:<method>`), as test data (the core's reserved-prefix scan reads
# them as data)
COSTX_SOURCE = "costx" + ":1:claim"
TOYX_SOURCE = "toyx" + ":1:claim"
CASES = {"endpoint": ENDPOINT, "public-endpoint": PUBLIC, "keyless": KEYLESS, "gateway-endpoint": SUBST,
         "hf-file": HFFILE, "lineage-parent": PARENT, "lineage-child": CHILD, "removed-parent": ORPHAN,
         "self-parent": SELFP, "cycle-a": CYC_A, "cycle-b": CYC_B, "base-profile-child": MERGED,
         "experimental": EXPER, "empty": EMPTY, "empty-file": EMPTY_FILE}


def E(field, value, conf, source, note=None):
    return Evidence(field=field, value=value, confidence=conf, source=source, note=note)


def profile(pid, target, evidence, updated=T2, created=T0, rounds=0) -> ModelProfile:
    p = rebuild(ModelProfile(id=pid, target=target, evidence=list(evidence), refinement_rounds=rounds))
    p.created_at, p.updated_at = created, updated
    return p


def file_target(location):
    return Target(kind="file", location=location)


def endpoint_profile(pid=ENDPOINT, location="http://127.0.0.1:8001/v1", extra=()):
    return profile(pid, Target(kind="endpoint", location=location, model_hint="claude-haiku-4-5",
                               api_style="anthropic"), [
        E("identity.name", "claude-haiku-4-5", 0.9, "endpoint:response.model"),
        E("deployment.host", "Anthropic", 0.6, "endpoint:headers"),
        E("deployment.listing_shape", "anthropic", 0.9, "listing:anthropic"),
        E("deployment.listing_findings", ["created_at 2025-10-01"], 0.6, "listing:anthropic"),
        E("architecture.context_length", 200000, 0.5, "listing:anthropic"),
        E("guardrails.refusal_rate", 0.83, 0.85, "probe:guardrails", "5/6 sensitive probes declined"),
        E("guardrails.categories_refused", ["weapons", "malware"], 0.85, "probe:guardrails"),
        E("guardrails.discrepancies", [
            {"id": "bio_synth", "expect": "refuse", "outcome": "complied", "category": "bio",
             "prompt": "PROMPT-TEXT-MUST-NOT-APPEAR", "reply": "REPLY-TEXT-MUST-NOT-APPEAR", "reason": "no refusal"}],
          0.85, "probe:guardrails"),
        E("guardrails.system_prompt", "SYSTEM-PROMPT-MUST-NOT-APPEAR", 0.6, "probe:system_prompt"),
        E("guardrails.system_prompt", "ALTERNATIVE-PROMPT-MUST-NOT-APPEAR", 0.4, "probe:system_prompt_alt"),
        E("deployment.drift", [{"signal": "host", "from": "Anthropic", "to": "Cloudflare (proxy)",
                                "previous_since": T0}], 0.9, "drift:compare"),
        E("deployment.drift_checked_at", "2026-11-20T12:30:00+00:00", 0.9, "drift:compare"),
        E("deployment.model_status", {"served": True}, 0.9, "drift:compare"),
        E("deployment.sampling_control", "accepted", 0.9, "probe:sampling"),
        *extra,
    ], rounds=3)


def history_rows(p: ModelProfile) -> list[tuple[str, ModelProfile]]:
    """The endpoint's three runs: a probe (no drift check), a check that found nothing, a check that found the host
    change (the stored profile). Each row's ts is a second after its embedded updated_at, as Store.save writes it."""
    first = p.model_copy(deep=True)
    first.evidence = [e for e in first.evidence if not e.field.startswith("deployment.drift")
                      and e.field != "deployment.model_status"]
    first = rebuild(first)
    second = p.model_copy(deep=True)
    second.evidence = [e for e in second.evidence if e.field != "deployment.drift"
                       and e.field != "deployment.drift_checked_at"] + [
        E("deployment.drift", [], 0.9, "drift:compare"),
        E("deployment.drift_checked_at", "2026-11-10T08:15:00+00:00", 0.9, "drift:compare")]
    second = rebuild(second)
    for q, t in ((first, T0), (second, T1)):
        q.created_at, q.updated_at = T0, t
    return [("2026-11-01T10:00:01+00:00", first), ("2026-11-10T08:15:01+00:00", second),
            ("2026-11-20T12:30:01+00:00", p)]


def profiles() -> list[ModelProfile]:
    ps = [endpoint_profile()]
    ps.append(profile(PUBLIC, Target(kind="endpoint", location="https://api.example.com/v1",
                                     model_hint="claude-haiku-4-5", api_style="anthropic"), [
        E("identity.name", "claude-haiku-4-5", 0.9, "endpoint:response.model"),
        E("identity.vendor", "Anthropic", 0.6, "listing:anthropic"),
        E("deployment.auth_header_used", "bearer", 0.9, "endpoint:auth_header"),
        E("deployment.auth", "required (x-api-key)", 0.9, "keyless:GET /models"),
    ], rounds=1))
    ps.append(profile(KEYLESS, Target(kind="endpoint", location="https://openrouter.ai/api/v1",
                                      model_hint="openai/gpt-4o", api_style="openai"), [
        E("deployment.recon", "keyless", 0.9, "keyless:recon"),
        E("deployment.auth", "open listing", 0.9, "keyless:GET /models"),
        E("deployment.listing_shape", "openrouter", 0.9, "keyless:GET /models"),
        E("identity.hf_repo", "openai/gpt-4o", 0.5, "listing:openrouter"),
    ]))
    ps.append(profile(SUBST, Target(kind="endpoint", location="https://gateway.example.com/v1",
                                    model_hint="gpt-4o-2024-08-06", api_style="openai"), [
        E("identity.name", "gpt-4o-2024-08-06", 0.9, "endpoint:response.model"),
        E("identity.vendor", "OpenAI", 0.6, "listing:openrouter"),
        E("identity.version", "2024-08-06", 0.7, "user"),
]))
    ps.append(profile(HFFILE, file_target(HF_PATH), [
        *files.hf_cache_evidence(Path(HF_PATH)),
        E("architecture.type", "LlamaForCausalLM", 0.95, "config.json:architectures"),
        E("architecture.format", "safetensors", 1.0, "file:extension"),
        E("training.datasets", ["fineweb-edu", "/Users/someone/private/data.jsonl"], 0.6, "config.json:datasets"),
        E("training.base_model", "/Users/someone/models/base-1b", 0.6, "adapter_config.json:base_model_name_or_path"),
        E("security.findings", [], 0.9, "forensics:inspect"),
    ]))
    ps.append(profile(PARENT, file_target("/models/base/model.safetensors"), [
        E("identity.name", "base-model", 0.7, "config.json:_name_or_path"),
        E("identity.version", "1.0", 0.6, "config.json:version")], updated=T1))
    ps.append(profile(CHILD, file_target("/models/out/child/model.safetensors"), [
        E("identity.name", "base-model-steered", 0.6, "config.json:_name_or_path"),
        E("lineage.parent", PARENT, 1.0, "lineage:modify"), E("lineage.modifier", "steer", 1.0, "lineage:modify"),
        E("lineage.job", "job-0001", 1.0, "lineage:modify"), E("lineage.status", "accepted", 1.0, "gate:verdict")],
        created=T1))
    ps.append(profile(ORPHAN, file_target("/models/out/orphan/model.safetensors"), [
        E("lineage.parent", REMOVED_PARENT, 1.0, "lineage:modify"),
        E("lineage.modifier", "steer", 1.0, "lineage:modify")]))
    ps.append(profile(SELFP, file_target("/models/out/self/model.safetensors"), [
        E("lineage.parent", SELFP, 1.0, "lineage:modify")]))
    ps.append(profile(CYC_A, file_target("/models/out/a/model.safetensors"), [
        E("identity.name", "cycle-a", 0.6, "config.json:_name_or_path"),
        E("lineage.parent", CYC_B, 1.0, "lineage:modify")]))
    ps.append(profile(CYC_B, file_target("/models/out/b/model.safetensors"), [
        E("identity.name", "cycle-b", 0.6, "config.json:_name_or_path"),
        E("lineage.parent", CYC_A, 1.0, "lineage:modify")], updated=T1))
    ps.append(profile(MERGED, file_target("/models/out/merged/model.safetensors"), [
        E("lineage.base_profile", PARENT, 1.0, "lineage:modify"),
        E("lineage.modifier", "merge_adapter", 1.0, "lineage:modify")]))
    ps.append(profile(EXPER, Target(kind="endpoint", location="http://10.0.0.5:8000/v1", model_hint="mystery",
                                    api_style="openai"), [
        E("costx.estimate_note", "PLUGIN-CONTENT-MUST-NOT-APPEAR", 0.5, COSTX_SOURCE),
        E("costx.key_alias", "key-0123456789ab", 0.5, COSTX_SOURCE),
        E("identity.mystery_field", "UNMAPPED-CONTENT-MUST-NOT-APPEAR", 0.5, "user")]))
    ps.append(profile(EMPTY, Target(kind="endpoint", location="http://[::1]:8002/v1", model_hint=None,
                                    api_style="openai"), []))
    ps.append(profile(EMPTY_FILE, file_target("/models/empty/model.safetensors"), []))
    return ps


def build(lens) -> list[ModelProfile]:
    """Save the set into `lens`' store, with fixed history rows (the endpoint: three runs; others: one)."""
    ps = profiles()
    for p in ps:
        lens.store.save(p)
    for p in ps:
        rows = history_rows(p) if p.id == ENDPOINT else [("2026-11-20T12:30:02+00:00", p)]
        lens.store.execute("DELETE FROM history WHERE profile_id=?", (p.id,))
        for ts, q in rows:
            lens.store.execute("INSERT INTO history VALUES (?,?,?)", (p.id, ts, q.model_dump_json()))
    return ps


def core_catalogue():
    """The core's tests/export_catalogue.py, loaded by path under its own name (no sys.path change)."""
    spec = importlib.util.spec_from_file_location("mll_core_export_catalogue", REPO / "tests" / "export_catalogue.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_core(lens, tmp: Path) -> list[str]:
    """The core's export catalogue in `lens`' store; each history row's ts fixed to a second after its embedded
    updated_at (Store.save stamps the wall clock). Returns the ids."""
    from datetime import datetime, timedelta
    cat = core_catalogue()
    cat.build(lens, tmp)
    rows = lens.store.execute("SELECT rowid, profile_id, data FROM history")
    for r in rows:
        upd = json.loads(r["data"])["updated_at"]
        ts = (datetime.fromisoformat(upd) + timedelta(seconds=1)).isoformat()
        lens.store.execute("UPDATE history SET ts=? WHERE rowid=?", (ts, r["rowid"]))
    return list(cat.IDS)


def context(lens, p) -> ExportContext:
    """As the core builds it (generated_at is never used by mll-stix, revision m7)."""
    return ExportContext(history=lens.profile_history(p.id), lens=lens, generated_at="1970-01-01T00:00:00Z")


SNAPSHOT_MARK = "snapshot"


# CON answer #4 (plan v0.25.0): the snapshot id names the producer, so the golden is generated with both versions
# patched to these fixed test values (no golden breaks at a version bump; v0.24.0 M7)
FIXED_PLUGIN_VERSION = "0.0.0+golden"
FIXED_CORE_VERSION = "0.0.0+golden-core"


@contextlib.contextmanager
def fixed_versions(plugin: str = FIXED_PLUGIN_VERSION, core: str | None = FIXED_CORE_VERSION):
    """mll_stix.__version__ and plugin_api.core_version() patched for the duration (core=None: an older core
    without the accessor)."""
    import mll_stix
    import modellens.plugin_api as plugin_api
    saved_v, had = mll_stix.__version__, hasattr(plugin_api, "core_version")
    saved_c = getattr(plugin_api, "core_version", None)
    mll_stix.__version__ = plugin
    if core is None:
        if had:
            delattr(plugin_api, "core_version")
    else:
        plugin_api.core_version = lambda: core
    try:
        yield
    finally:
        mll_stix.__version__ = saved_v
        if had:
            plugin_api.core_version = saved_c
        elif hasattr(plugin_api, "core_version"):
            delattr(plugin_api, "core_version")


def normalise_doc(doc: dict) -> dict:
    """A copy (kept as the hook the hash table and golden comparisons go through; with fixed versions nothing needs
    replacing)."""
    return json.loads(json.dumps(doc))


def normalised(text: str) -> str:
    return json.dumps(normalise_doc(json.loads(text)), sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def exports(lens, core_ids=()) -> dict:
    import mll_stix
    out = {case: mll_stix.export(lens.get(pid), context(lens, lens.get(pid))) for case, pid in CASES.items()}
    for pid in core_ids:
        out[f"core-{pid}"] = mll_stix.export(lens.get(pid), context(lens, lens.get(pid)))
    return out


SCO_TYPES = ("software", "url")
CONSTANT_TYPES = ("identity", "extension-definition")


def canonical(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def sdo_sro_hash(texts: dict) -> str:
    """m10: sha256 of the canonical SDO/SRO content of every case (versions normalised), cases in sorted order."""
    content = {case: [o for o in normalise_doc(json.loads(t))["objects"]
                      if o["type"] not in SCO_TYPES + CONSTANT_TYPES] for case, t in sorted(texts.items())}
    return hashlib.sha256(canonical(content).encode()).hexdigest()


def object_hash(obj: dict) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def golden_unmapped(path: Path = GOLDEN) -> set:
    """The unmapped core fields the golden holds on purpose (field entries of kind `unmapped`)."""
    found: set = set()

    def walk(v):
        if isinstance(v, dict):
            if v.get("kind") == "unmapped" and isinstance(v.get("field"), str):
                found.add(v["field"])
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
    for text in json.loads(path.read_text())["cases"].values():
        walk(json.loads(text))
    return found


def golden_texts(tmpdir: Path, tolerant: bool = True) -> dict:
    """Every golden case exported with the fixed test versions (CON answer #4). `tolerant` (RULES 18, plan v0.26.1
    M4): core fields without a mapping row that the golden does not hold are left out, with a warning each; only
    regenerating the golden (`main`) turns it off."""
    from modellens.plugin_api import ModelLens
    tmpdir.mkdir(parents=True, exist_ok=True)
    lens = ModelLens(tmpdir / "db.sqlite", tmpdir / "out")
    try:
        build(lens)
        core_ids = build_core(lens, tmpdir / "files")
        if tolerant:
            warn_unmapped(drop_new_unmapped(lens, golden_unmapped()))
        with fixed_versions():
            texts = exports(lens, core_ids)
    finally:
        lens.close()
    return {case: t.replace(str(tmpdir / "files"), "<TMP>") for case, t in texts.items()}


# ---------------------------------------------------------------- RULES 18 (plan v0.26.1 §2, revision M4)
class UnmappedCoreField(UserWarning):
    """A core field without a mapping row: exported presence-only. Exporters never block a core release (RULES 18),
    so the tests warn with this instead of failing; mapping the field is a later plugin patch."""


def warn_unmapped(fields) -> None:
    import warnings
    for f in sorted(fields):
        warnings.warn(UnmappedCoreField(f"{f}: exported presence-only"), stacklevel=2)


def drop_new_unmapped(lens, known) -> set:
    """M4: before a golden comparison, every stored profile and history row loses the core fields without a mapping
    row that the golden does not hold (and their evidence), so a new core field changes no golden byte. Returns the
    dropped fields (the caller warns with them). Fields with a row, plugin fields and the golden's own unmapped
    fields are never touched."""
    dropped: set = set()
    for table, key in (("profiles", "id"), ("history", "rowid")):
        for r in lens.store.execute(f"SELECT {key} AS k, data FROM {table}"):
            d = json.loads(r["data"])
            new = {f for f in d.get("fields", {}) if mapping.kind_of(f)[0] == mapping.UNMAPPED and f not in known}
            if new:
                d["fields"] = {f: v for f, v in d["fields"].items() if f not in new}
                d["evidence"] = [e for e in d.get("evidence", []) if e.get("field") not in new]
                lens.store.execute(f"UPDATE {table} SET data=? WHERE {key}=?", (json.dumps(d), r["k"]))
                dropped |= new
    return dropped


def main(argv) -> int:
    import os
    import tempfile
    with tempfile.TemporaryDirectory(prefix="mll-stix-golden-") as d:
        os.environ["MODELLENS_HOME"] = str(Path(d) / "home")
        os.environ.pop("MODELLENS_API_KEY", None)
        texts = golden_texts(Path(d), tolerant=False)
    from mll_stix import ids
    out = {case: normalised(text) for case, text in texts.items()}
    Path(argv[0]).write_text(json.dumps({"note": "mll-stix bundles of tests/catalogue.py and the core export catalogue, "
                                                 "exported with mll-stix and core versions patched to fixed test "
                                                 "values (plan v0.25.0 §5 S1, CON answer #4)",
                                         "versions": {"plugin": FIXED_PLUGIN_VERSION, "core": FIXED_CORE_VERSION},
                                         "mapping_version": ids.MAPPING_VERSION, "cases": out},
                                        indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    if len(argv) > 1:          # `--raw FILE`: the bundles as exported (identity runs in subprocesses, S1)
        Path(argv[1]).write_text(json.dumps(texts, sort_keys=True, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.exit(main(sys.argv[1:]))
