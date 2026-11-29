# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The GUI shell's parser (plan mll-gui 0.7.0 N3, review M4/M5). A typed line becomes `{path, values, route}` in the
shape the Advanced form sends (flags `true`, repeatable params lists of text, everything else text), or a refusal.
Parsing only: nothing here starts a process, and the page sends the result to /api/run, /api/plan or the removal dry
run, where every server check runs again. A refusal names at most an option name (cut at `=`, at most 40 characters),
never a value or the line; a line refused for a secret reason says so (`secret`), and the page keeps it out of its
recall buffer and its History."""
from __future__ import annotations

import shlex

from modellens.plugin_api import endpoint, scrub

from . import argv, introspect

MAX_LINE = 4096
# core's shell verbs (`plugins.RESERVED_NAMES` ⊇ `shell.VERBS`), copied: a plugin imports only plugin_api;
# tests/test_v070.py pins this equal to core's list
SHELL_VERBS = frozenset({"shell", "use", "back", "set", "unset", "help", "?", "version", "history", "clear", "exit",
                         "quit", "!"})
HELP = ("--help", "-h")


class ShellRefused(ValueError):
    def __init__(self, error: str, *, secret: bool = False):
        super().__init__(error)
        self.error, self.secret = error, secret


def opt_name(token: str) -> str:
    """An option as a refusal may name it: cut at `=`, at most 40 characters, control characters visible."""
    return endpoint.escape_control(token.split("=", 1)[0][:40])


def _secret_opt(name: str) -> bool:
    return bool(argv.SECRET_KEY.search(name.lstrip("-").replace("-", "_")))


def line_secret(line: str, keys) -> bool:
    """A secret shape, a header form (`api_key=…`) or a literal key in the line."""
    keys = [k for k in keys if k]
    return any(k in line for k in keys) or scrub(line, keys) != line


def check_line(line) -> str:
    if not isinstance(line, str):
        raise ShellRefused("line must be text")
    if len(line) > MAX_LINE:
        raise ShellRefused(f"the line is longer than {MAX_LINE} characters")
    if any(ch in line for ch in "\x00\r\n"):
        raise ShellRefused("NUL, CR and LF are not allowed")
    return line


def _commands(tree: list) -> list[dict]:
    return [c for g in tree for c in g["commands"]]


def _find(tree: list, words: list[str]) -> tuple[dict | None, int]:
    best, n = None, 0
    for c in _commands(tree):
        k = len(c["path"])
        if k > n and words[:k] == c["path"]:
            best, n = c, k
    return best, n


def parse(tree: list, line, keys=()) -> dict:
    """`{path, values, route}` for one typed line, or ShellRefused."""
    line = check_line(line)
    if line_secret(line, keys):
        raise ShellRefused("the line holds a secret (a key or key=value): use the terminal", secret=True)
    try:
        words = shlex.split(line, posix=True)
    except ValueError:
        raise ShellRefused("unbalanced quotes") from None
    if not words:
        raise ShellRefused("type a command")
    if words[0] == "mll":
        words = words[1:]
        if not words:
            raise ShellRefused("type a command after mll")
    if "--" in words:
        head = words[:words.index("--")]
    else:
        head = words
    if any(w in HELP for w in head):
        raise ShellRefused("--help and -h are not taken here: the Advanced form shows each command's help")
    first = words[0]
    if first.startswith("-"):
        raise ShellRefused(f"options before the command are not taken ({opt_name(first)})",
                           secret=_secret_opt(first))
    if first in SHELL_VERBS or first.startswith("!"):
        verb = "!" if first.startswith("!") else endpoint.escape_control(first[:40])
        raise ShellRefused(f"`{verb}` is a verb of the terminal shell, not a command here")
    cmd, n = _find(tree, words)
    if cmd is None:
        if any(len(c["path"]) > 1 and c["path"][0] == first for c in _commands(tree)):
            raise ShellRefused(f"`{endpoint.escape_control(first[:40])}` is a group: name one of its commands")
        raise ShellRefused("unknown command (not in mll --help)")
    label = " ".join(cmd["path"])
    why = introspect.excluded_reason(cmd)
    if why:
        raise ShellRefused(f"`{label}` is not run by the GUI: {why}", secret=why == introspect.SECRET_REASON)
    values = _options(cmd, words[n:])
    route = introspect.route_of(cmd)
    if route == "plan" and introspect.history_requested(cmd, values):
        route = "run"
    return {"path": list(cmd["path"]), "values": values, "route": route}


def _options(cmd: dict, words: list[str]) -> dict:
    label = " ".join(cmd["path"])
    params = [p for p in cmd["params"] if not p.get("hidden")]
    opts, off = {}, set()
    for p in params:
        for o in p.get("opts", []):
            if o.startswith("-"):
                opts[o] = p
        off |= {o for o in p.get("secondary_opts") or [] if o.startswith("-")}
    args = [p for p in params if p["param"] == "argument"]
    values: dict = {}
    positionals: list[str] = []
    i, ended = 0, False
    while i < len(words):
        w = words[i]
        i += 1
        if not ended and w == "--":
            ended = True
            continue
        if ended or not w.startswith("-") or w == "-":
            positionals.append(w)
            continue
        if w.startswith("--"):
            name, eq, val = w.partition("=")
            eq = bool(eq)
        else:
            name, val = w[:2], w[2:]
            eq = bool(val)
        p = opts.get(name)
        if p is None:
            if name in off:
                raise ShellRefused(f"{opt_name(name)}: the off form is not taken here (leave the option out)")
            raise ShellRefused(f"unknown option for `{label}`: {opt_name(name)}", secret=_secret_opt(name))
        _refuse_param(cmd, p, name)
        if p["kind"] == "flag":
            if eq:
                raise ShellRefused(f"{opt_name(name)} is a flag and takes no value")
            if p["name"] in values:
                raise ShellRefused(f"{opt_name(name)} is given twice")
            values[p["name"]] = True
            continue
        if not eq:
            if i >= len(words) or (words[i].startswith("-") and words[i] != "-"):
                raise ShellRefused(f"{opt_name(name)} needs a value (a value starting with - as {opt_name(name)}=VALUE)")
            val = words[i]
            i += 1
        if p["param"] == "option" and argv.secret_named(val):
            raise ShellRefused(f"{opt_name(name)}: a value names a secret: use the terminal", secret=True)
        if p["kind"] == "multiple":
            values.setdefault(p["name"], []).append(val)
        elif p["name"] in values:
            raise ShellRefused(f"{opt_name(name)} is given twice")
        else:
            values[p["name"]] = val
    for p in args:
        if not positionals:
            break
        _refuse_param(cmd, p, p["name"])
        if p["kind"] == "multiple" or p.get("nargs") == -1:
            values[p["name"]] = positionals
            positionals = []
        else:
            values[p["name"]] = positionals.pop(0)
    if positionals:
        raise ShellRefused(f"too many arguments for `{label}`")
    missing = [p for p in args if (p.get("required") or p["name"] in introspect.REQUIRED_ARGS.get(tuple(cmd["path"]), ()))
               and p["name"] not in values]
    if missing:
        what = str(missing[0].get("metavar") or missing[0]["name"].upper())
        raise ShellRefused(f"`{label}` needs {endpoint.escape_control(what[:40])}")
    return values


def _refuse_param(cmd: dict, p: dict, name: str) -> None:
    label = " ".join(cmd["path"])
    if p.get("secret"):
        raise ShellRefused(f"{opt_name(name)} takes a secret: use the terminal", secret=True)
    if tuple(cmd["path"]) == introspect.REMOVE and p["name"] == "force":
        return                                   # the removal dry run takes it as a value (Advanced's --force box)
    if introspect.is_flow_owned(cmd, p):
        raise ShellRefused(f"{opt_name(name)} is set by the GUI's flow (plan → confirm), not typed")
    why = introspect.refused_param(cmd, p)
    if why:
        raise ShellRefused(f"`{label}` {opt_name(name)}: {why}")
