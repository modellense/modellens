# Changelog

All notable changes to ModelLens (core) are listed here. Plugins keep their own changelogs under `plugins/`.

## [Unreleased]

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
