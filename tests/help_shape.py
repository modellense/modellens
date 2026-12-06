# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.49.1: the one help shape every command has, checked by the core suite for
the core's commands and by each plugin suite for its own (loaded by file path, as `mll_checkout_guard`).

Shape: a plain first sentence (at most FIRST_MAX characters, measured after a leading `[<plugin>] `), no `vN.N:` version
prefix anywhere in help or epilog, and an epilog whose first paragraph is click's `\\b` no-rewrap block with exactly one
`Reads:`, `Writes:`, `Network:` line and one or more `Example: mll …` lines, in that order. A command that sends requests
(`cli.request_commands`) never says `Network: none`; any other says exactly `none` unless NETWORK_EXCEPTIONS names it."""
from __future__ import annotations

import re

LABELS = ("Reads:", "Writes:", "Network:", "Example:")
FIRST_MAX = 100
VERSION_RE = re.compile(r"\bv\d+\.\d+(\.\d+)?:")
PREFIX_RE = re.compile(r"^\[[^\]]+\]\s*")

# Commands not marked as sending requests that still cause traffic: (owner or None for core, reason).
NETWORK_EXCEPTIONS = {
    ("serve",): (None, "the REST API it serves runs probe/evaluate/drift requests on demand"),
    ("shell",): (None, "runs any mll command line, including the ones that send requests"),
    ("gui",): ("gui", "the page runs mll commands, request commands after their plan"),
    ("proxy", "run"): ("proxy", "forwards the agent's own requests (and its key) to the upstream"),
    ("modify",): ("modify", "the lora modifier's openai backend uploads a dataset and starts a fine-tuning job at an "
                            "endpoint; quantize's gptq/awq backends without a JSONL calibration file download the "
                            "named calibration dataset from the Hugging Face Hub (no ModelLens key)"),
}


def walk(owner: str | None):
    """(path, click command, parent group or None) of every command `command_tree()` lists, for one owner (None =
    core, else the plugin name in `cmd.mll_plugin`)."""
    import click

    from modellens import cli
    out = []

    def rec(path, cmd, parent):
        if isinstance(cmd, click.Group):
            if getattr(cmd, "invoke_without_command", False):
                out.append((path, cmd, parent))
            for name in sorted(cmd.commands):
                sub = cmd.commands[name]
                if not getattr(sub, "hidden", False):
                    rec([*path, name], sub, cmd)
        else:
            out.append((path, cmd, parent))

    for name in sorted(cli.main.commands):
        cmd = cli.main.commands[name]
        if getattr(cmd, "hidden", False) or getattr(cmd, "mll_plugin", None) != owner:
            continue
        rec([name], cmd, None)
    return out


def groups(owner: str | None):
    """(path, group) of every non-hidden click group of one owner (their help is checked too)."""
    import click

    from modellens import cli
    return [([n], c) for n, c in sorted(cli.main.commands.items())
            if isinstance(c, click.Group) and not getattr(c, "hidden", False) and getattr(c, "mll_plugin", None) == owner]


def first_sentence(help_text: str) -> str:
    para = " ".join((help_text or "").strip().split("\n\n")[0].split())
    para = PREFIX_RE.sub("", para)
    return re.split(r"\.(?:\s|$)", para, maxsplit=1)[0]


def block(epilog: str | None) -> list[str] | None:
    """The `\\b` block's label lines, or None when the epilog does not start with one."""
    if not epilog or not epilog.startswith("\b\n"):
        return None
    return epilog.split("\n\n")[0].split("\n")[1:]


def problems(path, cmd, sends: set) -> list[str]:
    name = " ".join(path)
    out = []
    help_text = cmd.help or ""
    first = first_sentence(help_text)
    if not first:
        out.append(f"{name}: no help")
    elif len(first) > FIRST_MAX:
        out.append(f"{name}: first sentence {len(first)} > {FIRST_MAX}: {first!r}")
    for what, text in (("help", help_text), ("epilog", cmd.epilog or "")):
        if VERSION_RE.search(text):
            out.append(f"{name}: version prefix in {what}: {VERSION_RE.search(text).group(0)}")
    lines = block(cmd.epilog)
    if lines is None:
        out.append(f"{name}: epilog does not start with the \\b block")
        return out
    labels = [ln.split(" ", 1)[0] for ln in lines]
    if labels[:3] != list(LABELS[:3]) or len(labels) < 4 or any(x != "Example:" for x in labels[3:]):
        out.append(f"{name}: block labels {labels}")
        return out
    for ln in lines[3:]:
        if not ln.startswith("Example: mll "):
            out.append(f"{name}: example is not an mll command line: {ln!r}")
    for ln in lines:
        if not ln.split(" ", 1)[1:] or not ln.split(" ", 1)[1].strip():
            out.append(f"{name}: empty {ln!r}")
    network = lines[2][len("Network:"):].strip()
    marked = id(cmd) in sends
    if marked and network.rstrip(".") == "none":
        out.append(f"{name}: sends requests but says Network: none")
    if not marked and tuple(path) not in NETWORK_EXCEPTIONS and network.rstrip(".") != "none":
        out.append(f"{name}: sends no request but Network: {network!r}")
    return out


def check_owner(owner: str | None) -> list[str]:
    from modellens import cli
    sends = {id(c) for c in cli.request_commands(cli.main)}
    found = walk(owner)
    out = [p for path, cmd, _ in found for p in problems(path, cmd, sends)]
    for path, g in groups(owner):
        first = first_sentence(g.help or "")
        if not first or len(first) > FIRST_MAX:
            out.append(f"{' '.join(path)} (group): first sentence {first!r}")
        if VERSION_RE.search(g.help or ""):
            out.append(f"{' '.join(path)} (group): version prefix in help")
    return out


def missing_exceptions(owner: str | None) -> list[tuple]:
    """NETWORK_EXCEPTIONS rows of this owner whose command no longer exists."""
    paths = {tuple(p) for p, _, _ in walk(owner)}
    return [p for p, (o, _) in NETWORK_EXCEPTIONS.items() if o == owner and p not in paths]


def rendered_problems(path, db_path) -> list[str]:
    """`mll <path> --help` as a terminal shows it: the four labels on four lines, in order; no version prefix."""
    from click.testing import CliRunner

    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(db_path), *path, "--help"], prog_name="mll", terminal_width=100)
    name = " ".join(path)
    if r.exit_code != 0:
        return [f"{name}: --help exit {r.exit_code}: {r.output[-300:]}"]
    lines = [ln.strip() for ln in r.output.splitlines()]
    at = [i for i, ln in enumerate(lines) if ln.split(" ", 1)[0] in LABELS[:3]]
    out = []
    if len(at) != 3 or not (at[1] == at[0] + 1 and at[2] == at[1] + 1) \
            or [lines[i].split(" ", 1)[0] for i in at] != list(LABELS[:3]) \
            or not lines[at[2] + 1].startswith("Example: mll "):
        out.append(f"{name}: rendered help lacks the four label lines")
    if VERSION_RE.search(r.output):
        out.append(f"{name}: version prefix in rendered help")
    return out
