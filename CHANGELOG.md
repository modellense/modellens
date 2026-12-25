# Changelog

All notable changes to ModelLens (core) are listed here. Plugins keep their own changelogs under `plugins/`.

## [0.71.0] - 2026-12-25
- Drift sweeps are faster and compare the public listing of models first probed without a key, and safer handling of API keys.

## [0.70.0] - 2026-12-24
- Drift reports changes in what an endpoint lists about a model, the watchlist drops ids an endpoint no longer lists, and fixes.

## [0.69.1] - 2026-12-24
- Safer handling of API keys in REST, Python and `mll serve`, and fixes.

## [0.69.0] - 2026-12-24
- Endpoint statistics list more shared values, and fixes.

## [0.68.0] - 2026-12-24
- One key rule for every command that uses a saved profile, and fixes.

## [0.67.0] - 2026-12-23
- Plugins can have settings.

## [0.66.0] - 2026-12-22
- Host groups: sort endpoints by the kind of host behind them.

## [0.65.0] - 2026-12-22
- `mll diff` recognises more kinds of weight edits.

## [0.64.0] - 2026-12-20
- List the sections inside an unreadable "v3" container file (name, size, and a text or entropy class).

## [0.63.0] - 2026-12-19
- The watchlist shows what an endpoint lists as one row per endpoint.

## [0.62.0] - 2026-12-15
- Input types for free and anonymous models.

## [0.61.0] - 2026-12-15
- One endpoint per base URL; small improvements to Probe all.

## [0.60.1] - 2026-12-14
- More known endpoints and reference prices.

## [0.60.0] - 2026-12-11
- Check ladder: anonymous checks everywhere, the keyed probe only where a key is bound to the host (`mll keys`); `mll endpoints add`.

## [0.59.0] - 2026-12-10
- API route and WebSocket availability checks; text provenance evidence.

## [0.58.0] - 2026-12-08
- List model files that cannot be read (encrypted or vendor formats) by size, SHA-256 and format.

## [0.57.0] - 2026-12-08
- Probe every stored endpoint in one go, and an anonymous free check when no key is set.

## [0.56.0] - 2026-12-08
- Server versions from Ollama- and vLLM-style endpoints, a host line in `mll show`, and a checked AIMap import.

## [0.55.0] - 2026-12-08
- Exposure and certificate organisation changes as drift signals.

## [0.54.0] - 2026-12-08
- The anonymous check and the Free and Anonymous labels, input types from models.dev, Kilo and OVHcloud entries, and test time limits.

## [0.53.0] - 2026-12-07
- `mll drift --all --every INTERVAL` keeps sweeping in the terminal, records alerts in the catalogue and can hand them to a local program or a webhook.

## [0.52.1] - 2026-12-07
- A model first probed without a key gets no key from chat or other commands, and chat errors say plainly what went wrong.

## [0.52.0] - 2026-12-07
- `mll probe` keeps TLS certificate details from its own connections, and a `--targets` line without a model checks that host without a key.

## [0.51.0] - 2026-12-07
- `mll drift` marks each change major or minor, and `--fail-on major` exits 0 when every change is minor.

## [0.50.0] - 2026-12-07
- `mll show` opens with two summary lines, who answers behind an endpoint and whether it is open, with their reasons.

## [0.49.1] - 2026-12-06
- Every command's help says in plain words what it does, what it reads, writes and sends, with an example.

## [0.49.0] - 2026-12-06
- `mll import aimap`: AIMap scan exports become endpoint profiles (local, no request).

## [0.48.2] - 2026-12-05
- Hong Kong and Macao count as China when comparing listed and measured regions.

## [0.48.1] - 2026-12-05
- Small fixes for the new API styles: no-key probes, credential notes, Gemini model choice, local-server base URLs.

## [0.48.0] - 2026-12-05
- Five more API styles: OpenAI Responses, Gemini, Ollama, TGI and llama.cpp; small host-details fixes.

## [0.47.1] - 2026-12-05
- Small fixes: host-details contact and city checks, probe status when the request limit is reached.

## [0.47.0] - 2026-12-03
- Host details: endpoint statistics, role contacts, city and AS numbers; lookups continue past their request limit.

## [0.46.1] - 2026-12-03
- Small fixes: listing notes, partial probe results, host details state.

## [0.46.0] - 2026-12-03
- Listing paths: more catalogue paths, clearer answers (HTTP 405, server info, hosts that answer every path alike).

## [0.45.2] - 2026-12-02
- Housekeeping.

## [0.45.1] - 2026-12-01
- Small improvements.

## [0.45.0] - 2026-12-01
- Plugin interface additions for recording traffic mll did not send.

## [0.44.3] - 2026-12-01
- Bug fixes.

## [0.44.2] - 2026-12-01
- Bug fixes.

## [0.44.1] - 2026-11-30
- Packaging update.

## [0.44.0] - 2026-11-30
- Custom probe prompt sets (`mll prompts`, `mll probe --prompts`).

## [0.43.7] - 2026-11-30
- More robust reference-data and free-model updates.

## [0.43.6] - 2026-11-30
- Fixes and small improvements.

## [0.43.5] - 2026-11-30
- Re-probing the same endpoint under another URL spelling updates its profile.

## [0.43.4] - 2026-11-30
- Clearer error messages.

## [0.43.3] - 2026-11-30
- URLs that carry credentials are refused.

## [0.43.2] - 2026-11-30
- Fixes and small improvements.

## [0.43.1] - 2026-11-30
- Fixes and small improvements.

## [0.43.0] - 2026-11-30
- Rate-limit retries and the models each reply reports.

## [0.42.1] - 2026-11-29
- Host details for the GUI.

## [0.42.0] - 2026-11-29
- Host details for endpoints (`mll endpoints lookup`).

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
