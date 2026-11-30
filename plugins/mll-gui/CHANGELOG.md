# Changelog (mll-gui)

## [Unreleased]

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.19.1] - 2026-11-30
Packaging alignment only (the community edition has always been Apache-2.0).
### Changed
- Packaging aligned with the upstream project: LICENSE and NOTICE texts and `license`/`license-files` metadata as before (the community edition has always been Apache-2.0); no change in behaviour.
- The start-up splash corner says "Apache-2.0 · local only".

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.19.0] - 2026-11-30
0.19.0: prompt sets and the guided probe (core 0.44.0 train;, contract v0.44.0, full). Requires modellens 0.44.0.
### Added
- **Prompt sets** view (`#/prompts`, nav "Prompts", palette "Prompt sets"): the list from `mll prompts list --json` and a set's
  probes from `mll prompts show NAME --json` (captures, `GET /api/prompts`, `GET /api/prompts/set?name=`); an editor (id, prompt,
  `max_tokens`, note; add/remove a row; New) with the running size against `MAX_SET_BYTES` (32 KiB) and the core's limits checked
  per field. Save = `POST /api/prompts/save {name, doc, replace, typed}`: checked again server-side (over 32 KiB = 413, below the
  64 KiB body cap), written as JSON to a 0600 file in the runner's private folder, `mll prompts import NAME FILE [--replace]` in the
  run slot, the file deleted when the run ends; the CLI's `Error: <path>: <problem>` lines come back per field. Remove = `POST
  /api/prompts/remove {name, typed}` → `mll prompts remove NAME --yes`. A replacing save and Remove need the typed set name.
- **Guided** probe in New → Endpoint (`static/wizard.js`): Target → Credentials → Depth → Custom prompts → Review → Plan, each step
  with an explanation and a "why it matters" line; it fills only the probe form's values and plans through the form's own keyless
  check → plan → confirm path.
- **Re-probe with prompts…** in the Map and catalogue context menus (endpoint profiles): Guided at the prompt step, filled from the
  stored profile.
- `probe --prompts` is a strict pick-list with list source `prompt_sets` (`plugin_api.prompt_set_names`; [] on an older core);
  refused in New's list mode (`--targets`).
### Security
- A prompt that `scrub` (with the key in use) would change is never returned to the page and is refused at Save; validation errors
  name the field and the problem, never the value. README: the O3 note for the editor (it writes files in mll's home through
  `mll prompts import`).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.18.3] - 2026-11-30
Removal dry run shows each profile's detail (core 0.43.6 train;, lite). Requires modellens 0.42.1.
### Added
- The removal dry run's table (Deduplicate, Remove) has a `fields` column: distinct evidence fields, the measure Deduplicate keeps by.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.18.2] - 2026-11-30
Deduplicate keeps the richest member, page locations without a default port, start-up line without a release tag, masking and test gaps (core 0.43.5 train;, lite). Requires modellens 0.42.1.
### Changed
- Deduplicate keeps the member with the most detail (distinct evidence fields, corrections included), then the newest by creation; the Duplicates rows show each member's field count ("kept (most detail, 18 fields)"). It kept the newest even when an older member held far more.
- The start-up line and start page no longer end with a release tag ("(0.8.0)").
### Fixed
- Locations on the page (catalogue, actions, Copy command) no longer gain the scheme's default port (`:443`), so a re-probe or a copied command uses the stored base.
- Command lines mask a URL's query and fragment to the end of its shell word (a quote inside a shell-quoted argument kept its tail).
- Tests for the Map's sticky `i` summary, the splash's height classes and a lineage hold in the catalogue's duplicates (backlog 164).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.18.1] - 2026-11-30
Backlog row C polish, Map Names: none, URL queries and fragments masked in every command line (core 0.43.4 train;, lite). Requires modellens 0.42.1.
### Added
- Backlog row C (lite): the folder browser never offers, and `scan` never takes, a folder that contains mll's own home (`~`, `/`); catalogue duplicates hold a member a child names through either lineage field (a merged adapter's base), and files group by location and model hint; the Endpoints URL box reads and caches one normalised URL; an empty `?path=` is refused; the Map's `i` summary stays until the selection changes or Esc; a long lifted name is kept inside the map; the chat rail's Files group is named for screen readers and "↓ Latest" no longer covers the composer's notes; the start-up splash's boot log shrinks under 720 px of height and is left out under 600 px.
- **Names: none** on the Map: the Names button now cycles fit → all → none; none draws no cluster or bubble names (hovering still lifts a name, and the hover card names its cluster). The choice is kept in `mll-gui.map.names`.
### Security
- With core 0.43.4: every command line the GUI holds (plans, job records, History, the console, Copy) and the shell's recall line mask a URL's query and fragment (`?…`, `#…`) as well as its user info (`jobs.mask_userinfo`).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.18.0] - 2026-11-30
Map: toolbar in two rows, an animated cluster hover card, zoom towards the selection, cluster names readable at any zoom (lite). Requires modellens 0.42.1.
### Added
- **Map toolbar in two rows**: search and filters (Cluster, within, Kind, Lineage, Badges only, Special only) on the first; Collapse all, Expand all, −, +, Fit, Re-layout, Names, ? and the stats on the second.
- **Cluster hover card**: resting the pointer on a cluster's ring, its name or a collapsed bubble for 1.2 s draws a line from the pointer towards the freest part of the map and a card at its end (name and path, models with files/endpoints, top families, providers and hosts, models with badges). The dwell is a CSS animation's end (no timers); leaving, a click, panning, zooming or Esc hides it. `i` writes the selected model's cluster facts to the hint line (screen readers). Animated (owner): a pulse at the pointer, the line draws out, the card grows from the line's end and its lines slide in; none of it with reduced motion.
- **Zoom towards the selection**: with a model selected, +/− (buttons, keys, menu) zoom about it and keep it inside the view; ⌘-scroll still zooms at the pointer.
- **Cluster names readable at any zoom**: names keep at least 12 px (sub-clusters and bubbles 11 px) on screen; overlapping ones are hidden, bigger clusters first ("N names hidden"); **Names: fit | all** (kept in `mll-gui.map.names`) shows every name.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.17.1] - 2026-11-30
Map: collapse or expand every bubble at once; search lights up bubbles and clusters (lite). Requires modellens 0.42.1.
### Added
- **Collapse all / Expand all on the Map**: two toolbar buttons; Collapse all turns every cluster into one bubble, Shift-click collapses only the sub-bubbles inside each cluster; Expand all opens everything. Stored like a single bubble's collapse (per grouping), Re-layout unchanged.
- **Search lights up bubbles and clusters**: a cluster whose name matches, or that holds a matching model (inside a collapsed bubble too), is outlined in the accent colour with its label; unmatched bubbles, rings and labels dim like unmatched nodes.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.17.0] - 2026-11-30
Form redesign, folder browser, Endpoints cards + detail pane, catalogue duplicates. Requires modellens 0.42.1.
### Added
- **Folder browser**: Browse… beside `scan`'s path (New → Local model, Advanced) and every `MODEL_ID|PATH` argument. `GET /api/fs?path=` lists one folder's direct entries (folders first, file sizes, hidden entries with a switch); in process, a 3 s worker deadline, one listing at a time (429), ≤ 2000 shown / 20 000 read; one refusal wording; mll's home (by file identity, also for scan's own check now), the open DB and its sidecars greyed; names `scrub` changes masked and not choosable; links resolved first. An O3 extension (README, start page).
- **Endpoints Cards | Table** (kept in `localStorage` `mll-gui.endpoints.view`, Cards by default; filter and sort shared), a detail pane with the stored DNS/RDAP facts in sections and Look up, and **Look up a URL or host** (`endpoints lookup <URL>` in the console, then `GET /api/endpoint-host?url=`: http(s), ≤ 2048, no user info/query/fragment/secret, loopback or private = local server).
- **Catalogue duplicates**: same kind and target from stored values (endpoint base URL normalised: scheme, IDNA host, default port, one trailing `/`; same model hint; files: same stored location); the newest by creation is kept, members with children are held. A "duplicates: N sets" chip filters the list to the sets; **Deduplicate** (all, or one set from its menu) opens the existing removal dry run, which now lists each profile's user corrections next to its history, evals and jobs.
### Changed
- **The keyless check runs by itself**: one Plan click runs `/api/keyless`, waits for it, then plans with its token; skipped with `--no-key`, with no key set and for a list; a line under Plan names the host. The "keyless check first" tick and the Keyless check button are gone (New and Advanced).
- **Switches and sliders**: every boolean option is a switch (`role="switch"`, Space/Enter; page keys do nothing while one has focus); numbers with both bounds are sliders with an exact-value box and ↺ (untouched = not sent); `--host-interval` 0–10 s in 0.5 s steps; New → List gets probe's `--parallel`/`--host-interval` bounds from the command tree; drift's sweep-only options show only with `--all`/`--provider`.

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.16.0] - 2026-11-30
Look up without a plan, host details refreshed after it, catalogue hover on the Map (lite). Requires modellens 0.42.1.
### Changed
- **Look up runs at once**: `endpoints lookup` (keyless DNS + RDAP, no credential) is a run command in the GUI (`introspect.DIRECT_RUN`), not plan → confirm. Look up and Look up all in the Endpoints view, the Overview block and the Map Info line run it in the console without leaving the view; the Endpoints table is read again when it ends. `/api/plan` answers 409 for it; `--plan-only` stays flow-owned.
- **Catalogue hover on the Map**: while the Map is the active view, the model row under the pointer in the catalogue highlights its node (neighbourhood lit, the rest dimmed, name lifted) and enlarges it (shape, halo and monogram ×1.6; a model inside a collapsed bubble enlarges the bubble ×1.2); leaving the list clears it. `M.map.catHover(id)`; CSS only, nodes never moved or re-ordered.
- The Map Info host line and the Overview "Host details" block read the host again when a Look up started from them ends (they stayed "host not looked up" until reselected).

<!-- DRAFT from upstream v0.44.1: review before release -->
## [0.15.0] - 2026-11-29
Host details in the workbench (lite). Requires modellens 0.42.1.
### Added
- **Host details** in an endpoint's Overview tab: addresses (class), holder, network, registry country with its source, registry, domain registrar, dates and nameservers, each with its date; the measured region with its note (the registry country of the address holder, not where the servers are) and whether it differs from the listed region (evidence, not a verdict). Not looked up yet: one line and a **Look up** button.
- The Map panel's Info shows one host line (`<countries> · <holder> · <date>` with the note, or "host not looked up" with Look up).
- **Endpoints view** (`#/endpoints`, header link and palette): name, location, style, listed region, measured region (a "differs" badge), looked-up date; filter, sort by column, 500 rows shown at most. Per row **Show** (the host block) and **Look up**; **Look up all** in the toolbar. Local endpoints show "local server" and offer no Look up.
- Look up opens `mll endpoints lookup` (a name, the model's URL or `--all`) as a form that goes through Plan → Confirm (on the Map: in the console); nothing is sent from a button.
- Read routes `GET /api/model/<model_id>/host` and `GET /api/endpoint-host?name=<name>` (a plain endpoint name only), in process, no subprocess, cached until the profile, `hostinfo.sqlite` or the user's `endpoints.yaml` changes (never while a lookup runs). `/api/reads/endpoints` rows add `measured` and `local`.

## [0.14.0] - 2026-11-29
Images and audio in the Chat tab. Requires modellens 0.41.1.
### Added
- **Files in the Chat tab**: declare "Files: images / audio" in the options rail; once the session is open, attach up to 4 files of 4 MiB each. Each shows as a chip with its name, kind, size and SHA-256 prefix; ✕ removes it. Files leave unmodified (image metadata such as EXIF included); no preview.
- **Spoken replies**: "Spoken replies" (with an optional voice) asks for audio. Each audio reply plays in the page and has a Save link; its line gives size and SHA-256.
- The declared kinds, spoken replies, voice and max input bytes are part of the plan you confirm, and every send repeats them. A media plan shows "no estimate: media is not priced".
- `POST /api/chat/attach` and `/api/chat/detach` (only inside an open session; the server checks the file by its first bytes and picks its name). `GET /api/chat/audio/<token>` serves an audio reply whole or by one byte range.
### Changed
- Before any run, the server sizes the turn as the core will (files as base64, the text, the conversation so far). A turn over the session's max input bytes is refused: nothing is run or charged, and the files stay attached.
- A turn the provider answered counts as answered even when saving its audio failed (the note is shown with the reply).
- Each session now has its own private folder (session file, pending files, audio replies), removed whole when the session ends. Links and media sources in the page accept only internal routes and the audio route.

## [0.13.0] - 2026-11-29

First public community release, under the Apache License 2.0. `mll gui`: a local web workbench on 127.0.0.1 that shows every plan before it sends.
