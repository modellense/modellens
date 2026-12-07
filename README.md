<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/mll-lockup-dark.svg">
    <img src="assets/brand/mll-lockup-light.svg" alt="ModelLens (MLL)" width="380">
  </picture>
</p>

# ModelLens (mll)

ModelLens works out **what an AI model is**: its name, family, vendor, version, architecture, training data and
guardrails. It reads model files on disk or probes a live chat API. Every answer comes with a confidence score and the
evidence behind it, and you can correct the results by hand.

This is the community edition, licensed under the [Apache License 2.0](LICENSE).

## Demo

https://github.com/user-attachments/assets/033b31ad-ca80-4448-8e3e-246a9002e921

A short tour (3 min 42 s, with sound) of the command line, the interactive shell and the web GUI.

## Contents

- [Demo](#demo)
- [What it finds](#what-it-finds)
- [Install](#install)
- [Quick start](#quick-start)
- [Commands](#commands)
- [How confidence works](#how-confidence-works)
- [Plugins](#plugins)
- [Safety and responsible use](#safety-and-responsible-use)
- [Limits](#limits)
- [Related work](#related-work)
- [Which features do you use?](#which-features-do-you-use)
- [Contributing](#contributing)
- [Licence](#licence)

## What it finds

| Section | Fields | From files | From live APIs |
|---|---|---|---|
| identity | name, family, vendor, version, size | GGUF metadata, `config.json`, model card | the served model id, response headers, self-report probes |
| architecture | type, parameters, layers, context, vocabulary, precision, quantization, tokenizer | safetensors headers, GGUF, configs, tokenizer files | listing metadata |
| training | base model, datasets, licence, languages, knowledge cutoff, method (LoRA, RLHF…) | model card, adapter config, GGUF | cutoff probe |
| guardrails | refusal rate, over-refusal rate, categories refused, moderation layer, system prompt or persona | chat template, card tags | benchmark-style probes (`probes.yaml`), `--guardrail-level 0-2` |
| deployment | host, server, available models, service and gateway, sampling control, timing, drift | – | headers, `/models` listings, service-probe signatures |

Files are only ever **read**. Pickle checkpoints are never unpickled, because unpickling can run code: their tensors
are read with a safe, non-executing reader.

## Install

With [uv](https://docs.astral.sh/uv/) (recommended):

```bash
uv sync                          # ModelLens + the dev group (pytest)
uv sync --extra train            # + torch and transformers: local evaluation of Hugging Face folders
uv sync --extra cost --extra gui --extra cyclonedx --extra stix --extra proxy   # the bundled plugins
uv run mll doctor                # dependencies and loaded plugins
```

Use the CLI on its own:

```bash
uv tool install .                # puts `mll` and `modellens` on your PATH
uvx --from . mll doctor          # or run it once without installing
```

With pip: `pip install -e .[dev]`.

## Quick start

`mll` is a short alias for `modellens`.

```bash
mll doctor                               # dependencies and plugins
mll scan ~/models                        # HF folders, .gguf, .safetensors, .onnx, .ckpt/.pt/.bin
MODELLENS_API_KEY=sk-... mll probe https://api.openai.com/v1 --model gpt-4o
mll probe http://localhost:11434/v1 --model llama3.1        # Ollama
mll probe groq --no-key                  # a known endpoint, keyless: one GET, no credential sent
mll show <id>                            # the profile; --evidence adds every observation
mll refine <id> --set identity.version=3.1   # a correction; local, no request
mll inspect <id>                         # per-tensor statistics and anomalies
mll diff <child> --parent                # what changed between two models, where, and what kind of change
mll drift <id>                           # has the deployment behind an endpoint changed?
mll serve --port 8000                    # the REST API
```

Every command that sends requests can show its plan first and send nothing: `--plan-only` prints the stages, request
counts, where credentials go and, with mll-cost, the cost estimate.

A `<id>` is the 12-character profile ID that `mll list`, `scan` and `probe` print; a unique prefix of at least 4
characters is enough on the command line.

## Commands

| Command | What it does |
|---|---|
| `scan PATH` | Find and identify model files and folders |
| `import aimap FILE…` | Turn [AIMap](https://github.com/BishopFox/aimap) scan exports into endpoint profiles (local: no request; evidence, never identity) |
| `probe URL\|NAME` | Identify a model behind a chat API (OpenAI or Anthropic style); `--targets FILE` for many |
| `list`, `show` | The catalogue and one profile (`show --format json`, and `cyclonedx`/`stix` with the exporter plugins) |
| `refine` | Correct a stored field; your value outranks measurements |
| `inspect`, `diff` | Weight statistics and anomalies; what changed between two models |
| `evaluate`, `check-data` | Score a model on an eval suite; validate a fine-tuning dataset |
| `drift` | Re-measure an endpoint's cheap signals and compare them with the stored ones; `drift --all --every 6h` keeps checking while the terminal stays open |
| `alerts`, `notify` | Alerts recorded by drift sweeps; delivery targets (a local program or a webhook) |
| `chat` | Chat with a probed endpoint or a local model, with the same plan-first consent |
| `endpoints` | Known endpoint names (`mll probe NAME`) |
| `free` | A dated, local list of models that are free to call, and where they are served |
| `refdata` | Creator prices and model facts, and a price check against them |
| `watchlist`, `triage` | Stored profiles that match written rules; endpoint profiles ranked by where to look first |
| `provider`, `route` | Providers behind your endpoints; router preferences (OpenRouter-style `provider` objects) |
| `remove` | Remove catalogue entries with their history |
| `serve`, `shell` | The REST API; an interactive shell (`use` a model, then run commands against it) |

`mll <command> --help` documents every option.

## How confidence works

- Each observation is stored as evidence: field, value, confidence and source.
- When independent sources agree, their confidence adds up (noisy-OR); when they disagree, confidence drops and the
  losing values are kept as alternatives. Sources of the same method count once.
- A manual correction (`mll refine --set`) always wins and survives a rescan.
- Every save is versioned; `GET /models/{id}/history` shows how a profile changed.

## Plugins

Plugins are separate packages that `mll` loads when installed (`mll doctor` lists them):

- **[mll-cost](plugins/mll-cost/README.md)**: the expected requests and cost before a command sends anything,
  `--max-cost`, and a usage ledger.
- **[mll-gui](plugins/mll-gui/README.md)**: `mll gui`, a local workbench on 127.0.0.1 that shows every plan before it
  sends anything.
- **[mll-cyclonedx](plugins/mll-cyclonedx/README.md)**: `mll show <id> --format cyclonedx`, a CycloneDX 1.7 BOM.
- **[mll-stix](plugins/mll-stix/README.md)**: `mll show <id> --format stix`, a STIX 2.1 bundle.
- **[mll-proxy](plugins/mll-proxy/README.md)**: `mll proxy run --upstream NAME|URL`, a local proxy (127.0.0.1) between an
  agent framework and its LLM API that forwards traffic unchanged and records hashes and counts only; `mll proxy report`
  shows tokens, cache hits, timing, reply models, tool-call repeats and loops. The GUI's Proxy view shows the same.

Writing your own: a plugin is a Python package with a `modellens.plugins` entry point that uses only
`modellens.plugin_api` (see `modellens/plugin_api.py`).

## Safety and responsible use

- ModelLens sends requests only to the endpoints you name, and a key only to the endpoint's own origin.
  `--plan-only` shows exactly what would be sent.
- Probing a third-party API must follow that provider's terms. Guardrail probes and keyless checks are for testing
  systems you own or are authorised to test.
- Contribution bundles (`mll probe --contribute`) are scrubbed of keys and personal data, but read the file before you
  share it ([CONTRIBUTING-DATA.md](CONTRIBUTING-DATA.md)).
- Report security problems privately: see [SECURITY.md](SECURITY.md).

## Limits

- A model's own self-report can be wrong or set by a system prompt; mll records it as a claim, never a measurement.
- Service-probe signatures marked unverified are capped at low confidence.
- Free tiers, prices and listings change daily; every list says when it was read.

## Related work

Other projects answer some of the same questions. mll does not use, call or ship their code or data. Each description
comes from the project's own README or paper (checked 2026-12-06); mll has not tested them.

- Which model is behind an API: [LLMmap](https://github.com/pasquini-dario/LLMmap) ([paper](https://arxiv.org/abs/2407.15847),
  USENIX Security 2025; a few chosen queries matched to learned per-model templates; MIT),
  [LLM-Fingerprinter](https://github.com/litemars/LLM-Fingerprinter) (up to 31 prompts and a classifier ensemble, family
  first, then version; MIT) and "Invisible Traces" ([paper](https://arxiv.org/abs/2501.18712), static and dynamic signals
  combined for GenAI applications).
- Which server software answers: [Julius](https://github.com/praetorian-inc/julius) (nmap-style service detection for AI
  servers; Apache-2.0) and [AIMap](https://github.com/BishopFox/aimap) (finds and probes exposed AI endpoints). mll's
  service probes do this for one endpoint.
- Request logging: [Helicone](https://github.com/Helicone/helicone) and [Langfuse](https://github.com/langfuse/langfuse)
  are full observability platforms; mll-proxy keeps only hashes and counts, never prompts or replies.
- Not to be confused with [luisrui/ModelLens](https://github.com/luisrui/ModelLens)
  ([demo](https://huggingface.co/spaces/luisrui/ModelLens), [paper](https://arxiv.org/abs/2605.07075), MIT): an unrelated
  model-selection project that recommends a pretrained model for a new dataset from public leaderboards.

## Which features do you use?

mll collects no telemetry, so we only know what you tell us. If you use it, please take a minute to tick the features
you use and say what is missing in a [feature usage issue](../../issues/new?template=feature-usage.yml).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and, for signatures and other data, [CONTRIBUTING-DATA.md](CONTRIBUTING-DATA.md).

## Licence

Apache License 2.0: see [LICENSE](LICENSE) and [NOTICE](NOTICE). Third-party files keep their own licences
([THIRD_PARTY_NOTICES](THIRD_PARTY_NOTICES)). Copyright 2026 Filip Palian; developed with LLM/AI assistance.
