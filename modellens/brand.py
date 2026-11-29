# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The ModeLLens (MLL) banner for the interactive shell (v0.24.1, owner-approved design "B4 · ModeLLens").

The one source of the banner text: plain constants, never read from the repository at run time. The files in
`assets/brand/mll-banner-*.txt` are the approved reference; tests/test_brand.py renders every tier without colour
and compares it with them byte for byte. The text is ASCII and is only joined, never formatted, so the handle's
backslashes print as they are.

In plain text the name stays "ModelLens" and the command `mll`; "ModeLLens" is the visual lockup only."""
from __future__ import annotations

import os
import shutil

# The lens (rows 1-17, columns 1-36 in both the wide and standard banners). Trailing spaces removed.
LENS = (
    "          _.-'''''''-._",
    "      _.-'             '-._",
    "    .'      . ' . ' .      '.",
    "   /     '   _.---._   '     \\",
    "  |    '  .'  . . .  '.  '    |",
    "  |   :  /  '       '  \\  :   |",
    "  |   : |  :  .---.  :  | :   |",
    "  |   : |  : (  o  ) :  | :   |",
    "  |   : |  :  '   '  :  | :   |",
    "  |   :  \\  .       .  /  :   |",
    "  |    .  '           '  .    |",
    "   \\     .             .     /",
    "    '.                     .'",
    "      '-._             _.-'\\\\\\",
    "          '-.........-'      \\\\\\",
    "                               \\\\\\",
    "                                 \\\\\\",
)
# The amber cells of the lens (0-based row -> 0-based columns), as the SVG's accent elements: the innermost arc
# (`.---.`, `(` `)`, the two `'`) and the centre `o`.
LENS_ACCENTS = {6: (14, 15, 16, 17, 18), 7: (13, 16, 19), 8: (14, 18)}

TEXT_COLUMN = 40            # the wordmark and taglines start at column 41
# The wide wordmark: one block per letter, four rows each, on rows 6-9. `gap` = spaces after the block.
WIDE_LETTERS = (
    ("M", (" __  __ ", "|  \\/  |", "| |\\/| |", "|_|  |_|")),
    ("o", ("     ", " ___ ", "/ _ \\", "\\___/")),
    ("d", ("    _ ", " __| |", "/ _` |", "\\__,_|")),
    ("e", ("     ", " ___ ", "/ -_)", "\\___|")),
    ("L", (" _    ", "| |   ", "| |__ ", "|____|")),
    ("L", (" _    ", "| |   ", "| |__ ", "|____|")),
    ("e", ("     ", " ___ ", "/ -_)", "\\___|")),
    ("n", ("      ", " _ __ ", "| '_ \\", "|_||_|")),
    ("s", ("    ", " ___", "(_-<", "/__/")),
)
WIDE_GAP_AFTER = (0, 0, 0, 0, 1, 1, 0, 0, 0)
WIDE_ROW = 5                # 0-based first row of the wide wordmark
WIDE_TAGLINE = (10, "identify AI models from weights or live chat APIs")
STANDARD_WORDMARK = (5, "M o d e L L e n s")
STANDARD_TAGLINE = ((7, "identify AI models"), (8, "from weights or"), (9, "live chat APIs"))
NARROW = "(o)\\ ModeLLens"
NARROW_ACCENTS = (1, 5, 9, 10)          # `o` and the M, L, L of ModeLLens
ACCENT_LETTERS = ("M", "L")             # wordmark letters drawn in amber: M and both Ls spell MLL

WIDE_MIN = 94
STANDARD_MIN = 60
UNKNOWN_WIDTH = 80

AMBER_256 = "\x1b[38;5;215m"
AMBER_TRUECOLOR = "\x1b[38;2;242;165;65m"          # #F2A541
RESET = "\x1b[39m"                                  # default foreground


def tier(columns) -> str:
    """wide (>= 94 columns), standard (60-93), narrow (< 60); an unknown width counts as 80."""
    if not isinstance(columns, int) or columns <= 0:
        columns = UNKNOWN_WIDTH
    if columns >= WIDE_MIN:
        return "wide"
    return "standard" if columns >= STANDARD_MIN else "narrow"


class _Canvas:
    """Rows of cells (character, amber?)."""

    def __init__(self) -> None:
        self.rows: list[list[list]] = []

    def put(self, row: int, col: int, text: str, accent: bool = False) -> None:
        while len(self.rows) <= row:
            self.rows.append([])
        line = self.rows[row]
        while len(line) < col + len(text):
            line.append([" ", False])
        for i, ch in enumerate(text):
            line[col + i] = [ch, accent and ch != " "]

    def mark(self, row: int, col: int) -> None:
        self.rows[row][col][1] = True

    def text(self, color) -> str:
        start = {"256": AMBER_256, "truecolor": AMBER_TRUECOLOR}.get(color)
        out = []
        for line in self.rows:
            cells = list(line)
            while cells and cells[-1][0] == " ":
                cells.pop()
            parts, on = [], False
            for ch, accent in cells:
                want = bool(start) and accent
                if want != on:
                    parts.append(start if want else RESET)
                    on = want
                parts.append(ch)
            if on:
                parts.append(RESET)
            out.append("".join(parts))
        return "\n".join(out) + "\n"


def _lens(canvas: _Canvas) -> None:
    for r, line in enumerate(LENS):
        canvas.put(r, 0, line)
    for r, cols in LENS_ACCENTS.items():
        for c in cols:
            canvas.mark(r, c)


def render(width, color=None) -> str:
    """The banner for a terminal `width` columns wide. `color`: None (plain), "256" or "truecolor"."""
    canvas = _Canvas()
    t = tier(width)
    if t == "narrow":
        canvas.put(0, 0, NARROW)
        for c in NARROW_ACCENTS:
            canvas.mark(0, c)
        return canvas.text(color)
    _lens(canvas)
    if t == "wide":
        col = TEXT_COLUMN
        for (letter, block), gap in zip(WIDE_LETTERS, WIDE_GAP_AFTER):
            for i, part in enumerate(block):
                canvas.put(WIDE_ROW + i, col, part, accent=letter in ACCENT_LETTERS)
            col += len(block[0]) + gap
        canvas.put(WIDE_TAGLINE[0], TEXT_COLUMN, WIDE_TAGLINE[1])
    else:
        row, word = STANDARD_WORDMARK
        for i, ch in enumerate(word):
            canvas.put(row, TEXT_COLUMN + i, ch, accent=ch in ACCENT_LETTERS)
        for row, line in STANDARD_TAGLINE:
            canvas.put(row, TEXT_COLUMN, line)
    return canvas.text(color)


def color_mode(stream, environ=None):
    """Amber only where output would be coloured: the stream is a terminal and NO_COLOR is not set at all."""
    environ = os.environ if environ is None else environ
    if "NO_COLOR" in environ:
        return None
    try:
        if not stream.isatty():
            return None
    except (AttributeError, ValueError):
        return None
    return "truecolor" if environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") else "256"


def terminal_columns():
    """The width at start-up; None when the terminal does not say (counts as 80)."""
    try:
        cols = shutil.get_terminal_size((0, 0)).columns
    except (OSError, ValueError):
        return None
    return cols if cols > 0 else None


def banner_wanted(environ=None) -> bool:
    environ = os.environ if environ is None else environ
    return environ.get("MODELLENS_NO_BANNER") != "1"
