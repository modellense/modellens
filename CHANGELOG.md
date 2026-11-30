# Changelog

All notable changes to ModelLens (core) are listed here. Plugins keep their own changelogs under `plugins/`.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.44.1] - 2026-11-30
Packaging alignment only (the community edition has always been Apache-2.0).
### Changed
- Packaging aligned with the upstream project: LICENSE and NOTICE texts and `license`/`license-files` metadata as before (the community edition has always been Apache-2.0); no change in behaviour.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.44.0] - 2026-11-30
Your own probe prompts (answers of 2026-11-30: add custom probes, named sets in the home, answers evidence only, a probe wizard first). Released with mll-gui 0.19.0 (prompt sets view, probe wizard, re-probe with prompts) and mll-cost 0.1.6.
### Added
- `mll prompts list|show|new|import|check|remove`: named prompt sets in `$MODELLENS_HOME/prompts/<NAME>.yaml` (0600, never through a symlink): `version: 1`, an optional description, 1–32 probes of `{id, prompt (≤ 4000 characters), max_tokens (1–1024, default 256), note}`, at most 32 KiB in all. A set holding a key shape or a control character is refused, every problem named by its path, never echoing the text. No request, no plan.
- `plugin_api.prompt_set_names` (api 2 addition): names, hashes and probe counts only.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.7] - 2026-11-30
Backlog row F: stored data protected from bad source replies (lite; owner order of 2026-11-30). No plugin version changes.
### Fixed
- `refdata update` and `free update` skip a source whose reply would drop more than half of what it holds (at least 10 stored models or offers), keeping the last good rows with a note ("N of M stored models would go … move refdata.sqlite aside to start again"). Offers a stopped read did not reach count as kept; mll's own creators.yaml and rows only seeded from the shipped snapshot are not checked. (A one-model models.dev reply used to remove every other model.)
- A daily `refdata update` or `free update` with unchanged prices no longer re-saves every matched profile (a history row each): a reference or free link whose only change is its `as_of` date stays as stored until that date has moved 30 days (half of the 60-day staleness limit), so "as of" can lag the source's last update by up to 30 days and a fresh reference is never shown as stale.
- A damaged or locked `refdata.sqlite` or `free.sqlite` no longer drops a profile's reference evidence or free link on its next save or re-apply; an absent file behaves as before.
- The test-only URL overrides (`MODELLENS_FREE_*_URL`, `MODELLENS_RDAP_BOOTSTRAP_URL`, `MODELLENS_REFDATA_MODELSDEV_URL`) refuse whitespace or control characters anywhere (a TAB passed the parser); `MODELLENS_REFDATA_MODELSDEV_URL` now has the free overrides' loopback-only rule (it had no check).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.6] - 2026-11-30
Backlog row E, follow-ups to 0.43.5 (lite; owner order of 2026-11-30). Released with mll-gui 0.18.3; others unchanged.
### Fixed
- `mll probe --targets`: two lines naming one target in two spellings (a trailing `/`, scheme or host case, a written default port, or a known-endpoint NAME and its URL) are refused like exact duplicates, exit 2 naming both lines, before any plan.
- `drift --all|--provider --plan-only` in which no profile can be planned (each an error row, e.g. an unusable stored location) exits 1 with "no profile could be planned" instead of 0 with "no API requests (local model)".
- Looking up a stored endpoint profile reads only the rows whose location can match (the same host, or a location with non-ASCII characters), one at a time, instead of every endpoint row.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.5] - 2026-11-30
Backlog 161–163 and the owner's re-probe request (lite; owner order of 2026-11-30). Released with mll-gui 0.18.2; others unchanged.
### Fixed
- A re-probe of another spelling of the same base updates its profile instead of creating a new one: an endpoint target matches its stored profile by one location key (scheme and host case, the scheme's default port and one trailing `/` ignored; path case and other ports count), so `https://openrouter.ai:443/api` and `https://openrouter.ai/api/` are the profile stored at `https://openrouter.ai/api` (same id, history continues, corrections and provider links kept). The stored spelling stays. Among several stored spellings the newest wins; the others are left for the GUI's Deduplicate.
- `MODELLENS_DEBUG=1` shows the traceback for a "not found" or value error too (the one-line message without it); progress lines say "1 HTTP request".
- A stored location with user info and a bad host or port says at once that it cannot be cleaned (it said the next command would clean it, then that it could not).
### Security
- The shell's history masks a URL's query and fragment to the end of its shell word: an escaped `\"` inside double quotes or a quote inside the word no longer keeps the rest; a quote the mask cut is closed again.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.4] - 2026-11-30
Backlog row B: robustness and messages (lite; owner order of 2026-11-30). Released with mll-cost 0.1.5 (one-line errors, request nouns) and mll-gui 0.18.1 (row C polish, Names: none, URL params masked); others unchanged.
### Fixed
- `mll probe` (one target, `--targets`, `--no-key`) never ends in a traceback: a transport, reply, store or plugin failure is one `Error:` line (scrubbed with the key, escaped, at most 300 characters), exit 1; `--targets` keeps one error row per target. Plan-only, a plugin veto, usage errors (exit 2), "not served" (exit 4) and Ctrl-C (130) are unchanged. `MODELLENS_DEBUG=1` shows the traceback (DEVELOPMENT).
- `version: true` is not version 1: the listing-path overlay is ignored whole with its one warning; `service_probes.yaml`, `endpoints.yaml` (and the user's) and `watchlist.yaml` refuse it.
- Plan lines say "at least 1 HTTP request" (the noun follows the count).
- The probe plan line names the `retry after 0-4` stage, as drift's does (single, multi-target; the keyless line has no chat stage, so no retry).
### Security
- The shell's history file stores each `://` URL with its query and fragment replaced by `?…`/`#…` (the line is written stripped, not dropped, when that was its only secret; a line with another secret is still kept out of the file); the `history` view shows the same, also for a line with an unbalanced quote and for `!` lines.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.3] - 2026-11-30
A URL carrying a credential is refused; stored ones are cleaned (backlog 60). Released with mll-gui 0.18.0 (Map toolbar rows, cluster hover card, zoom to selection, readable names); others unchanged.
### Security
- Providers that need a query (Azure `api-version`, Gemini `?key=`) are refused too; they never worked, since mll appends request paths after the query.
- Start-up cleaning: endpoint profiles already stored with such a location have the user info, query and fragment removed, once, in the profile and its history rows (everything else, including host case and port, as stored; IDs and `updated_at` unchanged). The CLI prints one stderr line, `cleaned N stored endpoint location(s)…`; a locked or read-only catalogue skips the cleaning with one warning and the command goes on. A history row that does not parse is left as it is.
- The cleaning also removes the old bytes from the catalogue file (`secure_delete` for its transaction, then `VACUUM` and a WAL checkpoint); if another program holds the file, a warning says older copies may remain until it is compacted.
- `mll list` and the profile header print an endpoint location without user info, query or fragment, whatever is stored.
- A target stored twice now resolves to its most recently updated profile.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.2] - 2026-11-30
Backlog row A: follow-ups to 0.43.0 and the owner's real OpenRouter run (lite; owner order of 2026-11-30). Released with mll-gui 0.17.1 (Map Collapse all / Expand all, search lights up bubbles and clusters); others unchanged.
### Changed
- `mll drift MODEL_ID --auth-header …` on a profile stored with `auth: none` (a NAME probe) is refused (exit 2, before any plan) instead of being silently ignored; a sweep still applies the option to the other profiles and names the skipped ones in one stderr note.
- A stored `auth: none` profile is drifted with its full plan without a key and stored as usual, also when no key is set (it was listing only, with a note to set a key that would not be sent). Its plan says `credentials: none (auth: none endpoint)` whether or not a key is set.
- Plans of a target that gets no key (`auth: none`) carry the key alias `no-key` in plan-only and real runs; no key-alias salt is created for them.
- `deployment.served_by` is also read from the sampling check's own reply (`provider`, source `endpoint:response.provider`, a claim) when the `/generation` lookup reports nothing or is not run; the lookup's answer wins when there is one. Drift replaces it from each sampling check and never compares it. Side effect: every OpenRouter probe now gets a `served_by` provider link, so `drift --provider NAME` can sweep more profiles than before (and the GUI's provider clusters grow). The claim also feeds `--route-pref same-as-last` and the pin check (pin honoured or not), and is read from any OpenAI-style reply that carries a top-level `provider` string.
- `(N API calls)` after a probe (and in multi-target rows and `--json` `calls`) is every request sent to the endpoint, the keyed `GET /models` and redirect hops included; host-details requests stay on their own line.
- Drift's text plan line names the `retry after 0-4` stage.
- `mll endpoints lookup` no longer plans or fetches the `dns.json` bootstrap when no domain request is sent (the domain records are still fresh, or a `--max-requests` cut leaves none).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.1] - 2026-11-30
One key, one host for drift sweeps (owner, backlog 12; lite). Core only; no plugin version changes. Patch released with `--skip-process` (a reviewer's check of the diff).
### Changed
- **A keyed drift sweep no longer sends `MODELLENS_API_KEY` to several hosts by default.** `mll drift --all` and `--provider NAME` with a key set are refused (exit 2, naming two of the scheme+host+port origins, before any plan or request, also with `--plan-only`) when the swept profiles reach more than one origin; sweep one provider at a time, or pass the new `--same-key-all-hosts` (sweeps only), the rule `probe --targets` has had since 0.35.0. Profiles that get no key (a stored `auth: none`, v0.43.0) do not count, and with no key set nothing is refused.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.43.0] - 2026-11-30
What each reply said, Retry-After, identity parsing fixes and two keyless endpoints. Released with mll-cost 0.1.4 (the `retry after` stage) and mll-gui 0.16.0 (Look up without a plan, catalogue hover on the Map); others unchanged.
### Added
- `deployment.reply_models`: the model id (and a router's top-level `provider`) each chat reply of a probe reported, counted (at most 16 pairs, scrubbed, escaped, cut to 120). `mll show` prints one `replies:` line under the identity block; more than one reported model id in one run adds a `routing` indicator (evidence, not a verdict; a provider difference alone is only shown). No identity field is filled from it, drift neither compares nor replaces it, and `refine --set/--unset` refuses it.
### Changed
- Version from a name: a number followed by `.digits` and a size unit is a size, so `lfm-3-1.7b` and `qwen3-0.6b` give 3 (not 3.1 / 3.0) and `tinyllama-1.1b` none. Stored `identity.version` evidence keeps its old value until a re-probe or re-scan.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.42.1] - 2026-11-29
One read-only plugin_api addition for host details in the GUI (lite). Released with mll-gui 0.15.0; other plugins unchanged.
### Added
- `plugin_api.host_details(location)`: the same document as `mll endpoints show --json` for a URL or a known endpoint name, built by the same code. A URL's host is read as `mll show` reads it (a query or user info still gives the host); None for a local path, a local endpoint, an unknown name or a host never looked up. Never raises; a broken `$MODELLENS_HOME/endpoints.yaml` falls back to the shipped entries.
- `plugin_api.host_stamp`: what `host_details` reads (`hostinfo.sqlite`, its `-wal`/`-journal`, the user's `endpoints.yaml`) as a stamp that changes when any of it does; `os.stat` only. `plugin_api.HOST_REGION_NOTE` is the region note. `PLUGIN_API` stays 2.
### Changed
- `mll endpoints show URL` (and `endpoints lookup URL`) take the listed region from the known endpoint with the same base URL when there is one, else, as before, the first on the same host.
### Notes
- No new request kind; `hostinfo.sqlite` is read only, never created by these reads.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.42.0] - 2026-11-29
Host details for endpoints: DNS, RDAP registration, registry country and a measured region. Core only; plugins unchanged (mll-gui's Advanced view lists the new commands; a host-details view follows as mll-gui 0.15.0).
### Added
- Known endpoint `berget` (`https://api.berget.ai/v1`, OpenAI style, Bearer;; not verified). `mll endpoints` lists 181.
- **Host details for endpoints**: `mll endpoints lookup NAME|URL… | --all [--refresh] [--max-requests N] [--plan-only] [--json]` resolves each host through the system resolver (up to 4 addresses) and asks RDAP over HTTPS, at the registry the IANA bootstrap names, about each public address and the domain. Keyless: no key, base path or model is sent and the endpoint itself is never contacted; private, loopback and local hosts get no RDAP query. Plan stages `rdap bootstrap`, `dns`, `rdap ip`, `rdap domain`, credentials none.
- Only an allow-list is kept, in `$MODELLENS_HOME/hostinfo.sqlite` (0600): network name, CIDR, registry country (the network's, else, as at ARIN, the country of the holder organisation's registration address, marked as such; nothing else of that address is read), the registry that answered, dates and the holder organisation per address; registrar, dates, nameservers and status per domain. Never person names, addresses, e-mails, phones, remarks or notices. Addresses and domains looked up in the last 7 days are not asked again; the bootstrap files are kept 30 days.
- `mll endpoints show NAME|URL [--json]` prints what is kept and the **measured region** (the registry country of the address holder, not where the servers are) beside the listed one; a known listed region that differs says so (evidence, not a verdict). `mll endpoints` gains a `MEASURED` column and `--json` a `measured` field (null until looked up).
- `mll probe` at `--intensity >= 2` on a remote host looks its host up as a last stage `host details` (keyless; plan and plugin records name the RDAP registries, not the endpoint); `mll show` prints one `host:` line. A failed lookup is a note and never changes the probe's exit; no profile evidence changes.
### Notes
- Redirects from an RDAP server are followed only to another base of the same bootstrap file (at most 3, each counted); anything else fails that address. A `--max-requests` cut gives each host's bootstrap, DNS lookup, first address and first domain name a request before the other addresses, and redirect hops last. One request per second per registry host; a 429 ends that registry's part of the run. `mll doctor` names the store.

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
