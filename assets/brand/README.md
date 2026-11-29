# ModelLens brand assets (design "B4 · ModeLLens")

The logo: a magnifying lens whose glass holds a fingerprint whorl. Four concentric arcs, open at the bottom; the 2nd
and 4th are dotted (token dots). The innermost arc and the centre dot are in the accent colour. The wordmark
"ModeLLens" sets the **M** and both **L**s bold in the accent, so the name spells its short form, **MLL**.

The wordmark is a visual lockup only. In plain text (titles, package metadata, sentences, `--help`) the name stays
**ModelLens**, and the command stays `mll`.

## Files

| File | Use |
|---|---|
| `mll-mark-dark.svg` | The mark on dark grounds |
| `mll-mark-light.svg` | The mark on light grounds (mll-gui README) |
| `mll-lockup-dark.svg` | Mark + wordmark on dark grounds (README, dark scheme) |
| `mll-lockup-light.svg` | Mark + wordmark on light grounds (README, light scheme; the published documentation) |
| `mll-favicon.svg` | Simplified mark on an ink tile, for 32 px and below (mll-gui tab icon and header; copied byte for byte into `plugins/mll-gui/mll_gui/static/`) |
| `mll-banner-wide.txt` | Shell banner for terminals of 94 columns or more (93 × 17) |
| `mll-banner-standard.txt` | Shell banner for terminals of 60–93 columns (58 × 17) |
| `mll-banner-narrow.txt` | Shell banner for terminals below 60 columns (one line) |

The banner text lives in `modellens/brand.py`, the one source the shell prints from; tests render each tier without
colour and compare it byte for byte with these files. The banners are ASCII, keep every space, have no trailing
spaces and end with one newline. In colour, the amber parts are the lens's innermost arc and centre `o`, the M, L, L
letters of the wordmark, and in the one-line banner the `o` and M, L, L.

## Colours

| Name | Value | Where |
|---|---|---|
| ink | `#0F1720` | strokes and text on light grounds; the favicon tile |
| paper | `#F4F3EE` | strokes on dark grounds |
| amber | `#F2A541` | accent on dark grounds (terminal: 256-colour 215, or truecolor) |
| dark amber | `#B4690E` | accent on light grounds (contrast) |
| wordmark grey | `#C9CFD8` | wordmark letters other than M, L, L on dark grounds |

Type: Space Grotesk, falling back to Inter, Helvetica Neue, Arial, sans-serif; code in JetBrains Mono. The SVG lockups
name the fonts only. mll-gui 0.9.0 ships both families as unmodified upstream woff2 files (Space Grotesk 2.0.0 regular and
bold, JetBrains Mono v2.304 regular and semi-bold; SIL OFL 1.1, no Reserved Font Name; licence texts in
`plugins/mll-gui/mll_gui/licences/`, entries in THIRD_PARTY_NOTICES, identities in `the mll-gui 0.9.0 font record`),
served from 127.0.0.1 only and never fetched from the network (owner decision D3, 2026-11-28).

## Rules

- Do not redraw, recolour beyond the two accents, stretch, or add effects.
- At 32 px and below use the favicon (simplified mark).
- Never use a third-party mark. Font files: only the two families above, upstream and unmodified, with their licence
  text beside them.
- An animated reveal of the mark is allowed when it ends on the exact, unaltered mark and nothing lasting is added to it
  (mll-gui's splash: the sweep and the ping are separate layers, gone at the end; owner decision D2, 2026-11-28).

## Licence

Copyright 2026 Filip Palian. The logo files are part of the repository and are licensed under the Apache License 2.0
like the rest of ModelLens (see [LICENSE](../../LICENSE)). They contain no third-party material.
