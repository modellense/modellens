# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The exporter's own structural check (plan v0.24.0 §4): only what the exporter writes, run on every BOM before it is
returned. The full schema validation lives in the tests (tests/schemacheck.py against the CycloneDX 1.7 JSON schema);
the schema is test data and is not shipped."""
from __future__ import annotations

import re
from datetime import datetime

SERIAL_RE = re.compile(r"^urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
PURL_RE = re.compile(r"^pkg:huggingface/[A-Za-z0-9.\-_~%]+/[A-Za-z0-9.\-_~%]+(@[a-z0-9.\-_~%]+)?$")
TOP = {"bomFormat", "specVersion", "serialNumber", "version", "metadata", "components", "dependencies"}
METADATA = {"timestamp", "tools", "component", "properties"}
COMPONENT = {"type", "bom-ref", "name", "version", "supplier", "publisher", "purl", "pedigree", "modelCard", "properties"}
NEIGHBOUR = {"type", "bom-ref", "name", "version", "properties"}
TOOL = {"type", "name", "version"}
TOOL_NAMES = ("ModelLens", "mll-cyclonedx")     # 0.1.1 (plan v0.25.0 m14): the core's entry beside the plugin's


def _props(where: str, props, errors: list[str]) -> None:
    if not isinstance(props, list):
        errors.append(f"{where}.properties is not a list")
        return
    for i, pr in enumerate(props):
        if not isinstance(pr, dict) or set(pr) != {"name", "value"}:
            errors.append(f"{where}.properties[{i}] is not {{name, value}}")
        elif not isinstance(pr["name"], str) or not isinstance(pr["value"], str) or not pr["name"]:
            errors.append(f"{where}.properties[{i}] name and value must be strings")


def _keys(where: str, obj, allowed: set, errors: list[str]) -> bool:
    if not isinstance(obj, dict):
        errors.append(f"{where} is not an object")
        return False
    extra = sorted(set(obj) - allowed)
    if extra:
        errors.append(f"{where} has keys the exporter never writes: {', '.join(extra)}")
    return True


def _component(where: str, c, allowed: set, refs: list, errors: list[str]) -> None:
    if not _keys(where, c, allowed, errors):
        return
    if c.get("type") != "machine-learning-model":
        errors.append(f"{where}.type is not machine-learning-model")
    for k in ("bom-ref", "name"):
        if not isinstance(c.get(k), str) or not c.get(k):
            errors.append(f"{where}.{k} must be a non-empty string")
    refs.append(c.get("bom-ref"))
    for k in ("version", "publisher", "purl"):
        if k in c and not isinstance(c[k], str):
            errors.append(f"{where}.{k} must be a string")
    if "purl" in c and isinstance(c["purl"], str) and not PURL_RE.match(c["purl"]):
        errors.append(f"{where}.purl is not pkg:huggingface/<org>/<name>[@<revision>]")
    if "supplier" in c and (not isinstance(c["supplier"], dict) or set(c["supplier"]) != {"name"}
                            or not isinstance(c["supplier"]["name"], str)):
        errors.append(f"{where}.supplier must be {{name: string}}")
    if "pedigree" in c and (not isinstance(c["pedigree"], dict) or set(c["pedigree"]) != {"notes"}
                            or not isinstance(c["pedigree"]["notes"], str)):
        errors.append(f"{where}.pedigree must be {{notes: string}}")
    if "modelCard" in c:
        mc = c["modelCard"]
        if not isinstance(mc, dict) or set(mc) != {"modelParameters"} or not isinstance(mc["modelParameters"], dict):
            errors.append(f"{where}.modelCard must be {{modelParameters: {{…}}}}")
        else:
            mp = mc["modelParameters"]
            extra = set(mp) - {"architectureFamily", "modelArchitecture", "datasets"}
            if extra or not mp:
                errors.append(f"{where}.modelCard.modelParameters has unexpected keys or none")
            for k in ("architectureFamily", "modelArchitecture"):
                if k in mp and not isinstance(mp[k], str):
                    errors.append(f"{where}.modelCard.modelParameters.{k} must be a string")
            for d in mp.get("datasets", []):
                if not isinstance(d, dict) or d.get("type") != "dataset" or not isinstance(d.get("name"), str) \
                        or set(d) != {"type", "name"}:
                    errors.append(f"{where}.modelCard.modelParameters.datasets items must be {{type: dataset, name}}")
    if "properties" in c:
        _props(where, c["properties"], errors)


def structure(doc) -> list[str]:
    """Problems with the document's structure; [] when it passes."""
    errors: list[str] = []
    if not _keys("bom", doc, TOP, errors):
        return errors
    if doc.get("bomFormat") != "CycloneDX":
        errors.append("bomFormat is not CycloneDX")
    if doc.get("specVersion") != "1.7":
        errors.append("specVersion is not 1.7")
    if type(doc.get("version")) is not int or doc["version"] < 1:
        errors.append("version is not a positive integer")
    if not isinstance(doc.get("serialNumber"), str) or not SERIAL_RE.match(doc["serialNumber"]):
        errors.append("serialNumber is not urn:uuid: in RFC 4122 form")
    refs: list = []
    md = doc.get("metadata")
    if _keys("metadata", md, METADATA, errors):
        ts = md.get("timestamp")
        try:
            ok = isinstance(ts, str) and ts.endswith("Z") and datetime.fromisoformat(ts[:-1] + "+00:00") is not None
        except ValueError:
            ok = False
        if not ok:
            errors.append("metadata.timestamp is not ISO-8601 in UTC (Z)")
        tools = md.get("tools")
        if not isinstance(tools, dict) or set(tools) != {"components"} or not isinstance(tools["components"], list):
            errors.append("metadata.tools must be {components: [...]}")
        else:
            for i, t in enumerate(tools["components"]):
                if _keys(f"metadata.tools.components[{i}]", t, TOOL, errors) and not all(
                        isinstance(t.get(k), str) for k in TOOL):
                    errors.append(f"metadata.tools.components[{i}] needs type, name and version strings")
            names = [t.get("name") for t in tools["components"] if isinstance(t, dict)]
            if "mll-cyclonedx" not in names or not set(names) <= set(TOOL_NAMES) or len(names) != len(set(names)):
                errors.append("metadata.tools.components must name mll-cyclonedx, and ModelLens at most once beside it")
        _component("metadata.component", md.get("component"), COMPONENT, refs, errors)
        _props("metadata", md.get("properties", []), errors)
    comps = doc.get("components", [])
    if not isinstance(comps, list):
        errors.append("components is not a list")
        comps = []
    for i, c in enumerate(comps):
        _component(f"components[{i}]", c, NEIGHBOUR, refs, errors)
    seen = set()
    for r in refs:
        if r in seen:
            errors.append(f"duplicate bom-ref {r!r}")
        seen.add(r)
    deps = doc.get("dependencies", [])
    if not isinstance(deps, list):
        errors.append("dependencies is not a list")
        deps = []
    dep_refs = set()
    for i, d in enumerate(deps):
        if not _keys(f"dependencies[{i}]", d, {"ref", "dependsOn"}, errors):
            continue
        if d.get("ref") not in seen:
            errors.append(f"dependencies[{i}].ref {d.get('ref')!r} does not resolve")
        if d.get("ref") in dep_refs:
            errors.append(f"dependencies[{i}].ref {d.get('ref')!r} appears twice")
        dep_refs.add(d.get("ref"))
        on = d.get("dependsOn", [])
        if not isinstance(on, list) or len(on) != len(set(map(str, on))):
            errors.append(f"dependencies[{i}].dependsOn must be a list of unique refs")
            continue
        for r in on:
            if r not in seen:
                errors.append(f"dependencies[{i}].dependsOn {r!r} does not resolve")
    return errors
