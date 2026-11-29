# Changelog

All notable changes to ModelLens (core) are listed here. Plugins keep their own changelogs under `plugins/`.

## [Unreleased]

<!-- DRAFT from upstream v0.41.1: review before release -->
## [0.41.1] - 2026-11-29
One read-only plugin_api addition for images and audio in the GUI's Chat tab. Released with mll-gui 0.14.0; other plugins unchanged.
### Added
- `plugin_api.media_sniff(data)`: a file's kind from its first bytes only, exactly as `mll chat --attach` decides it (`{"kind", "type", "ext"}` or None).
- `plugin_api.MEDIA_MAX_FILE`, `MEDIA_MAX_ATTACH` and `MEDIA_KINDS`: the chat media limits, read-only copies of the core's own (one source). `PLUGIN_API` stays 2.
### Notes
- No new request kind and no change to `mll chat`, its plans or what it sends.

## [0.41.0] - 2026-11-29

First public community release, under the Apache License 2.0.

- Identify models from files (Hugging Face folders, GGUF, safetensors, ONNX, PyTorch checkpoints read without
  unpickling) and from live chat APIs (OpenAI and Anthropic styles).
- Evidence with confidence for every field, merged across sources; manual corrections with `mll refine`.
- Service-probe signatures, keyless checks, listing metadata, drift checks, guardrail probes and timing for endpoints.
- Weight forensics (`inspect`, `diff`), evaluation suites and dataset checks.
- Free-model list, reference prices and a price check, watchlist rules and triage, provider and router preferences.
- Plan-first consent for every command that sends requests (`--plan-only`); a REST API and an interactive shell.
- Bundled plugins: mll-cost, mll-gui, mll-cyclonedx and mll-stix.
