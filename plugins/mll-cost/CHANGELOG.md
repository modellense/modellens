# Changelog (mll-cost)

## [Unreleased]

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.1.7] - 2026-11-30
Packaging alignment only (the community edition has always been Apache-2.0).
### Changed
- Packaging aligned with the upstream project: LICENSE and NOTICE texts and `license`/`license-files` metadata as before (the community edition has always been Apache-2.0); no change in behaviour.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.1.6] - 2026-11-30
The probe's custom prompts stage (core 0.44.0 train).
### Changed
- `custom prompts` is a want-text stage: a thinks-by-default Claude endpoint gets the thinking headroom on it (an older mll-cost under-estimates that stage's output).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.1.5] - 2026-11-30
One-line errors and request nouns (core 0.43.4 train, backlog row B).
### Fixed
- `mll cost` on a corrupt ledger is one line, exit 1 ("the ledger cannot be read (…): move cost/ledger.sqlite aside"); `cost init` and `cost prices` with a symlinked `cost/` folder are one line, exit 1, naming `<home>/cost` and never the link's target (they were tracebacks). `mll doctor` still creates no `cost/` folder.
- The estimate line and the shell's questions print a request range with equal ends once with the right noun: "1 request", "3 requests" (was "1–1 requests"); open ranges stay "N+ requests".

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.1.4] - 2026-11-30
### Changed
- With core 0.43.0: the core's planned `retry after` stage (0-4 chat retries after a 429 with a short Retry-After) is priced in the high bound like any chat request, so `--max-cost` stays closed; the shell's "no price on file" question does not count it, so a default probe is still not asked.

## [0.1.3] - 2026-11-29

First public community release, under the Apache License 2.0. Cost estimates before requests are sent, `--max-cost`, and a usage ledger.
