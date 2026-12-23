# Make a skin for mll-gui

A skin replaces the whole work area of mll-gui: layout, colours, controls, how you move through the work. The usual view
(Classic) stays the default; people pick a skin from the settings menu. Bench, Loom, Rounds and the other built-in ones are made exactly
this way, so any of them is an example to read (`mll_gui/skins/<name>/`).

## Start

1. Copy the starter into your skins folder, `~/.modellens/skins` (or `skins` in `$MODELLENS_HOME`). The folder's name is your
   skin's ID: 2 to 31 of `a-z`, `0-9` and `-`.

       mkdir -p ~/.modellens/skins
       cp -r plugins/mll-gui/mll_gui/skins/_starter ~/.modellens/skins/my-skin

2. Put the same ID in its `skin.json`.
3. Open mll-gui and choose the skin. mll asks once, because a skin is someone's program, and again whenever its files change.
4. Edit, then reload the page.

If a skin breaks, mll goes back to Classic and says why. `http://127.0.0.1:<port>/?skin=classic` always works.

## The folder

Flat: `skin.json`, `main.js` (an ES module) and any `.js`, `.css`, `.png`, `.svg` or `.woff2` files. At most 40 files, 2 MiB each,
8 MiB together; no subfolders, dot files or links. Every `.css` file is loaded for you, in name order, after mll's base style
(its two typefaces, `Space Grotesk` and `JetBrains Mono`, and a small reset). `main.js` can `import` your other `.js` files.

| `skin.json` | |
|---|---|
| `api` | `1` |
| `id` | the folder's name; the ID and the name must be yours alone: one that a built-in skin, Classic or another skin has is refused |
| `name`, `description`, `author`, `version` | one line each; at most 40, 200, 60 and 20 characters. The author cannot be `mll`; a name cannot mix Latin with Cyrillic or Greek letters |
| `best_for` | up to 6 short phrases: the work it is for |
| `reads` | the names of the reads it uses (below); shown to the person when they choose it |
| `theme` | `ground panel ink muted accent line` as `#rrggbb`: colours mll's header and dock take on. Used only when `ink` and `muted` on both grounds, and `accent` on `panel`, have a contrast of at least 4.5, and mll's own green, red and amber can be read on them |

## What you can call

Everything is on the global `mll`.

| | |
|---|---|
| `mll.ready()` | call once, when something is drawn. Until then mll shows "Opening"; an error before it means Classic. An error after it is yours to handle: the skin stays as it is |
| `mll.read(name, args)` | a Promise of stored data (below) |
| `mll.propose(action)` | puts an action in the dock at the bottom. **It runs nothing**: the person sees the plan or dry run there, then confirms |
| `mll.carry(ids)` | the models the person takes along to another skin, at most 12 |
| `mll.open(where)` | leaves for one of mll's own pages, only right after a press or a key in your skin: `{id}`, `{id, tab}`, `{compare: [a, b]}`, `{page: "new"}` (`discover`, `monitor`, `proxy`, `status`, `models`) |
| `mll.save(value)` | your own settings, at most 64 KiB of JSON; back as `mll.state.saved` |
| `mll.state` | `{id, theme, carried, saved, busy, planFirst, version}`. `version` changes when the catalogue does |
| `mll.on("change", fn)` | `mll.state` changed |
| `mll.on("done", fn)` | a proposed action ended: `{kind, id, ok, child}` |
| `mll.el(tag, props, ...children)`, `mll.svg(…)` | make elements: `class`, `text`, `on<event>`, `style: {…}`, attributes |
| `mll.text(value, max)`, `mll.clear(node)` | text cut to a length with hidden characters made visible; empty a node |

**Reads.** `models` · `table {fields}` (up to 24 stored fields of every model at once: use it rather than a read for each model;
rows are `{id: [values]}`) · `model {id}` · `evidence {id, offset}` · `history {id}` or `{id, a, b}` · `evals {id}` · `jobs {id}` ·
`gates {id}` · `modifiers {id}` · `triage` · `stats` · `proxy.status` · `proxy.sessions` · `proxy.report {session}` ·
`proxy.requests {session, after, wait}`. At most 8 at a time. The fields `table` knows are `FIELDS` in `mll_gui/skintable.py`.

**Actions.** `{kind: "drift", id}` · `{kind: "probe", id}` · `{kind: "compare", child, parent}` ·
`{kind: "modify", id, modifier, params}` · `{kind: "proxy.start", endpoint, session}` · `{kind: "proxy.stop"}`.

`modify`, and the reads `gates` and `modifiers`, need a plugin that changes models. It isn't part of this edition; without one, mll
says so and nothing runs. `proxy.*` needs mll-proxy.

## What a skin can't do

It runs in a sealed frame. It has no network, no access to mll's page, keys, cookies or files, no pop-ups or links, and
`innerHTML`, `eval` and inline `<style>` or `<script>` are blocked: build with `mll.el` and put styles in your `.css`. It can't
press the dock's button or change the dock's words.

Two things to know before you use someone else's skin. It can draw anything inside its frame, so **never type a key or password
into a skin**; mll never asks for one there. And the seal on the network is complete in Chrome and Edge 152 or later. Firefox and Safari lack one part of it, so there a hostile
skin could pass on what it reads, such as model names and addresses. mll says so when you choose it.

## Make it good

- Pick one job and give it the whole screen. A recoloured Classic isn't worth a skin.
- Catalogues have over a thousand models, and most fields are measured for only some of them. Draw "not measured" as itself, not as zero.
- Say what is measured and what is only claimed. A field's `sources` tell them apart: `listing:…`, `probe:self_id` and `model_card:…` are claims.
- Write the empty states: no models, no local models, no proxy running, nothing found.
- Everything by keyboard, text contrast of 4.5 or more, no sideways scrolling at 390 pixels, and no motion with `prefers-reduced-motion`.
- Treat names and texts as untrusted: hosts choose them. `mll.el` never turns them into markup.

## Share it

Send the folder. To have it shipped with mll-gui, open a pull request that adds it to `mll_gui/skins/`; it must pass the same check
(`tests/test_v0550_app_skins.py`).
