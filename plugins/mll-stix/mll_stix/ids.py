# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Identifiers and constants (decisions D1-D3).

Every id is `<type>--<uuid5(MLL_STIX_NAMESPACE, name)>` over a documented name (D1, D2: deterministic re-exports),
except the extension definition's, which is a fixed uuid4 generated once. Names (times are STIX timestamps, the
profile's own after the `updated_at < created_at` adjustment):

    identity|ModelLens
    software|<profile id>                                   (the model and lineage neighbours alike)
    url|<url value>
    infrastructure|<MAPPING_VERSION>|<profile id>
    relationship|<MAPPING_VERSION>|<type>|<source id>|<target id>
    observed-data|<MAPPING_VERSION>|snapshot|<profile id>|<updated_at>|<mll-stix version>|<core version or ->|<digest>
                     (the profile snapshot, M1; the producer named,; digest of its payload, review R1)
    observed-data|<MAPPING_VERSION>|<profile id>|<history ts>                 (a drift check)
    note|<MAPPING_VERSION>|<kind>|<profile id>|<updated_at>                    (M3: the state is in the id)
    bundle: uuid5 over the canonical JSON of the sorted objects list

D3: every SDO/SRO name includes MAPPING_VERSION; a mapping change that alters SDO/SRO content for the same input bumps
it (tests/golden/stix-content-hashes.json pins the content per version, S14). The producer identity and the
extension definition hold only content that is constant for their own constants (IDENTITY_CREATED, SCHEMA_VERSION).
"""
from __future__ import annotations

import json
import uuid

# generated once with uuid4 (2026-11-25) and committed; never the STIX namespace (D1)
MLL_STIX_NAMESPACE = uuid.UUID("2c5ffd98-d671-47d4-b8d1-2f34b006e65c")
STIX_NAMESPACE = uuid.UUID("00abedb4-aa42-466c-9c01-fed23315a9b7")      # STIX 2.1; never used by mll-stix
MAPPING_VERSION = 2              # 0.1.1 (core 0.26.0 route fields as excluded)

IDENTITY_CREATED = "2026-11-25T00:00:00.000000Z"
IDENTITY_NAME = "ModelLens"
IDENTITY_DESCRIPTION = "ModelLens (mll): identifies AI models from files and live APIs"

# ---------------------------------------------------------------- the extension definition: one constant
SCHEMA_VERSION = "1.0.1"                # 1.0.1 (mll-stix 0.1.3): the licence named in its texts is Apache-2.0
SCHEMA_FILE = f"mll-model-profile-{SCHEMA_VERSION}.json"
SCHEMA_ID = f"urn:modellens:mll-stix:schema:mll-model-profile:{SCHEMA_VERSION}"
EXTENSION_CREATED = "2026-11-25T00:00:00.000000Z"
EXTENSION_MODIFIED = "2026-11-30T00:00:00.000000Z"   # 1.0.1: never two contents under one id+modified
EXTENSION_ID = "extension-definition--bcad80af-3951-4466-bfc3-7c5e097763bf"     # uuid4, generated once, committed
SCHEMA_TEXT = (
    "Plain-text definition (STIX 2.1 section 7.3.1). The normative JSON schema of this extension is the file "
    f"mll_stix/schemas/{SCHEMA_FILE} ($id {SCHEMA_ID}), shipped in the mll-stix plugin of ModelLens (first in mll-stix "
    "0.1.0; Apache-2.0). It is a property extension: the extension object holds extension_type "
    "\"property-extension\" and exactly one of these properties. mll_model (on software): the ModelLens profile id, "
    "the target kind (file or endpoint), and the weight file's name or the endpoint's host class "
    "(loopback/private/public). mll_profile (on observed-data, one profile snapshot per stored state): every stored "
    "field with its kind, its confidence as stored (mll_confidence) and on the STIX 0-100 scale (stix_confidence), "
    "its sources, and its value and alternatives as canonical JSON text (value_json, alternatives_json; nothing from "
    "the data ever becomes a property name), plus the producer versions, lineage status, guardrail counts and "
    "timestamps. mll_deployment (on infrastructure): the endpoint's deployment.* fields in the same shape, its host "
    "class and API style. mll_drift (on observed-data, one per drift check): the stored changes and model status as "
    "canonical JSON text. There is no public URL yet.")
EXTENSION_DESCRIPTION = ("ModelLens model profile data on STIX objects: what ModelLens (mll) measured or was told about "
                         "an AI model, with confidence and sources")
EXTENSION_NAME = "ModelLens model profile"


def oid(typ: str, name: str) -> str:
    return f"{typ}--{uuid.uuid5(MLL_STIX_NAMESPACE, name)}"


def identity_id() -> str:
    return oid("identity", f"identity|{IDENTITY_NAME}")


EXTENSION = {
    "type": "extension-definition",
    "spec_version": "2.1",
    "id": EXTENSION_ID,
    "created_by_ref": identity_id(),
    "created": EXTENSION_CREATED,
    "modified": EXTENSION_MODIFIED,
    "name": EXTENSION_NAME,
    "description": EXTENSION_DESCRIPTION,
    "schema": SCHEMA_TEXT,
    "version": SCHEMA_VERSION,
    "extension_types": ["property-extension"],          # D8: nested, never top-level
}


def software_id(pid: str) -> str:
    return oid("software", f"software|{pid}")


def url_id(value: str) -> str:
    return oid("url", f"url|{value}")


def infrastructure_id(pid: str) -> str:
    return oid("infrastructure", f"infrastructure|{MAPPING_VERSION}|{pid}")


def relationship_id(rtype: str, source: str, target: str) -> str:
    return oid("relationship", f"relationship|{MAPPING_VERSION}|{rtype}|{source}|{target}")


def snapshot_id(pid: str, updated: str, plugin_version: str, core_version: str | None, digest: str) -> str:
    """the producer is part of the name, so one stored state exported by two producers is two objects
    (never two contents under one id+modified). `core_version` None (a core without the accessor) is written "-".
    Work review R1: `digest` (bundle.snapshot_digest, the payload without the producer) makes any content change,
    such as a lineage status that depends on other profiles, a new id."""
    core = core_version if core_version is not None else "-"
    return oid("observed-data",
               f"observed-data|{MAPPING_VERSION}|snapshot|{pid}|{updated}|{plugin_version}|{core}|{digest}")


def drift_id(pid: str, ts: str) -> str:
    return oid("observed-data", f"observed-data|{MAPPING_VERSION}|{pid}|{ts}")


def note_id(kind: str, pid: str, updated: str) -> str:
    return oid("note", f"note|{MAPPING_VERSION}|{kind}|{pid}|{updated}")


def bundle_id(objects: list) -> str:
    return oid("bundle", json.dumps(objects, sort_keys=True, ensure_ascii=True, separators=(",", ":"),
                                    allow_nan=False))
