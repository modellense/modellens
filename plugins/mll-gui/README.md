# <img src="../../assets/brand/mll-mark-light.svg" alt="" width="64" height="64" align="middle"> mll-gui: a local workbench over the ModelLens CLI

`mll gui` serves a page on **127.0.0.1 only** built around one model at a time: the catalogue with its lineage, a
workspace with a tab for each aspect of the selected model, a side-by-side compare, and mll-modify's changes with a dry
run before anything is written. Everything that sends API requests shows its plan first (stages, request counts, where
credentials go, the mll-cost estimate), and nothing is sent until you confirm. The 0.1.0 page, a form for every
command, is still there as **Advanced**. Since 0.12.0 the page opens on the **Map view** (experimental), the catalogue
as a graph, with the workbench one click away. Standard library only: no JavaScript framework, no CDN, no network asset.
0.12.0 requires modellens 0.40.0.

## Install

```
uv sync --extra cost --extra gui   # leaving an extra out removes it
uv run mll gui            # prints the URL; --port N picks the port (0 = a free one), --open opens a browser
```

Ctrl-C stops the server and the running command (its whole process group), exit 130. `mll gui` is refused inside the
interactive shell.

## The workbench (0.2.0)

- **Catalogue pane (left):** search by ID prefix, name, family or location; kind and family filters; the lineage tree
  (children under their parent, "(removed)" when a parent is gone, "…(cycle)" and "…(deeper)" marks, never followed
  past 64 levels). The list is virtual, so thousands of profiles stay responsive. Shift- or ctrl-click a second model
  to compare.
- **Workspace tabs** for the selected model; since 0.12.0 the number keys follow the tabs the model shows (1, 2, 3, …
  without gaps):
  - **Overview**: identity, kind, location, lineage, flags; since 0.12.0 fields are corrected in place (see Map view,
    context menus and corrections).
  - **Evidence**: every field with its confidence (bar and number) and its sources.
  - **History & drift** (endpoints): the history rows and the fields that changed between two of them; a drift run
    goes through Plan → Confirm.
  - **Weights** (files): `inspect` in the analysis slot, large tensor lists in pages.
  - **Evaluations**: stored evaluation runs and their scores.
  - **Modify** (with mll-modify 0.1.5 or later): modifiers with their declared params, dry run → apply, edit search,
    directions, the latest gate.
  - **Chat** (0.8.0; see Chat). The **Actions** tab is gone since 0.12.0: its commands are in the context menus, and
    `#/model/<id>/actions` opens Overview.
- **Compare:** the two models' fields side by side with `≠` marks; for two files `diff`; for a child and its parent the
  latest gate verdict (running a gate is the Plan → Confirm `compare` form).
- **The console** (0.5.0, always at the bottom): plans, refusals, dry runs and job logs as entries with badges, Copy
  command, Stop for the running job and a draggable height; Confirm and run is enabled only while it shows that
  command's current plan. The Advanced command list folds by section and first word; the logo's tooltip names the
  versions.
- **Deep links:** `#/` and `#/map[/<model_id>]` (Map view), `#/work` (workbench), `#/model/<model_id>/<tab>`,
  `#/compare/<a>/<b>`, `#/advanced[/<command>]`. A prefix in a link is
  resolved to the one full ID or refused, never guessed. **Keys:** `/` search, `j`/`k` next and previous model, number keys
  for tabs, `c` compare, `t` theme, `Esc` shows/hides the console (in a field it first leaves the field; `t` also while a Confirm/Apply button is waiting).
  0.6.0: `p` (outside fields) or Cmd-K on macOS / Ctrl-K elsewhere opens the **command palette**: each typed word
  matches the start of a word of a command, view or action; ↑/↓ and Enter (a command only opens its Advanced form,
  nothing is planned or sent), Esc closes; Tab does nothing there and other keys are inert while it is open. `[` (or
  the pane's button) collapses the catalogue, or on Advanced the command list, to a rail; kept per browser.
- **Settings (0.53.0):** the hex bolt at the top right of every view, or `,`. **Look**: theme and skin. **Running**: Plan first and
  the default probe intensity (kept in this browser). **3D probe**: that skin's own options. **Plugins**: one entry per plugin that
  declares settings (needs modellens 0.67.0; kept in `$MODELLENS_HOME/plugin-settings.json`). It also links to Commands, Prompt
  sets and Status. Esc closes it. The **Dark** and **Plan first** switches are in the header too: the same choices, always in step.
- **Skins of the whole app (0.55.0):** Settings → Look → Whole app. **Classic** stays the default; **Bench** shows one model as a
  ring of what is measured, only claimed or unknown, **Loom** compares the whole catalogue, **Rounds** walks the triage list one
  finding at a time, **Wire** shows the proxy's sessions live. Anyone can make a skin: a folder in `$MODELLENS_HOME/skins/`, with a
  guide ([docs/skins.md](docs/skins.md)) and a starter to copy. A skin runs in a sealed frame, reads only what it declares and only
  proposes: the plan and the Run button stay mll's own. mll asks before it first opens someone's skin, and again when its files
  change. `/?skin=classic` always opens the classic view.
- **Skins of New analysis (0.52.0):** Settings → Look picks **Classic** (the form, the default) or **3D
  probe** (Endpoint and Probe all; needs WebGL). Both use the same plan, warnings and run; Run is held for a second in the 3D view.
- **New analysis (0.7.0, `#/new`):** endpoint probe (keyless check → plan → confirm, as Advanced), local `scan`
  (absolute path, not a symlink, not inside the ModelLens home), or a pasted/imported targets list (≤ 60 KiB) →
  `probe --targets` via plan → confirm; one host per key (`--same-key-all-hosts` is refused); URL user info refused;
  the list's private 0600 file is deleted on every exit. **History** tab beside Console (page session only, from
  `/api/status` and the console entries). **Shell** line in the console: a typed `mll` command is parsed, then sent
  through the same routes as Advanced; `!`, shell verbs, `--help`, flow-owned flags and secret options are refused and
  a secret is never echoed or kept. **Monogram badges**: two letters per family or vendor, 8 colours, no images.
  0.7.1: Copy on a list plan copies `--targets=targets.txt` (not the private file); History counts refused shell lines
  as `(refused input)`.
- Laid out for 1280×800; usable at 1024 wide.
- **Advanced labels (0.2.4):** a model argument reads `target MODEL_ID` (optional ones say "(optional)"), other
  arguments their metavar; never the internal parameter name.
- **Pick-lists (0.2.4):** fields whose valid values are known locally offer them, with no request: stored provider
  names (`--provider`, `provider show/link/unlink/rename`), built-in suites (`--suite`), families (`--family`: stored ones
  first, then the signature families), `--route-pref` forms, `show --format` names, `--guardrail-level` and endpoint
  names. Where only listed values are valid it is a drop-down; where a new value is valid (a new label, a path, a URL,
  `KEY=VALUE`) it is a text field with suggestions. Lists refresh after every command. A value that looks like a secret
  or holds the key in use is left out, never masked. Not listed: job IDs.
- **Grouped catalogue (0.3.0):** the catalogue is a tree. "Endpoints" holds one group per base URL (shown without
  `https://`, a default port or a trailing `/`; the host in lower case; user info, query and fragment never shown);
  "Files" holds a folder tree from each file's directory, where a chain of folders with one child each is one node
  (`~/models/qwen/2.5-7b-instruct`) and your home folder shows as `~`. A model without a usable location goes into
  "(other)". Counts are models in the subtree. Lineage nests inside a group as before; a child whose parent sits in
  another group stays in its own with "↖ parent in <group>". An endpoint linked to a provider (`mll provider link`)
  shows the provider's name and kind under its group (or "N providers"). Click a group, or ←/→ (and Enter/Space) while
  the list has focus, to close or open it; `j`/`k` move over the visible rows, so closed groups are skipped; "open all"
  / "close all"; a search opens every group with a match. The "Group" checkbox (on by default) switches back to the
  flat 0.2.4 list. Closed groups are remembered in `localStorage` under `mll-gui.catalogue.closed`; if it cannot be
  read, everything is open.
- **Long cells (0.2.4):** free-text columns (values, notes, sources, earlier/later, A/B) wrap inside a box of at most
  36em × 12em that scrolls (long ones are keyboard-focusable); the other columns keep their width on one line.

## Map view, context menus and corrections (0.12.0, needs modellens 0.40.0)

- **Map view** (experimental; the start view `#/`, `#/map/<model_id>` selects a model; the workbench is at `#/work`): the
  catalogue as a graph of clusters by family, provider, host, kind, vendor or special category, with lineage arrows.
  Bubbles collapse and can be dragged (pins are kept per browser, Unpin in their menu); search, filters (kind, flagged,
  special), a minimap and keys. Labels and badges are text only.
- **Side panel:** docked and resizable; the selected model's actions and its Info, Overview, Evidence, History and Evals
  tabs. With a model selected, `s` runs `mll show` in the console, `d` and `p` (or `r`) put a drift or probe plan there
  (with Plan first off they run at once), Enter opens the workbench. A waiting plan shows as a strip with **Show plan** and **Discard** only: confirming is done
  on the plan's console entry, as everywhere else.
- **After a save** (a correction, a probe, a removal) the map updates in place and keeps its view, pins, collapsed
  bubbles and selection; it is drawn again only when models are added or removed or a model's place in the layout
  changes (its group, special set, parent or filter membership).
- **Context menus** on map nodes, bubbles, the background, a multi-selection and catalogue rows (right click, Shift-F10
  or the menu key; ↑/↓, Enter, Esc): **Show** runs in the console; **Probe**, **Drift** and **Evaluate** put their plan
  in the console with **Confirm and run** / **Discard** at the top of that entry; **Remove** puts its dry run there;
  "Advanced…" opens the form. With Plan first on nothing is sent from a menu; with Plan first off Probe, Drift and
  Evaluate run at once and stop at the plan on a warning or a large plan (Remove always shows its dry run).
- **Map keys** (0.34.2): `p` probes the selected model anywhere on the Map view (elsewhere `p` opens the command palette;
  ⌘K / Ctrl-K opens it on every page); `h` or `?` opens and closes **Map keys and features**, which also closes with Esc
  from anywhere, also after a browser tab switch. The window lists every key, including `i` (the cluster's facts); Esc
  otherwise shows or hides the console.
- **Inline corrections** in Overview: ✎ edits a field (one line only) and saves it as `mll refine MODEL_ID --set
  FIELD=VALUE` through the job slot; ↺ **Revert** runs `--unset FIELD`; "your correction" marks a corrected field; 🔒
  marks a field no correction may change (security and exposure findings, derived fields), with the core's reason;
  **Use this value** stores a conflicting or weaker value as your correction. None of these sends a request. While
  another command runs, the save says so in plain words; save again when it has finished.
- **Conflict wording** in Overview: a red **Conflict** only when a runner-up value is strong (confidence ≥ 0.5 and at
  least half of the field's); a proxy or CDN next to the provider reads **Two layers**; other values sit in a collapsed
  **Also reported, weaker** list.

## Readable names on a zoomed-out map (0.13.0)

When the map is fitted to the screen or zoomed out so far that names are small or hidden, the model or collapsed bubble
under the pointer (or chosen with the arrow keys) shows its full name at a readable size on a plate above it, with the
details tooltip below. Nothing moves: the view, pins, collapsed bubbles and selection stay as they were, and the label
hides while you drag.

## Proxy view (0.20.0, needs mll-proxy 0.1.4)

`#/proxy` (nav item and palette entry "Proxy") appears only when mll-proxy is loaded; without it, or with mll-proxy older
than 0.1.4, the view says why. It reads mll-proxy's store in process through mll-proxy's read accessor (never a new file):

- **Sessions**: id, style, requests, started, ended (or "(open)"), upstream; a session the proxy started here serves is
  marked "running here". **Report**: the `mll proxy report` numbers as tables (requests, tokens and cache-hit share,
  timing, reply models with a "changed" note as evidence, tool calls, loop spans, cost or why it is not priced).
  **Live**: that session's newest requests (at most 500 kept in the page; time, status, path, model → reply model,
  tokens, ms, tool calls with ↻ for a repeat), with Pause and Refresh. Live updates arrive only for a proxy started here
  (a long-poll that wakes on the proxy's own event line); for a proxy started in a terminal, press Refresh.
- **Start**: upstream (a known endpoint name, an https URL, or a loopback http URL), style (required for a URL), port
  (0 = a free one, never the GUI's own) and an optional session name. Preview shows the exact `mll proxy run …` command
  and the warning; Start the proxy runs it in a slot of its own (one proxy at a time; it never blocks a probe or an
  analysis). The page then shows the printed base URL and the line to give the agent (`OPENAI_BASE_URL=…/v1` or
  `ANTHROPIC_BASE_URL=…`); the agent keeps its own key, mll never adds one. Its output is a console entry. **Stop** ends it
  (its sessions get their end time); it also stops when the GUI stops, however the GUI ends (the proxy watches a pipe the
  GUI holds open).
- **Remove**: select sessions (or Remove all…), dry run, type the number of sessions, Remove. The removal names exactly
  the sessions the dry run listed (a session made meanwhile stays); "include open sessions" adds `--force`, but a session
  the proxy running here serves is always kept. In Advanced, `proxy run` and `proxy remove` point to this view.

Nothing leaves the server but counts, times, names and paths: never a key alias, a chain hash or an argument hash; every
stored string is scrubbed (a value that looks like a secret reads "(masked)"), its control characters made visible and cut.
Single-user machine only (as for the GUI itself): while a proxy runs, any local process that can reach its port can send
requests through it with its own key.


## Prompt sets and the guided probe (0.19.0, needs modellens 0.44.0)

- **Prompt sets** (`#/prompts`, in **Settings**, palette "Prompt sets"): your own probe prompts for `mll probe
  --prompts NAME`. The list (name, probes, description, sha256 prefix) comes from `mll prompts list --json`, a set's
  probes from `mll prompts show NAME --json`. The editor has one row per probe (id, prompt, `max_tokens`, note), Add a
  probe / Remove this probe, New set, and the set's running size against the core's 32 KiB limit (the canonical JSON in
  UTF-8); the core's other limits (1-32 probes, prompts ≤ 4000 characters, `max_tokens` 1-1024, notes ≤ 200 characters,
  names `a-z0-9_-`, never 4-12 hex characters) are checked in the page, again by the server and again by the CLI, and a
  problem is shown at its field. **Save** posts the set as JSON; the server writes it to a private 0600 file in the GUI's
  temporary folder, runs `mll prompts import NAME FILE [--replace]` in the run slot (its log in the console) and deletes
  the file when the run ends. Replacing a stored set and **Remove** (`mll prompts remove NAME --yes`) need the set's name
  typed again. A prompt that looks like a secret (a key shape, or the key in use) is never sent back to the page (it is
  shown as hidden) and is not saved.
- **Guided** (New → Endpoint): a step-by-step probe beside the plain form: Target → Credentials (key or `--no-key`, the
  auth header: what is sent where) → Depth (intensity with what each level adds, guardrail level, `--no-tokenizer`) →
  Custom prompts (one stored set or none; a link to Prompt sets to edit) → Review (every choice in words) → Plan. Each
  step says why it matters. The wizard only fills the probe form's values: its Plan is the form's (the keyless check →
  plan → Confirm and run in the console). A set is refused with `--no-key` (custom prompts are keyed chat requests) and
  in New → List (`--targets`).
- **Probe with prompts…** in the Map and catalogue context menus (endpoints) opens Guided at the custom-prompts step
  with the profile's target, model, API style, auth header, guardrail level and last prompt set filled in; nothing is
  sent from the menu.
- In Advanced, `probe --prompts` is a pick-list of the stored sets (`plugin_api.prompt_set_names()`, names only).
- **O3:** the editor writes files in mll's home: Save runs `mll prompts import`, which stores the set under
  `$MODELLENS_HOME/prompts/`, and Remove deletes one there. While the GUI runs, any local process that can reach its port
  can do the same (the accepted single-user risk, see "The local-only model" below).

## Host details (0.15.0, needs modellens 0.42.1)

The **Endpoints** view (`#/endpoints`, header link and palette) lists every known endpoint with its listed region and the
measured one (the registry country of the address holder, not where the servers are), a "differs" badge where they
disagree (evidence, not a verdict), and when it was looked up; filter and sort by column. **Show** opens what
`mll endpoints show` keeps for that endpoint; **Look up** (one endpoint) and **Look up all** run `mll endpoints lookup` at once in
the console (keyless DNS and RDAP to the registries, no credential, no plan; 0.16.0, owner 2026-11-29); the table is
read again when it ends. Local endpoints offer no Look up. 0.17.0: **Cards | Table** (the choice is kept in this
browser; filter and sort apply to both), a detail pane beside the list with the stored DNS/RDAP facts in sections
(addresses, holder, network, registry country, registry, domain, dates) and Look up there, and **Look up a URL or host**:
the button runs `mll endpoints lookup <URL>` in the console and then shows what it kept (`/api/endpoint-host?url=`:
http(s) only, at most 2048 characters, no user info, query or fragment; a loopback or private host is a local server). An endpoint model's Overview has a "Host details" block
and the Map's Info a one-line summary, each with Look up when nothing is stored yet. Reads come from
`$MODELLENS_HOME/hostinfo.sqlite` through the core, read only.

## Start-up splash (0.9.0)

The first time a browser tab opens the page it shows a short animated splash on the brand's ink ground: the lens mark
draws itself and ends on the exact logo, the ModeLLens wordmark resolves from random glyphs, token dots fill under a
status line, and a boot log types bottom-left. It auto-dismisses after about three and a half seconds; any key or click
(or the **Open workbench** button, which takes focus when it appears) skips it at once. While it is shown the
workbench's shortcuts are inert; Ctrl/Cmd combinations and the F-keys still reach the browser.

- **Once per tab:** the rule is kept in `sessionStorage` under one key, `mll-gui.splash`, so a reload shows no splash and
  a new tab shows it again. Blocked or failing storage shows it. Nothing goes to the server, no cookie, nothing on disk.
- **Turn it off:** `mll gui --no-splash` serves the splash's script and stylesheet empty, so the page opens on the
  workbench directly; everything else is unchanged.
- **The line under the name (0.51.1)** changes each time: a tagline or a short quotation with its author. A click on the logo
  shows the next one; none repeats until all were shown.
- **Reduced motion:** under the system's "reduce motion" setting the final frame is shown at once (the whole mark, the
  resolved wordmark, filled dots, "ready", the button focused) and the dismissal is the same.
- **Boot log:** its lines are facts from the page's own `/api/start` reply (the GUI's version, numpy and torch, the loaded
  plugins, whether `MODELLENS_API_KEY` is set), never hard-coded; the Advanced start page shares that one call. A slow,
  failed or odd reply only means fewer lines. The reply's text is cut and control characters are removed before it is
  shown; everything is set as text.
- **Always dark:** the splash keeps the ink ground in both themes; the page under it follows the theme as before.
- **Replay (0.13.0):** click the logo or the ModeLLens name at the top left (or Tab to it and press Enter/Space) to play
  the splash again; any key or click skips it as at start-up. A replay asks the server nothing (it reuses the boot log's
  last reply) and does not change the once-per-tab rule. Under `mll gui --no-splash` the click does nothing.
- The sequence runs on CSS animations only (the script reacts to their events; no timer of its own). If the script fails,
  a CSS deadline hides the overlay after eight seconds.

## Special (0.10.0, needs modellens 0.37.0; 0.11.0 needs 0.38.0)

The **Special** link (`#/special`) opens a view with tabs (three since 0.12.0); the strip is a tab list (←/→ wrap, Home/End jump, a
click, Enter or Space opens the tab, and each tab has its own link).

- **In catalogue** (0.12.0, the default tab, `#/special/catalogue`): the catalogue's models with a special category: a
  free offer (per the listing), chat or media without a key (a known endpoint that takes no key) or a watchlist
  category. Chips filter by category; rows link to the model and to the map. Evidence for a closer
  look, never a verdict; nothing is sent.
- **Free models** (`#/special/free`): the 0.4.0 view, unchanged. The old `#/free` link still works: it is replaced by
  `#/special/free` once (the Special view itself never redirects, so there is no loop).
- **Watchlist** (`#/special/watchlist`): the rows of `mll watchlist --json`, read through the analysis slot (kind
  `watchlist`, no model ID) and kept while no profile in the catalogue changed; **Refresh** runs it again, and while
  another analysis holds the slot the stored list is shown with its age. Filter by category and kind. Each row shows the
  model (a link to its workspace), kind, categories, confidence, date, a **Why** cell with one line per matched rule
  (`category/signal: text [source]`); re-check behaviour with Probe from its context menu (plan → confirm).
  The **Rules** panel renders the rules in force: categories with their signals, tokens and thresholds, the reports
  (publisher, date, URL as text, model ids; URLs are never links) and the overlay's path and state.
- **What it does not claim.** The list is evidence, not a verdict: a name that contains a watched token, a card tag, a
  measured refusal rate, a stored indicator or a forensics label, each with its source and date. Nothing is sent by
  opening it; nothing is written. 0.10.0 read the catalogue only.
- **Listing rows (0.11.0, core 0.38.0).** The ids of the local free store (as of your last `free update`) that match a
  rule: an offer of a stored profile adds its line to that profile's row; any other is a row of kind `listing` (filter
  Kind → listing) with no link, its source, provider and status under the id, and **Probe this** when the offer is
  current: it opens the Advanced probe form with the values the Free tab's "Probe this" uses (plan → confirm; never a
  run). The summary line counts the offers read and those shown with their profile; free tiers change. The cached list
  goes stale (and is read again on opening) when a profile, the free store or the overlay changed.

## Free, Anonymous, saved models and input icons (0.35.0, needs modellens 0.54.0)

Two words are shown and never mixed: **Free** means no cost; **Anonymous** means it works with no credentials at all (no
API key, and no OAuth, Bearer token or other authorization header). Each badge's tooltip says how mll knows (a free
offer per the listing, a free tier row, the gateway's usage field reporting cost 0; an anonymous check that answered on a
date, or the provider's guide with its limits). A model can carry both. Evidence for a closer look; nothing is sent when
a list is shown.

- **Special filter.** The categories come from the core's one rule set (`plugin_api.special_categories`), each model with
  its reason: the option's tooltip names the reasons, a Models list row's tooltip names its own. The filter offers
  **Free** and **Anonymous** (plus the watchlist categories). The core also marks a model
  whose models listing answered without a key; that stays in the data and is not a filter option.
- **Discover → Free and anonymous** (the tab was Free models). Two groups: **Free models** (the **Saved models** first: the saved models the core puts in
  the free category, each a link to its workspace and On the map; then the offers, with a saved model an offer links
  named under that offer, never twice) and **Anonymous models** (the core's list, the free offers that are also
  anonymous, and the saved Anonymous models). An offer's **Anonymous** cell shows the anonymous check's result in its
  tooltip; a refused check is a dash (its tooltip text is also its accessible label, so screen readers read it). A model
  that is both shows **Free · Anonymous**, in that order; **Where** is the full base URL. With no offers stored the tab says
  "No offers stored yet. Run Update." The Map legend names **Anonymous** once; a model's hover line says whether chat or
  a media input answered.
- **Discover → Endpoints.** Each endpoint row and card shows **N saved** (saved profiles at that endpoint, counted by the
  core's `location_key`); a click opens the Models list filtered to them (a note above the list with **Show all**).
  Endpoints you probed that no endpoints.yaml names are listed under **Saved endpoints**, each with the same button.
  Since 0.42.0 the view has the sub-tabs All endpoints, Statistics and map, and Saved endpoints.
- **New analysis (0.43.0)** has the sub-tabs Endpoint, Local model, List, Probe all and Import scan, each with its own link.
- **Public listings (0.43.0)** are named by their address, such as "public listing (api.llm7.io)"; hover for the full URL.
- **Map and Statistics (0.44.0).** Statistics shows shared infrastructure as a star map; the models map has **Path**
  (the shortest connection between two models) and **Whole map | Focus** (key `o`).
- **Host groups (0.48.0, needs modellens 0.66.0).** The **Host group** select of the Models list and the map filters by the kind
  of host: Labs, Cloud platforms, Inference hosts, Routers, More than one group, Not classified, Local. The map can also
  cluster by it. A sorting aid from the core's `host_groups.yaml`, not a measurement; place a host yourself in
  `$MODELLENS_HOME/host_groups.yaml` (same format).
- **Actions in the row (0.49.0).** In Free and Watchlist, **Check** plans in the row: a line under it says how many requests it
  sends, which credentials it uses and what it costs, and the same button becomes **Run: 1 request**. The result stays in the
  row; the console keeps the log. **Probe…**, On the map and the `mll free show` command are in the row's **⋯** menu. **Update
  listings** above the list is the one update button. Offers that are no longer free are listed in grey; the count above the
  table hides or shows them.
- **Indicators in words (0.50.0).** Overview lists a model's indicators near the top: kind, text, confidence, source and date
  (evidence, not a verdict). **indicators** in the Map's side panel and the chip beside a model's name in the List open that list.
- **Sort by column (0.51.0).** The lists sort by their column headers: one press sorts, a second reverses, a third restores the
  view's own order. Rows without a value stay last. The choice lasts until the page is reloaded; the Models list keeps its
  tree and its Sort select.
- **Probe intensity (0.51.0).** `--intensity` is a slider, 0-9, in every form that starts a probe and in Settings → Running.
- **Watchlist.** The "profiles with no match" count is a button: the Models list without the listed profiles.
- **Input icons.** What a model takes as input (`plugin_api.profile_inputs`: text, image, audio, video, PDF, from
  models.dev, measured by `probe --media`, or a chat that answered) as small glyphs of our own in Models list rows, the
  Map side panel's Info tab (with a one-line legend under it), Overview and the Free tab's saved rows. Each is an image
  with a label and tooltip such as "Input: image (models.dev)"; a measured "no" is struck through ("Input: no audio
  (measured)"). Since 0.43.0 free offers carry them too, as the
  reference data lists the model; "-" = not known.
- `drift --no-chat-check` is refused in Commands (it goes only with `--every`, which runs in a terminal).

## When the GUI process stops
If the `mll gui` process stops (Ctrl-C, a kill), the page is covered by a dimmed, blurred screen: "The ModelLens GUI process has
stopped. Waiting for it to start again…". The page underneath takes no clicks, keys or focus. It checks `GET /api/ping` every
2, 2, 4, 6 and 10 s (each check waits at most 5 s).
- Start it again on the same address: `mll gui --port <port>` (the screen names the port). Right after a stop macOS may refuse
  that port as in use for about 30 s; the page keeps waiting.
- The same server back: the screen goes and the view is read again (text typed into a form can be lost).
- A new server: the page reloads on the same view. A reply of another shape on that port never counts as back.

## Theme

**Settings → Look** has one **Dark theme** switch (a button with `role="switch"`; click, Space or Enter toggles it; `t` too). With no
stored choice the page follows the system's light or dark setting live, and the switch shows the theme in effect.
Toggling stores light or dark and applies it at once; from then on the system setting no longer changes it. To follow
the system again, clear the site's storage (0.2.3's Auto was "no stored choice" and stays that).

- The choice is kept in the browser's `localStorage` under one key, `mll-gui.theme` (`light` or `dark`; Auto is no
  key = follow the system). Nothing goes to the server, no cookie, nothing on disk. A blocked or odd stored value means
  no choice.
- The browser keeps it per origin, and `mll gui` takes a free port on each run, so a new run follows the system again. Start it
  with `mll gui --port N` to keep the choice across runs. `localhost:N` and `127.0.0.1:N` are separate origins and keep
  separate choices.
- Two tabs of the same origin: a change in one is applied in the other (the last change wins).
- The colours use CSS `light-dark()`. Browsers without it (before Chrome 123, Firefox 120, Safari 17.5) show the page
  in the browser's default colours (readable, without the palette).

## Reading never writes

Catalogue views come from the `gui` command's own store, read in-process under one lock, through GETs under `/api/`
with the same-site checks below: `/api/catalogue`, `/api/model/<model_id>` and its `/evidence`, `/history`, `/evals`,
`/jobs`, `/gates`, `/modifiers`, `/api/evals/<eval_id>`, `/api/modjobs/<job_id>`, `/api/modify/status` and
`/api/resolve?prefix=`. IDs must be exactly 12 lowercase hex characters. Results are cached until the model's
`updated_at` changes.

`inspect`, `diff`, `modifiers` and `drift --history` run as `mll` subprocesses in an **analysis slot** next to the job
slot: one at a time (a second start is refused, naming what runs), started only by POST from fixed argument templates,
stopped after 300 s (the whole process group), output through a private file capped at 64 MiB, results cached (16
entries, 128 MiB) and shown "as of" with Re-run. A running job does not block reading. Like any `mll` command these
subprocesses do mll's start-up housekeeping.

## Modify, edit search and directions: dry run, then confirm

Nothing is written by mll-modify until you have seen what will be written and where:

- **Modify:** the dry run (`mll modify … --params <JSON> --json`) shows the plan, the output folder and a digest. Apply
  sends only a one-time token (15 minutes). The GUI refuses if the model changed or was removed, and mll-modify itself,
  in the process that applies, recomputes the digest (`--expect-plan-sha256`) and refuses before any job exists if
  anything differs: the model, the params, the plan, or what a file named by the params holds (files by SHA-256,
  folders by their listing of names, sizes and times).
- **Edit search:** the search runs and shows its report; Apply runs it again with `--apply --expect-chosen`, so only the
  program you saw chosen is written (the budget is spent again).
- **Directions:** the dry run (no subprocess) shows the output folder and file names; Confirm writes them. Directions
  reads its prompt files at Confirm: the paths are checked again then, and the contents used are those on disk at that
  moment (it writes analysis files and evidence, never a model).
- Params are decoded exactly as mll-modify decodes them and checked against each modifier's declared params; local file
  params must be absolute paths to regular, readable files that are not symlinks themselves (64 MiB for prompt and
  candidate files). A params value that would send data and the key to a remote API (`backend`, `base_url`, `api_key`,
  `endpoint`, … at any depth, quoted or escaped) is refused, and any modify Apply on an endpoint profile stays
  terminal-only.
- When mll-modify refuses or a run fails, the panel shows its reason (exit and last `Error:` line).
- Advanced refuses `modify --apply`, `edit-search --apply` and `directions` ("use the Modify tab"), so the tokens cannot
  be bypassed; modify dry runs and edit search without `--apply` still run there.

**Needs mll-modify 0.1.5.** The GUI checks for its read accessor (`read_api`), not the version string. Without it, or
without mll-modify, the Modify tab, gates and modifier lists say so and the rest of the workbench works.

## Plan, then confirm

For probe, drift, evaluate and plugin commands that send requests, **Plan** runs the command
with `--plan-only --json` (nothing is sent) and shows the document; the server keeps the exact arguments under a
one-time token (15 minutes, the newest 16). **Confirm** sends only that token: the server plans again and refuses
("the plan changed; review it again") if the command, a target's provider, model, host class, credentials (origin and
header) or stage counts differ, then runs the stored arguments. A hand-typed model-ID prefix is replaced by the full ID
before it is stored. A plugin's refusal (e.g. `--max-cost`) is shown with its reason and no Confirm. `drift` with
**History** ticked sends no request: it runs at once (only `--history`, `--limit`, `--json`, `-v`/`-q`; anything else
is refused). A plan built by a plugin itself shows credentials "unknown", and on a public host that needs the
unknown-host tick.

In 0.34.2 the context menus, the Map side panel, the Map keys and the multi-select follow the switch too: with Plan first
off they run Probe, Drift and Evaluate in one press (a probe runs its keyless check first) and stop at the plan on the same
warnings and limits; lines typed in the shell bar always stop at their plan.

Ticking (0.32.0): once every warning is ticked, the same button runs. With Plan first off it reads **Run now** (it plans
again with your ticks and runs; a new warning or a warning whose text changed stops it again). With Plan first on it reads
**Show plan**, then **Run: N requests**, and runs the plan you saw (a different plan stops). A tick is bound to the
warning's text, never only to its code; one warning reads singular ("Tick the warning to run").

## Chat (0.8.0, needs modellens 0.36.0)

The model workspace's **Chat** tab (the last tab key, `#/model/<id>/chat`; endpoint profiles that answered a chat request
during `mll probe`, and local Hugging Face model folders) talks to the selected model through `mll chat`:
* **Plan** runs `mll chat ID --plan-only --json` with the settings (system prompt, max tokens, temperature, max
  requests) and shows the worst case for the whole session in the console (every request at the core's input ceiling).
  **Confirm** (enabled only while the console shows that plan) plans again, refuses if anything changed, and opens a
  **server-side session**: its id is returned only in the confirm reply, kept in the page's memory and accepted only in
  POST bodies (never in a URL or a GET reply). The settings are locked while it is open; Stop, change them, plan again.
* **Before every message** the server re-reads the profile and compares location, model, style, auth header, route
  preference, credential origin and key with the confirmed ones; any difference ends the session with nothing run.
  A session ends when its requests are used (a failed turn counts its worst case, 4), after 15 minutes idle or 60
  minutes in all, on Stop, on a new session, or when the GUI stops. One session at a time.
* **Each message** is written to a 0600 file in the GUI's private folder and runs `mll chat ID --message-file F
  --history S --json --max-requests <left>` in the job slot (one at a time); the text is never on a command line, and
  the system prompt travels in the session file S. The core writes its usual raw transcript to
  `$MODELLENS_HOME/chat/` with the session's id. Advanced, the palette, `/api/run` and `/api/plan` refuse `chat`.
* **Layout (0.12.0):** the conversation on the left, the options (system prompt, max tokens, temperature, max requests)
  in a rail beside it; Shift+Enter sends, Enter starts a new line; each model's transcript is kept in the page's memory
  while the page is open.
* **Residual risk (an extension of owner O3):** while a session is open, a local process that obtains its id can send
  prompts with the GUI's key until the session ends (printed at start-up and on the start page).

## Forms: switches, sliders and the folder browser (0.17.0)

Boolean options are switches (Space or Enter toggles one; off = the option is not sent). Numbers with both bounds in the
command tree are sliders with the value beside them, a box for an exact value (it wins when not empty) and ↺, which
returns the field to "(default)": a slider you never moved sends nothing. `--host-interval` slides over 0–10 s in 0.5 s
steps (the box takes any value the command allows). Drift's `--parallel` and `--host-interval` show only with `--all` or
`--provider`. **New → List** offers probe's `--parallel` (1–32) and `--host-interval` the same way.

`scan`'s path and every `MODEL_ID|PATH` argument have **Browse…**: a pane listing one folder at a time through
`GET /api/fs` (folders first, then files with their sizes; hidden entries with a switch; at most 2000 shown and 20 000
read per folder; a folder that does not answer in 3 s is reported, never waited for). Entering a folder, picking a file or
"Use this folder" fills the field; a link is resolved first. mll's home folder, the open catalogue and its sidecar files
(by file identity, not by name), names that would print a secret and unreadable entries are greyed and cannot be chosen;
anything else is refused with one wording ("not a folder this browser lists"). No file is opened, nothing is written.
macOS may ask once whether the terminal may read Desktop, Documents or Downloads.

## The keyless check before a keyed probe

With "keyless check first" ticked (the default), the probe form first runs `mll probe <target> --no-key` (its plan is
shown first: credentials none) and shows what the endpoint said without a key: `deployment.auth`, keyless signatures,
whether the listing is public and lists the model, listing metadata, the matching known endpoint. Then each of these
warnings needs its own tick before the keyed probe can be planned (the server enforces the ticks). The page shows each
warning's text only; the codes below are internal ids (0.32.0):

- **W1** no key needed (public listing, or a known endpoint with `auth: none`) while `MODELLENS_API_KEY` is set;
- **W2** the service answering is not the endpoint you chose (or not the URL host's provider): "your key would go to …";
- **W3** unknown host: not a known endpoint and a public host ("ModelLens does not know this host. Your API key will be
  sent to …. Continue only if you trust it."), required whether or not the check is ticked;
- **W4** the keyless check failed (or wrote no fresh profile);
- **W5** the auth scheme the keyless reply names differs from the header the plan would send.

Changing the target, style or model after the check (or an `endpoints.yaml` edit that moves a name to another base URL)
invalidates it: run the check again. Displayed locations are cleaned to `scheme://host:port/path`.

## Removal

Removal is always a dry run first (`mll remove … --dry-run --json`): IDs, kind, family, name, location and counts. The
confirm runs exactly the full IDs that dry run resolved (`--yes --json`), with `--force` only if its tick was set at the
dry run. When the set is the whole catalogue, the number of profiles must be typed.

## Advanced: what it runs

Each command is an `mll …` subprocess of the same interpreter, built from the CLI's own command tree
(`plugin_api.command_tree()`), so plugins' commands appear in their own groups as in `mll --help`. Option values are
passed as single `--opt=value` items and positionals after `--`, so no value can become an option; NUL, CR and LF,
values over 4096 characters and more than 64 values are refused. `serve`, `shell`, `gui`, hidden commands and any
command that takes a secret are not run ("takes a secret: use the terminal"). The key is never on a command line: the
child inherits `MODELLENS_API_KEY` from the environment `mll gui` was started with, and the catalogue it was started on
(`MODELLENS_DB`). The child's stdin is `/dev/null` (consent comes only from the GUI's own flows); output is read line by
line, each line scrubbed with the key before it is kept (the newest 2 MiB), and the exact command line is shown for
copying (URL user info masked). One command runs at a time; Stop sends SIGINT, then SIGTERM, then SIGKILL to its group.
A value that names a secret (`api_key=…`, `token=…`, `secret=…`, `password=…`, `passwd=…`, `passphrase=…`, `*_key=…`,
or such a key in a JSON object) is refused too ("use the terminal"). From 0.2.0 Advanced refuses mll-modify's `modify --apply`, `edit-search --apply` and `directions` ("use the
Modify tab"); before, `modify --apply` was refused only when it would send data and the key to a remote API. The GET routes that start a subprocess (start page, endpoint and pack lists) run one at a time each (a second
concurrent one gets 429).

From 0.2.1 the GUI never writes files through `show`: core 0.24.0's `show -o FILE` and `--overwrite` are not offered in
Advanced, and `/api/run` with either is refused (403, "writing files from the GUI is not offered; use the terminal").
`show --format` (for example `json`, or `cyclonedx` with the mll-cyclonedx plugin) still runs, and its output is shown
in the page like any run, scrubbed line by line.

## The local-only model, and why Host and Origin are checked

There is no login. The server binds the literal address `127.0.0.1` (there is no host option) and never shares a port
with a wildcard listener. Every request must name `Host: 127.0.0.1:<port>` or `localhost:<port>` exactly, which stops
DNS-rebinding pages from reaching it; every POST must carry the page's own `Origin` (no Referer fallback) and the media
type `application/json`, which a cross-site form cannot send without a preflight; every `/api/` GET refuses a foreign or
`null` `Origin` and a `Sec-Fetch-Site` other than `same-origin` or `none` (static files stay reachable); bodies are
capped at 64 KiB; commands run only by POST. Every response carries `Content-Security-Policy: default-src 'self'; frame-ancestors 'none';
base-uri 'none'; form-action 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
`X-Frame-Options: DENY` and `Cache-Control: no-store`. The page builds everything with `textContent`; JSON replies
escape `<`, `>` and `&`; control characters in API text are shown as visible escapes. Nothing received is logged or
written to disk by the GUI itself.

These checks stop browsers, not other programs on the same machine. **Accepted risk (owner decision O3):
single-user machine only: while it runs, any local process that can reach 127.0.0.1:<port> can use this GUI and the
key it was started with; while a chat session is open, a process that obtains its id can send prompts with that key
until the session ends (0.8.0).** The same sentence is printed at start-up and shown on the start page. 0.17.0: through `GET /api/fs` such a process can also list the folders the user's account can read (names,
kinds and file sizes; never contents, never inside mll's home); the start page says so too (an O3 extension).

## Licence

Apache-2.0, like ModelLens ([LICENSE](LICENSE), [NOTICE](NOTICE)). Copyright 2026 Filip Palian. Developed by Filip Palian with
LLM/AI assistance.

Two third-party font families ship with the plugin from 0.9.0 and are served to the local page only (no font is fetched
from the network): **Space Grotesk** 2.0.0 (regular and bold; Copyright 2020 The Space Grotesk Project Authors,
https://github.com/floriankarsten/space-grotesk) and **JetBrains Mono** 2.304 (regular and semi-bold; Copyright 2020 The
JetBrains Mono Project Authors, https://github.com/JetBrains/JetBrainsMono), both under the SIL Open Font License 1.1
with no Reserved Font Name. The upstream woff2 files are unmodified (`mll_gui/static/`); their OFL texts are in
`mll_gui/licences/` and the repository's `THIRD_PARTY_NOTICES` lists each file's SHA-256 and source.
