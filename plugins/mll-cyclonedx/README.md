# mll-cyclonedx

A [ModelLens](../../README.md) plugin: a CycloneDX 1.7 JSON BOM (bill of materials) of a stored model profile, for
supply-chain and BOM tooling.

```bash
uv sync --extra cyclonedx
mll show MODEL_ID --format cyclonedx                 # to stdout
mll show MODEL_ID --format cyclonedx -o model.cdx.json   # to a new file (mode 0600); --overwrite replaces one
```

Share the BOM, not `--format json`: json is the stored profile as REST returns it (not scrubbed: base URL, discovered
system prompt, reply text), while the BOM is scrubbed and leaves those out (below).

The export is local: it reads the profile, its stored history and its lineage neighbours from the catalogue. It sends
no request and writes nothing; the core writes the `-o` file. Standard library only.

## What the BOM holds

- `metadata.component`: the model (`type` `machine-learning-model`, `bom-ref` `mll:profile:<id>`). `name` comes from
  `identity.name`, else the endpoint model id, else the file name, else `unknown` (`mll:name-source` says which).
  `version`, `supplier.name` (vendor) and `publisher` are set when known. `purl` (`pkg:huggingface/<org>/<name>[@rev]`)
  is set only for a file profile found in a local Hugging Face cache, when the merged name is that path's name. `modelCard.modelParameters` holds family, architecture and datasets with confidence 0.5
  or more. `hashes` are never set: mll records no weight-file hash, and the exporter never reads weights.
- Every field the profile has, as properties: `mll:field:<field>` (value), `mll:confidence:<field>`, `mll:source:<field>`
  (a JSON list in stored order) and `mll:alternatives:<field>`. Lists and dicts are canonical JSON and never cut.
- Left out on purpose: discovered system prompts and guardrail discrepancies (prompts and replies). For these the BOM
  has presence, confidence, sources, and the discrepancy count and categories. Also left out: the endpoint base URL
  (only `mll:endpoint:host-class` loopback/private/public), the full file path (only `mll:file:name`), and
  `deployment.host` when it is a user correction. A string value that is a local path is reduced to its last part
  (`mll:path-reduced:<field>`). The same rule applies to the string elements of `training.datasets` (they also fill
  the model card) and to a path after the first `:` of a source (`forensics:<compared_to>`). It does not apply inside
  other lists or dicts, where it would cut API paths such as `/v1/models`. Those values are still scrubbed and
  escaped.
- A core field with no mapping row, and any plugin field, has presence, confidence and sources only.
- Lineage: the parent and the children (one level each way) as components, with `dependencies` edges. A removed
  parent and a stored cycle are properties, never dangling references.
- Drift: one `mll:drift:check` per recorded check, dated from the history row.
- Every string is scrubbed of secret shapes (and of `MODELLENS_API_KEY` when it is set) and control-escaped. The
  output is ASCII JSON with sorted keys. Inside a dict value, keys are cleaned too, so two keys that scrub to the
  same text (for example two different `sk-…` keys used as keys) keep one entry. Which one is kept is deterministic,
  and nothing leaks.
- Deterministic: `metadata.timestamp` is the latest `updated_at` of the profiles in the BOM, never the time of the
  export. `serialNumber` is a UUID derived from the content, so the same catalogue state gives the same bytes.
- `metadata.tools` names mll-cyclonedx and, with core 0.25.0 or later, the core (`ModelLens` and its version).

## Validation

Every CycloneDX name used was checked against the CycloneDX 1.7 JSON schema (CycloneDX/specification 5fee6af). The
BOMs are validated against the CycloneDX 1.7 JSON schema (CycloneDX/specification 5fee6af) with a standard-library
draft-07 subset validator (`tests/schemacheck.py`) in the tests and the field trial; not with a reference validator. The `date-time` format is checked. The other formats in the
schema (`iri-reference`, `idn-email`, `date`, `uri`) are checked loosely. The schema files are test data under
`tests/schema/` (Apache-2.0, see THIRD_PARTY_NOTICES) and are not shipped. At export time the plugin runs its own
structural check. purl syntax for the `huggingface` type follows the purl specification as understood here; the
schema only requires a valid purl.

## For plugin developers

The core runs every exporter in a local-only scope. mll's own request paths called from the exporter (`ChatClient`,
request scopes, request plans) are refused and counted, and the export then fails. The scope covers the exporter's own
context only. It does not reach threads the exporter starts, or direct `urllib`/`requests` use. Plugins are trusted
code, and an exporter must not do either; this one only reads the catalogue.

## Licence

Apache-2.0, like ModelLens ([LICENSE](LICENSE), [NOTICE](NOTICE)). Copyright 2026 Filip Palian. Developed by Filip Palian with
LLM/AI assistance.
