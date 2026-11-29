# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The fixed profile set of the golden (plan v0.24.0 §5 C1): fixed ids, timestamps and history rows.

Regenerate the golden (only when the mapping changes on purpose; review the diff):
`cd plugins/mll-cyclonedx && MODELLENS_PLUGINS=none uv run python tests/catalogue.py tests/golden/cyclonedx-v0.1.1.json`
(0.1.1, plan v0.25.0 X1-X3: both tool versions normalised; `cyclonedx-v0.1.0.json` is kept unchanged for X3.)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from mll_cyclonedx import mapping
from modellens.plugin_api import Evidence, ExportContext, ModelProfile, Target, files, rebuild

GOLDEN = Path(__file__).parent / "golden" / "cyclonedx-v0.1.1.json"
VERSION_PLACEHOLDER = "<mll-cyclonedx version>"
CORE_VERSION_PLACEHOLDER = "<core version>"
SERIAL_PLACEHOLDER = "urn:uuid:00000000-0000-0000-0000-000000000000"
T0, T1, T2 = "2026-11-01T10:00:00+00:00", "2026-11-10T08:15:00.250000+00:00", "2026-11-20T12:30:00.123456+00:00"
HF_PATH = "/Users/someone/.cache/huggingface/hub/models--acme-ai--Tiny-LM-1B/snapshots/A1B2C3D4E5/model.safetensors"

ENDPOINT, HFFILE, PARENT, CHILD, ORPHAN, SELFP, CYC_A, CYC_B, MERGED, SUBST, EXPER, EMPTY = (
    "cdx000000001", "cdx000000002", "cdx000000003", "cdx000000004", "cdx000000005", "cdx000000006", "cdx000000007",
    "cdx000000008", "cdx000000009", "cdx00000000a", "cdx00000000b", "cdx00000000c")
# sources a plugin would write (`<prefix>:<lineage>:<method>`), as test data; named here so the core's reserved-prefix
# scan (tests/test_hooks.py) reads them as data, not as sources mll writes
COSTX_SOURCE = "costx" + ":1:claim"
TOYX_SOURCE = "toyx" + ":1:claim"
CASES = {"endpoint": ENDPOINT, "hf-file": HFFILE, "lineage-parent": PARENT, "lineage-child": CHILD,
         "removed-parent": ORPHAN, "self-parent": SELFP, "cycle-a": CYC_A, "cycle-b": CYC_B,
         "base-profile-child": MERGED, "gateway-endpoint": SUBST, "experimental": EXPER, "empty": EMPTY}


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
        *extra,
    ], rounds=3)


def history_rows(p: ModelProfile) -> list[tuple[str, ModelProfile]]:
    """The endpoint's three runs: a probe (no drift check), a check that found nothing, a check that found the host
    change (the stored profile)."""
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
    ps.append(profile(HFFILE, file_target(HF_PATH), [
        *files.hf_cache_evidence(Path(HF_PATH)),
        E("architecture.type", "LlamaForCausalLM", 0.95, "config.json:architectures"),
        E("architecture.format", "safetensors", 1.0, "file:extension"),
        E("training.datasets", ["fineweb-edu", "the-stack-v2"], 0.6, "config.json:datasets"),
        E("training.base_model", "/Users/someone/models/base-1b", 0.6, "adapter_config.json:base_model_name_or_path"),
        E("security.findings", [], 0.9, "forensics:inspect"),
    ]))
    ps.append(profile(PARENT, file_target("/models/base/model.safetensors"), [
        E("identity.name", "base-model", 0.7, "config.json:_name_or_path"),
        E("identity.version", "1.0", 0.6, "config.json:version")], updated=T1))
    ps.append(profile(CHILD, file_target("/models/out/child/model.safetensors"), [
        E("identity.name", "base-model-steered", 0.6, "config.json:_name_or_path"),
        E("lineage.parent", PARENT, 1.0, "lineage:modify"), E("lineage.modifier", "steer", 1.0, "lineage:modify"),
        E("lineage.job", "job-0001", 1.0, "lineage:modify"), E("lineage.status", "accepted", 1.0, "gate:verdict")]))
    ps.append(profile(ORPHAN, file_target("/models/out/orphan/model.safetensors"), [
        E("lineage.parent", "ffff0000dead", 1.0, "lineage:modify"),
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
    ps.append(profile(SUBST, Target(kind="endpoint", location="https://gateway.example.com/v1",
                                    model_hint="gpt-4o-2024-08-06", api_style="openai"), [
        E("identity.name", "gpt-4o-2024-08-06", 0.9, "endpoint:response.model"),
]))
    ps.append(profile(EXPER, Target(kind="endpoint", location="http://10.0.0.5:8000/v1", model_hint="mystery",
                                    api_style="openai"), [
        E("costx.estimate_note", "PLUGIN-CONTENT-MUST-NOT-APPEAR", 0.5, COSTX_SOURCE),
        E("identity.mystery_field", "UNMAPPED-CONTENT-MUST-NOT-APPEAR", 0.5, "user")]))
    ps.append(profile(EMPTY, Target(kind="endpoint", location="http://[::1]:8002/v1", model_hint=None,
                                    api_style="openai"), []))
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


def context(lens, p) -> ExportContext:
    from mll_cyclonedx.bom import utc_z
    return ExportContext(history=lens.profile_history(p.id), lens=lens, generated_at=utc_z(p.updated_at))


def normalised(text: str, drop_core: bool = False) -> str:
    """M7: the tool versions and the serial replaced by placeholders (the golden survives a version bump); plan
    v0.25.0 X2: the core's version too. `drop_core` (X3): the ModelLens tools entry left out, to compare with 0.1.0."""
    doc = json.loads(text)
    doc["serialNumber"] = SERIAL_PLACEHOLDER
    tools = doc["metadata"]["tools"]["components"]
    if drop_core:
        tools[:] = [t for t in tools if t["name"] != "ModelLens"]
    for t in tools:
        if t["name"] == "mll-cyclonedx":
            t["version"] = VERSION_PLACEHOLDER
        elif t["name"] == "ModelLens":
            t["version"] = CORE_VERSION_PLACEHOLDER
    return json.dumps(doc, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def exports(lens) -> dict:
    import mll_cyclonedx
    return {case: mll_cyclonedx.export(lens.get(pid), context(lens, lens.get(pid))) for case, pid in CASES.items()}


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


def golden_unmapped(path: Path = GOLDEN) -> set:
    """The unmapped core fields the golden holds on purpose (`mll:unmapped:<field>`)."""
    import re
    return set(re.findall(r"mll:unmapped:([A-Za-z0-9_.-]+)", path.read_text()))


def main(argv) -> int:
    import os
    import tempfile

    from modellens.plugin_api import ModelLens
    with tempfile.TemporaryDirectory(prefix="mll-cdx-golden-") as d:
        os.environ["MODELLENS_HOME"] = str(Path(d) / "home")
        os.environ.pop("MODELLENS_API_KEY", None)
        lens = ModelLens(Path(d) / "db.sqlite", Path(d) / "out")
        build(lens)
        out = {case: normalised(text) for case, text in exports(lens).items()}
        lens.close()
    Path(argv[0]).write_text(json.dumps({"note": "mll-cyclonedx BOMs of tests/catalogue.py, tool versions (mll-cyclonedx "
                                                 "and the core) and serial replaced by placeholders (plan v0.24.0 "
                                                 "revision M7, plan v0.25.0 X2)",
                                         "cases": out}, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    sys.exit(main(sys.argv[1:]))
