# mll-cost: what ModelLens's API requests cost

A plugin for [ModelLens](../../README.md) (`mll`). Before a command sends API requests it shows the expected requests,
tokens and cost range; `--max-cost` refuses to start above a limit; the interactive shell asks above a threshold; after
each request the usage the API reported goes into a local monthly ledger that `mll cost` sums up.

## Install

```bash
uv sync --extra cost            # ModelLens + mll-cost (add --extra modify for mll-modify)
uv run mll cost init            # writes ~/.modellens/cost/prices.yaml and config.yaml (templates, no prices)
```

## Prices: yours, dated, never fetched

mll ships **no prices** and never fetches them. Copy the prices you pay into `~/.modellens/cost/prices.yaml` (or
`$MODELLENS_HOME/cost/`), with `as_of` and `source`:

```yaml
version: 1
currency: USD
as_of: 2026-11-21
source: provider console
prices:
  - {provider: anthropic, model: claude-haiku-4-5-20251001, input_per_mtok: <USD>, output_per_mtok: <USD>}
  - {provider: openai, model: "gpt-4o-*", input_per_mtok: <USD>, output_per_mtok: <USD>, cache_read_per_mtok: <USD>}
  - {host_class: loopback, input_per_mtok: 0, output_per_mtok: 0}     # only if your local server really is free
```

`provider` is the API style (`openai` or `anthropic`). A host-class entry applies first, then the exact model id, then
the longest matching glob (case-sensitive; two equally long matches are ambiguous: no price). Local and private hosts
are **unpriced** until you say otherwise, because a local gateway may forward to a paid API.

## Commands and options

| | |
|---|---|
| `--max-cost USD` | on `probe`, `evaluate`, `drift` and plugin commands that send requests: refuse to start when the estimate may exceed USD, or when no price is on file (it cannot check). Ignored by commands that send no requests. |
| `mll cost [--month YYYY-MM] [--json]` | month-to-date (UTC) by provider and key alias, priced with your current table; unpriced rows and rows without usage are counted apart |
| `mll cost init` | write the templates (never overwrites) |
| `mll cost prices` | show the table's date, source and entries |

`config.yaml`: `confirm_above_usd` (default 0.05), `confirm_above_requests` (default 30: without a price, the shell asks
when a run to a public API may send more), `monthly_budget_usd` (default none; warnings only), `warn_at_fraction`
(default 0.8). When the budget is shared with other use, set the share mll may use.

## How the estimate works
- Per request: input up to the prompt's UTF-8 bytes + 27 (from recorded Claude usage and the test server's template),
  at least characters / 6; output up to the command's `max_tokens` (Claude models that think by default: + 1024), at
  least 1. Two thinking retries are added when a command reads model answers. Listings carry no tokens.
- The line goes to stderr on a terminal (or with `--max-cost`); scripts, pipes and the REST API see nothing new.
- **With `--plan-only` (0.1.2, with core 0.23.0):** the estimate line and the listed-price line are printed whether or
  not stderr is a terminal (on the command line; REST prints nothing), `--max-cost` still refuses (exit 1, "refused by
  plugin cost: …; nothing was sent"), no question is asked, and the budget line appears only when the ledger already
  exists. The estimate is also returned as data and shown in the plan document (`--plan-only --json`, REST
  `plan_only`) as `plugins.cost`: `requests_min`, `requests_max` (`null` = unbounded), `input_tokens` and
  `output_tokens` (`[low, high]`), `priced`, `usd` (`[low, high]` or `null`), `why_unpriced`, `prices_as_of`,
  `token_free`, `notes`, `listed` and `max_cost`. A plan-only run sends nothing, so it adds no ledger row.
- **Reading never creates anything (0.1.2):** estimates, `mll doctor` and `mll cost` no longer create `cost/`; only
  `mll cost init` and the ledger writer (after a real request) do. Without the folder `mll doctor` says `not set up
  (run `mll cost init`)`. The ledger is opened read-only for reading (no WAL switch, no table creation, no `-wal`/`-shm`
  files when none exist).
- A run that carries no tokens at all (`mll probe --no-key`, a listing) costs $0 and counts as priced (0.1.1), so
  `--max-cost` never refuses it.
- **Media has no price rule (0.1.3, with core 0.39.0):** a plan that may send images or audio (`mll chat --attach`,
  `--attach-kinds`, `--audio-out`, `mll probe --media`) is unpriced: the line says `media (…): not estimated (no price
  rule)`, the plan document has `priced: false` and `media_unpriced: true`, the shell asks for any public host, and
  `--max-cost` refuses it ("media has no price rule; run without --max-cost to accept").
- **Endpoint reports (0.1.1, with core 0.21.0):** when an earlier probe stored the endpoint's own listed price for the
  model (`deployment.listed_price`), a second line shows it: `cost: endpoint reports: prompt …, completion … <unit>
  (listing, <date of the profile>)`. It is for comparison only: never written to your price table, never used for the
  range, `--max-cost`, the budget or the ledger, and never fetched.
- Not counted: `evaluate --system` and `compare --system` text. Cache writes without their own price
  (`cache_write_per_mtok`) are charged at the input price. A gateway that multiplies token counts is outside any bound computed
  beforehand; the ledger shows the real usage afterwards.

## Limits
- The shell cannot `set max-cost` (session options are core options).
- `-q` does not hide the estimate line (it is the plugin's, shown on a terminal or with `--max-cost`).
- A host-class entry (`host_class: loopback`) prices whatever that server serves, before any model entry.
- `mll cost` groups by provider, key alias and host class; a request outside a guarded command is host class
  `unknown`.
- The ledger keeps every request; there is no pruning yet.
- `MODELLENS_PLUGINS=none` turns the plugin off if it ever stands in the way (a broken estimate never blocks a command
  without `--max-cost`).

## Licence

Apache-2.0, like ModelLens ([LICENSE](LICENSE), [NOTICE](NOTICE)). Copyright 2026 Filip Palian. Developed by Filip Palian with
LLM/AI assistance.
