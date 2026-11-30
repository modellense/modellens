# mll-stix

A [ModelLens](../../README.md) plugin: a STIX 2.1 JSON bundle of what mll knows about a stored model profile (identity,
deployment, evidence with confidence, lineage, drift), for threat-intelligence tooling.

```bash
uv sync --extra stix
mll show MODEL_ID --format stix                      # to stdout
mll show MODEL_ID --format stix -o model.stix.json   # to a new file (mode 0600); --overwrite replaces one
```

Share the bundle, not `--format json`: json is the stored profile as REST returns it (not scrubbed: base URL,
discovered system prompt, reply text), while the bundle is scrubbed and leaves those out (below).

The export is local: it reads the profile, its stored history and its lineage neighbours from the catalogue. It sends
no request and writes nothing; the core writes the `-o` file. Standard library only. The media type is
`application/stix+json` (TAXII and STIX name `application/stix+json;version=2.1`; the core's media-type rule takes no
parameters in 0.25.0, a later core may widen it). The suffix is `.stix.json`.

## What the bundle holds

| STIX object | When | What it carries |
|---|---|---|
| `identity` (§4.5) | always | the producer, ModelLens (`identity_class` `system`); constant content |
| `extension-definition` (§7.3) | always | mll's property extension "ModelLens model profile" version 1.0.1 (below) |
| `software` (§6.14), the model | always | `name`, `vendor`, `version`; extension `mll_model` {`profile_id`, `target_kind`, `file_name` or `host_class`} |
| `software`, a lineage neighbour | parent in the catalogue, children | the same object as in the neighbour's own export |
| `observed-data` (§4.14), profile snapshot | always, one per stored state | extension `mll_profile`: every field with kind, confidence, sources, value; producer versions; lineage status; guardrail counts; timestamps |
| `observed-data`, drift check | one per recorded drift check | extension `mll_drift`: the stored changes and model status; dated from the history row |
| `infrastructure` (§4.8) | endpoint profiles | `name` "API endpoint serving <model id>", a description; extension `mll_deployment`: the `deployment.*` fields, host class, API style |
| `url` (§6.15) | endpoint profiles on a **public** host only | `scheme://host[:port]/path` (below) |
| `relationship` `consists-of` (§4.8) | endpoint profiles | infrastructure → model software, infrastructure → url |
| `relationship` `derived-from` (§3.7) | per lineage edge | **child derived-from parent** (source = child, target = parent), with a description that says so |
| `note` (§4.13) | a removed or cyclic lineage parent | `abstract`, `content`, `object_refs` |

Not used: `grouping` (the bundle is the container), `file` (mll records no file hash), `location`, indicators and
sightings (mll observes models, it does not assert malice), `infrastructure_types` (no open-vocabulary value fits an
LLM API endpoint).

- **Name, vendor, version.** `name` is `identity.name`, else the endpoint model id, else the file name, else
  `unknown` (`name_source` in the snapshot says which). SCOs are not versioned (§3.6): the `software` object of a
  profile keeps one id, and its `name`/`vendor`/`version` follow the latest export. Everything that changes over time
  is in the versioned profile snapshot.
- **Fields.** Each field is an object in `fields`: `field` (the dotted mll name, as a value), `kind`
  (`value`/`excluded`/`unmapped`/`plugin`/`experimental`), `stix_confidence`, `mll_confidence`, `sources`, and
  `value_json`/`alternatives_json` (canonical JSON text). A core field with no mapping row, and any plugin field, has
  presence, confidence and sources only (fail closed). Left out on purpose: discovered system prompts and guardrail
  discrepancies (prompts and replies; the count and categories are in `guardrails`), and `deployment.host` when it is a
  user correction. A string value that is a local path is reduced to its last part (`path_reduced`), also inside
  `training.datasets` and in a `forensics:<path>` source. The full file path is never exported (`file_name` only).
- **Confidence.** STIX `confidence` does not apply to SCOs (§3.2), so each field's confidence is in the extension:
  `stix_confidence = int((Decimal(repr(float(c))) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))` for a stored
  finite number `0 <= c <= 1` (not a bool; -0 becomes 0): 0.125 → 13, 0.005 → 1, 0.995 → 100, 0.994999 → 99.
  Anything else (NaN, ±inf, < 0, > 1) has no `stix_confidence` and `confidence_status` "invalid"; never clamped.
  `mll_confidence` always holds the stored value as text. Appendix A's tables are not used (they have no 0–1 scale).
- **Lineage.** One level each way. A removed parent (an id no longer in the catalogue), a self-parent or a stored
  cycle never becomes a dangling reference: the snapshot's `lineage` says so and a `note` is written.
- **Drift.** One `observed-data` per recorded check, dated from its history row. A history row whose stored profile
  is newer than the exported one (a save between the two reads) is ignored and counted (`history_rows_ignored`).
- **The location.** A `url` object only for a public host, built from parsed parts: lower-cased scheme, IDNA host,
  IPv6 in brackets, the stored port, and the path only when every segment is short and plain (at most 32 characters
  of `A-Za-z0-9._~-`, fewer than 6 digits, and not 12 or more characters mixing letters and digits or both cases);
  otherwise, or when a segment is empty, `.` or `..`, the path is dropped (`/`, `url_path_dropped`); a stored trailing
  slash is kept. Never user info, query or fragment. The value is an RFC 3986 URI (checked at export time). Loopback
  and private hosts get no `url`: the host class (loopback/private/public, computed locally without DNS) only. The
  host class reads one trailing dot away, inet_aton spellings (`127.1`, `2130706433`, `0x7f000001`) and IPv4-mapped
  IPv6 as the address they name, and counts every non-global address (shared `100.64.0.0/10`, unspecified, reserved)
  as private. When in doubt there is no `url` and the snapshot says why (`url_omitted_reason`): a numeric host that
  is not a canonical address, a name that is not two or more DNS labels ending in a non-numeric label, a host that
  cannot be IDNA-encoded, or a host that holds a secret (checked as stored, lower-cased and IDNA-encoded, label by label, with `MODELLENS_API_KEY` compared case-insensitively). A path that holds a secret is dropped.

## The extension

`extension-definition--bcad80af-3951-4466-bfc3-7c5e097763bf`, "ModelLens model profile", version 1.0.1, a property
extension (never top-level). Its `schema` is plain text (STIX 2.1 §7.3.1 allows a URL or plain text); the normative
JSON schema (draft 2020-12, BSD-3-Clause) is shipped in this package as
`mll_stix/schemas/mll-model-profile-1.0.1.json` (`$id` `urn:modellens:mll-stix:schema:mll-model-profile:1.0.1`).
There is no public URL yet. The extension object holds `extension_type` "property-extension" and exactly one payload:
`mll_model` (software), `mll_profile` and `mll_drift` (observed-data), `mll_deployment` (infrastructure). Every key
follows §7.3.2; no value is null and no list or object is empty.

Data never becomes a STIX property name: field names are values, and structured values are canonical JSON text. A
dict whose keys collide after cleaning (two different keys that scrub to `***`, or a control character and its escaped
text), or that has the key `__mll_pairs__`, is written as `{"__mll_pairs__": [[key, value], ...]}` sorted by key and
value. To decode: a one-key object `{"__mll_pairs__": [...]}` is always that pairs list; anything else is a plain
object. Non-finite numbers inside values are the strings `"nan"`, `"inf"`, `"-inf"`.

## Ids and timestamps

Every id is a UUIDv5 in mll-stix's own namespace (`2c5ffd98-d671-47d4-b8d1-2f34b006e65c`, never the STIX namespace)
over a documented name (`mll_stix/ids.py`), so the same catalogue state gives the same bytes. This deviates on purpose
from §2.9's SHOULD (UUIDv4 for SDOs/SROs; UUIDv5 over the contributing properties in the STIX namespace for SCOs): two
mll profiles of one model name are never merged into one `software` object. SDO/SRO names include a mapping version,
bumped when their content changes for the same input; note ids include the profile's `updated_at`. The snapshot id
includes the profile's `updated_at`, its producer (the mll-stix version and the core version, `-` on a core without
`core_version()`) and a digest of its own payload (the first 16 hex characters of SHA-256 over the canonical
`mll_profile` without the producer block). The snapshot's lineage status depends on other profiles (a child added,
the parent removed) while `updated_at` does not, so any change of its content, or a newer producer, gives a new
object, never different content under one id and `modified` (which stays `updated_at`). Timestamps come only from stored times (profile `created_at`/`updated_at`,
history rows) or fixed constants, never from the clock; they are written in UTC with 6 fractional digits. A profile
whose `updated_at` is before its `created_at` uses `created_at` for both (`timestamps_adjusted`); a stored time that
does not parse refuses the export.

Scrubbing uses `MODELLENS_API_KEY` when it is set: an export with and without it can differ for the same id and
`modified` when the key's text occurs in stored data. Likewise, the infrastructure, drift-check, relationship and
note ids name neither the producer nor the core version, and their text passes through the core's scrubbing and
escaping: a later core that scrubs a new secret shape can change their content under the same id and `modified`
(the snapshot is covered by its digest). A clock-skewed save whose `updated_at` is before its `created_at` is
written with `created_at` for both, so two such saves of one profile share note and infrastructure ids and
`modified`. Every string is scrubbed of secret shapes and control-escaped
(bidi overrides and zero-width characters become visible `\uXXXX` text). The output is ASCII JSON with sorted keys;
nothing is cut.

## Validation

At export time the plugin runs its own structural check on every bundle (references resolve inside the bundle, every
extension names the extension definition in the bundle, ids, timestamps, required and allowed properties, no null or
empty values, STIX name rules inside the extension, relationship endpoints, the url form); a failure refuses the
export. The tests and the field trial validate every bundle against the OASIS STIX 2.1 JSON schemas
(oasis-open/cti-stix2-json-schemas c4f8d58, test data under `tests/schema/`, BSD-3-Clause, see THIRD_PARTY_NOTICES;
not shipped), each object against its own type's schema, and each extension against mll's schema, with a
standard-library draft 2020-12 subset validator (`tests/schemacheck.py`, strict RFC 3986 for `uri`). The bundles are
**not validated with a reference validator** (`stix2-validator` or the `stix2` library would be new dependencies).

Known upstream defect: the OASIS `bundle.json` rejects every `note` and `extension-definition` object, because both
match both branches of its custom-object `oneOf` (`core.json` and `cyber-observable-core.json`). The tests expect
exactly those errors at the bundle level and validate such objects against their own schemas.

Not verified: Errata 01 of STIX 2.1 for §3.7 (`derived-from`) could not be read when this was planned; the direction
used here (child derived-from parent) is stated in every relationship's description.

## For plugin developers

The core runs every exporter in a local-only scope. mll's own request paths called from the exporter (`ChatClient`,
request scopes, request plans) are refused and counted, and the export then fails. The scope covers the exporter's own
context only. It does not reach threads the exporter starts, or direct `urllib`/`requests` use. Plugins are trusted
code, and an exporter must not do either; this one only reads the catalogue. The core version comes from
`plugin_api.core_version()` when the core has it (0.25.0 and later); on an older core the snapshot leaves it out.

## Licence

Apache-2.0, like ModelLens ([LICENSE](LICENSE), [NOTICE](NOTICE)). Copyright 2026 Filip Palian. Developed by Filip Palian with
LLM/AI assistance.
