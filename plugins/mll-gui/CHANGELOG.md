# Changelog (mll-gui)

## [Unreleased]

<!-- DRAFT from upstream mll-gui-v0.56.0: review before release -->
## [0.56.0] - 2026-12-23
### Added
  parent, links to the other profile's Overview (the newest abliterate child by creation time); nothing runs.
- `/api/model/<id>` lineage children carry their `modifier` and `created_at`.
- Modify: a dry run shows "Statistics before" (model, tensors in scope, abliterate's analysed layers and search settings, max_kl_prompt and max_refusal included); after Apply the
  run's statistics (phase times, device, memory, weights by module type, the gate's effect). The Overview shows a
  abliterate's per-prompt share, ceiling and position.

## [0.55.0] - 2026-12-23
- Four skins for the whole app (Bench, Loom, Rounds and Wire) beside the classic view, and a guide and starter to make your own; a skin runs in a sealed frame and only proposes, and mll asks before it first opens someone else's. Requires modellens 0.66.0.

## [0.53.0] - 2026-12-23
- One Settings panel, the same on every view, with room for plugin settings. Requires modellens 0.66.0.

## [0.52.0] - 2026-12-23
- A 3D probe look for New analysis, beside the classic form. Requires modellens 0.66.0.

## [0.51.1] - 2026-12-23
- A different tagline or short quotation under the logo each time. Requires modellens 0.66.0.

## [0.51.0] - 2026-12-22
- Lists sort by their column headers; the probe intensity is a slider. Requires modellens 0.66.0.

## [0.50.0] - 2026-12-22
- Indicators listed in Overview, one click from the map and the list. Requires modellens 0.66.0.

## [0.49.0] - 2026-12-22
- Free and Watchlist: actions stay in the row; a simpler table. Requires modellens 0.66.0.

## [0.48.0] - 2026-12-22
- Host group filter in the Models list and map; small fixes. Requires modellens 0.66.0.

## [0.46.0] - 2026-12-20
- Unreadable models: show a v3 container file's sections (name, size, class). Requires modellens 0.64.0.

## [0.45.0] - 2026-12-19
- Watchlist endpoint rows (what an endpoint lists, not a model).

## [0.44.0] - 2026-12-18
- Star map of shared infrastructure, and Find a path and Focus on the models map.

## [0.43.0] - 2026-12-15
- Input icons for free and anonymous models, public listings named by endpoint, and sub-tabs in New analysis.

## [0.42.0] - 2026-12-15
- Sub-tabs in Endpoints and clearer help.

## [0.41.0] - 2026-12-15
- Help tips, easier navigation in Probe all and Endpoints, and a save offer after a probe.

## [0.40.0] - 2026-12-11
- Follows the check ladder; save probed endpoints to endpoints.yaml; Free and Watchlist load on visit and offer an update when old.

## [0.39.0] - 2026-12-11
- Probe intensity in every form that starts a probe, and a default in Options.

## [0.38.0] - 2026-12-08
- Discover → Unreadable models, and simpler tab names.

## [0.37.0] - 2026-12-08
- Probe all in New analysis, Free and Anonymous sub-tabs, and a world map that follows the country bars.

## [0.36.0] - 2026-12-08
- Import scan with a dry run first, and a Host line on Overview and the Map.

## [0.35.0] - 2026-12-08
- Free and Anonymous in the Special filter and a Free and anonymous tab, input type icons and saved-model counts per endpoint.

## [0.34.2] - 2026-12-07
- With Plan first off, menus, the Map panel and keys run in one press; the Map keys p and h, and a help window that lists every key.

## [0.34.1] - 2026-12-07
- The Map side panel puts Chat right after Evaluate, and Re-probe is called Probe.

## [0.34.0] - 2026-12-07
- When the GUI process stops, the page dims and waits for it to start again, then reloads.

## [0.33.0] - 2026-12-07
- A list of bare URLs plans in New analysis, and a bad line is named in plain words.

## [0.32.0] - 2026-12-07
- Plainer warnings, a ticked warning runs from the same button, and the Models list sorts by date.

## [0.31.0] - 2026-12-07
- Overview and the Map Info tab show who answers and whether the endpoint is open, with a Why list.

## [0.30.1] - 2026-12-06
- The Commands page shows group intros and each command's reads, writes, network use and example.

## [0.30.0] - 2026-12-06
- A world map of the measured countries in the endpoint statistics (Natural Earth outlines, public domain).

## [0.29.0] - 2026-12-06
- A Monitor view with the Proxy and a drift sweep with triage.

## [0.28.1] - 2026-12-06
- The loading indicator is centred in the window and shown on every whole-view wait.

## [0.28.0] - 2026-12-06
- Endpoint and path lines and field evidence in Overview, a public-listing label and a loading indicator.

## [0.27.0] - 2026-12-06
- Fit width for the Map side panel.

## [0.26.1] - 2026-12-05
- The Plan/Run button in every page; Remove… in the model workspace.

## [0.26.0] - 2026-12-05
- One Plan/Run button for every plan, and a Plan first switch.

## [0.25.0] - 2026-12-05
- Models: one view with a Map | List switch.

## [0.24.0] - 2026-12-05
- Discover: Endpoints, Free models and Watchlist in one view.

## [0.23.0] - 2026-12-05
- Header: New analysis, a local-only badge and an Options menu; Advanced is now Commands.

## [0.22.0] - 2026-12-05
- Endpoints statistics as charts.

## [0.21.3] - 2026-12-05
- The automatic keyless check runs only for OpenAI- and Anthropic-style targets.

## [0.21.2] - 2026-12-05
- Chat options follow the model's API style.

## [0.21.1] - 2026-12-05
- Small fixes: keyless check and host-details states.

## [0.21.0] - 2026-12-03
- Endpoints view: statistics, country flags, one search box, Look up new.

## [0.20.4] - 2026-12-03
- Small fixes: host details and keyless check wording.

## [0.20.3] - 2026-12-03
- Bug fixes.

## [0.20.2] - 2026-12-02
- Proxy view: select all sessions at once; sessions listed newest first.

## [0.20.1] - 2026-12-02
- Proxy view: the session selection column is labelled.

## [0.20.0] - 2026-12-01
- Proxy view: sessions, reports and live requests; start, stop and remove from the page. Requires mll-proxy 0.1.4 for the Proxy view.

## [0.19.3] - 2026-12-01
- Small improvements.

## [0.19.2] - 2026-12-01
- Small improvements.

## [0.19.1] - 2026-11-30
- Packaging update.

## [0.19.0] - 2026-11-30
- Prompt sets view, a guided probe set-up and Re-probe with prompts.

## [0.18.3] - 2026-11-30
- Small improvements.

## [0.18.2] - 2026-11-30
- Fixes and small improvements.

## [0.18.1] - 2026-11-30
- Fixes and small improvements.

## [0.18.0] - 2026-11-30
- Map improvements.

## [0.17.1] - 2026-11-30
- Fixes.

## [0.17.0] - 2026-11-30
- New form controls, a folder browser and endpoint cards.

## [0.16.0] - 2026-11-30
- Direct host lookups and map highlights.

## [0.15.0] - 2026-11-29
- Host details in the GUI.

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
