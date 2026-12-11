# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Interactive shell (v0.9.0, after review).

`mll` with no arguments on a terminal (or `mll shell`) opens `mll >`. Each line runs through the same click
group as one-shot use (`main.main(argv, obj=lens, standalone_mode=False)`), so every command, its errors and
the plugin guards behave as in one-shot use; the shell adds only:

- `use <id|name|path>` / `back`: a selected model fills the model-id positional of commands TEXT tables
- `set <key> <value>` / `unset` / `show options`: allow-listed value options (SESSION_KEYS) fill commands
- completion from in-memory caches, a history file that never holds a line containing a secret
- Ctrl-C while a command runs cancels the jobs it started (in-memory flags only; a second Ctrl-C interrupts)

prompt_toolkit is imported only inside `loop`; without it the shell falls back to `input`.
"""
from __future__ import annotations

import contextlib
import os
import re
import shlex
import signal
import sys
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import click


# ---------------------------------------------------------------- the context table (review #2, #6, #7)
@dataclass(frozen=True)
class Row:
    model_param: str | None      # positional filled with the selected model id when the line lacks it
    reason: str
    options: bool = True         # session options may fill this command
    paths: tuple = ()            # parameters completed as file-system paths
    jobs: tuple = ()             # parameters completed with job ids
    models: tuple = ()           # other parameters completed with model ids (never filled)
    ids_only: bool = False       # v0.22.0: complete model ids only, never names (the command does not take names)
    # v0.30.0: an optional model positional is filled unless one of these options is on the line (drift --all ...)
    fill_unless: tuple = ()
    # v0.30.1: the model kinds this command is usable on (`show options` filter); None = takes no model (always usable)
    kinds: tuple | None = ("file", "endpoint")
    # v0.30.1: a model positional never filled (the command changes stored data): a missing one gets a guidance line
    guide: str | None = None
    guide_why: str = "it changes stored data"      # v0.30.2: said in the guidance line


CORE_TABLE: dict[str, Row] = {
    "scan": Row(None, "takes a path to scan, not a model", paths=("path",), kinds=None),
    "probe": Row(None, "takes an API base URL", kinds=None),
    "list": Row(None, "no positional", kinds=None),
    "show": Row("pid", "the model to show"),
    "refine": Row("pid", "the model to correct (--set FIELD=VALUE, --unset FIELD)"),
    "inspect": Row("target", "the model to inspect (id or path)", paths=("target",), kinds=("file",)),
    "diff": Row("a", "model A; B is optional and never filled", paths=("a", "b"), models=("b",), kinds=("file",)),
    "evaluate": Row("target", "the model to evaluate", paths=("suite",)),
    # v0.36.0: the interactive loop only in the interactive shell; `shell -r` needs -m/--stdin/--message-file
    "chat": Row("pid", "the model to chat with", paths=("message_file", "history_file", "outfile")),
    "check-data": Row(None, "takes a dataset path", paths=("path",), kinds=None),
    "doctor": Row(None, "no positional", kinds=None),
    "serve": Row(None, "refused inside the shell", options=False),
    "shell": Row(None, "refused inside the shell (no nesting)", options=False),
    # v0.30.0: a sweep (--all/--provider) names no model; --prune deletes history, so it is never filled from `use`
    # v0.53.0: --schedules names no model; --every is refused inside the shell (it runs until Ctrl-C)
    "drift": Row("pid", "the endpoint profile to check", fill_unless=("all_profiles", "provider", "prune", "schedules"),
                 kinds=("endpoint",)),
    "triage": Row(None, "no positional (ranks stored endpoint profiles; no request)", kinds=None),   # v0.30.0
    "watchlist": Row(None, "no positional (lists stored profiles by the watchlist rules; no request)", options=False,
                     kinds=None),                                                                   # v0.37.0
    "endpoints": Row(None, "no positional (lists known endpoint names; v0.42.0: subcommands lookup/show)",
                     kinds=None),                                                           # v0.21.0
    # v0.27.0: subcommands take their own names and exact IDs (link/unlink change stored data: never filled)
    "provider": Row(None, "subcommands list/show/link/unlink/rename take their own arguments", options=False),
    "route": Row(None, "`route suggest MODEL_ID` names its model", options=False),
    # v0.31.0: reference data; only `refdata show` takes the selected model (map/unmap change stored data)
    "refdata": Row(None, "subcommands update/status/show/diff/map/unmap take their own arguments", options=False,
                   kinds=None),
    # v0.33.0: free models; show/check take the provider's model id, never the selected profile
    "import": Row(None, "`import aimap FILE...` takes its own files (local; changes stored data)", options=False,
                  kinds=None),                                                                      # v0.49.0
    "prompts": Row(None, "subcommands list/show/new/import/check/remove take their own arguments", options=False,
                   kinds=None),
    "free": Row(None, "subcommands update/list/show/status/check take their own arguments", options=False, kinds=None),
    # v0.53.0: alerts recorded by drift sweeps and their delivery targets; no model positional
    "alerts": Row(None, "subcommands list/show/remove take their own arguments", options=False, kinds=None),
    "notify": Row(None, "subcommands list/test take their own arguments", options=False, kinds=None),
    "keys": Row(None, "no positional (lists the key variables that are set and where each may go; never a value)",
                options=False, kinds=None),                     # v0.60.0
    "key": Row(None, "hidden alias of keys", options=False, kinds=None),
    # v0.22.0: a deletion names its target; every position completes model ids
    "remove": Row(None, "a deletion names its target; never filled from `use`", options=False, models=("model_ids",),
                  ids_only=True),
}
# rows for the mll-modify plugin's commands; used only when the command was installed by the loaded plugin
# named "modify" (review #6). compare and edit-search (the gate and the gated apply) never take session
# options: they would silently change what the gate measures (review #2).
MODIFY_TABLE: dict[str, Row] = {
    "modifiers": Row(None, "the optional model changes the output (one-shot lists all)"),
    "modify": Row("pid", "the model to modify"),
    "jobs": Row(None, "--profile is never filled", kinds=None),
    "job": Row(None, "takes a job id", jobs=("jid",), kinds=None),
    "compare": Row("child", "the child to gate; the parent is never filled", options=False, models=("parent",)),
    "edit-search": Row("target", "the model to search edits for", options=False, paths=("candidates",),
                       kinds=("file",)),
    "directions": Row("target", "the model to find directions in", paths=("positive", "negative"), kinds=("file",)),
}
# v0.30.1 (review M4): the other first-party plugins' top-level commands. No session option ever
# fills them (options=False) and none fills a model; a group's subcommands have their own rows in SUB_TABLE
_GROUP = "subcommands take their own arguments (see SUB_TABLE)"
COST_TABLE: dict[str, Row] = {"cost": Row(None, _GROUP, options=False, kinds=None)}
GUI_TABLE: dict[str, Row] = {"gui": Row(None, "refused inside the shell", options=False, kinds=None)}
PROXY_TABLE: dict[str, Row] = {"proxy": Row(None, _GROUP, options=False, kinds=None)}   # v0.45.0 (mll-proxy)
# a table is used only for commands installed by the loaded plugin of that name (as "modify" since v0.9.0)
PLUGIN_TABLES: dict[str, dict[str, Row]] = {"modify": MODIFY_TABLE, "cost": COST_TABLE, "gui": GUI_TABLE,
                                            "proxy": PROXY_TABLE}
# v0.30.1 (item 4, review M1/M4): subcommand rows by command path, looked up before the group's own row. Filled:
# read-only or plan-first commands the owner named (route suggest). Never filled: commands that change stored data
# (provider link/unlink, v0.27.0: a guidance line instead of click's error). No row fills session options.
_NONE = Row(None, "no model positional", options=False, kinds=None)
SUB_TABLE: dict[tuple, Row] = {
    ("route", "suggest"): Row("pid", "the endpoint profile to suggest routes for (stored data; --refresh plans first)",
                              options=False, kinds=("endpoint",)),
    ("provider", "list"): _NONE,
    ("provider", "show"): _NONE,
    ("provider", "rename"): _NONE,
    ("provider", "link"): Row(None, "changes stored data: never filled from `use`", options=False, guide="pid",
                              kinds=("file", "endpoint")),
    ("provider", "unlink"): Row(None, "changes stored data: never filled from `use`", options=False, guide="pid",
                                kinds=("file", "endpoint")),
    # v0.31.0 (minor m): `refdata show` reads; map/unmap change stored data (a guidance line)
    ("refdata", "update"): _NONE,
    ("refdata", "status"): _NONE,
    ("refdata", "diff"): _NONE,
    ("refdata", "show"): Row("target", "the profile (or a model name) to look up in the reference data (no request)",
                             options=False, kinds=("endpoint",)),
    ("refdata", "map"): Row(None, "changes stored data: never filled from `use`", options=False, guide="pid",
                            kinds=("endpoint",)),
    ("refdata", "unmap"): Row(None, "changes stored data: never filled from `use`", options=False, guide="pid",
                              kinds=("endpoint",)),
    # v0.33.0 (minor m): nothing fills from `use`; show/check name a provider model id (a guidance line)
    # v0.42.0: `endpoints lookup` sends keyless DNS/RDAP requests; nothing fills from `use`
    ("endpoints", "lookup"): Row(None, "takes endpoint names or URLs (keyless DNS and RDAP requests)", options=False,
                                 kinds=None),
    ("endpoints", "show"): Row(None, "takes an endpoint name or URL (no request)", options=False, kinds=None),
    ("endpoints", "add"): Row(None, "takes NAME URL or --from-catalogue (writes your endpoints.yaml; no request)",
                              options=False, kinds=None),
    ("endpoints", "stats"): Row(None, "no positional (statistics over the kept host details; no request)",   # v0.47.0
                                options=False, kinds=None),
    ("import", "aimap"): Row(None, "takes its own files; never filled from `use`", options=False, kinds=None,
                             paths=("files",)),                                                     # v0.49.0
    ("prompts", "list"): _NONE,                   # v0.44.0: no request, no model positional
    ("prompts", "show"): _NONE,
    ("prompts", "new"): _NONE,
    ("prompts", "import"): Row(None, "takes a set name and a file", options=False, kinds=None),
    ("prompts", "check"): _NONE,
    ("prompts", "remove"): Row(None, "changes stored data: never filled from `use`", options=False, kinds=None),
    ("alerts", "list"): _NONE,                    # v0.53.0: no request
    ("alerts", "show"): Row(None, "takes an alert ID (`mll alerts list`), not a model", options=False, kinds=None),
    ("alerts", "remove"): Row(None, "changes stored data: never filled from `use`", options=False, kinds=None),
    ("notify", "list"): _NONE,
    ("keys", "list"): _NONE,                      # v0.60.0: no request
    ("keys", "bind"): Row(None, "takes a host or URL, not a model (stores the binding, never a key)", options=False,
                          kinds=None),
    ("keys", "unbind"): Row(None, "takes a host or URL, not a model", options=False, kinds=None),
    ("key", "list"): _NONE,
    ("key", "bind"): Row(None, "takes a host or URL, not a model (stores the binding, never a key)", options=False,
                         kinds=None),
    ("key", "unbind"): Row(None, "takes a host or URL, not a model", options=False, kinds=None),
    ("notify", "test"): Row(None, "takes a target name of notify.yaml; sends one test alert", options=False,
                            kinds=None),
    ("free", "update"): _NONE,
    ("free", "list"): _NONE,
    ("free", "status"): _NONE,
    ("free", "show"): Row(None, "takes the provider's model id, not a profile", options=False, kinds=None,
                          guide="model", guide_why="it takes the provider's model id, not a profile ID"),
    ("free", "check"): Row(None, "sends a keyed request: never filled from `use`", options=False, kinds=None,
                           guide="model", guide_why="it takes the provider's model id and sends a keyed request"),
    # v0.45.0 (mll-proxy): `proxy run` is refused inside the shell (like gui); sessions/report read the store only
    ("proxy", "run"): Row(None, "refused inside the shell", options=False, kinds=None),
    ("proxy", "sessions"): _NONE,
    ("proxy", "report"): _NONE,
    ("proxy", "remove"): _NONE,            # v0.45.1 (mll-proxy 0.1.2): needs --yes inside the shell
    ("cost", "init"): _NONE,
    ("cost", "prices"): _NONE,
}

# value options only (review #3); never flags, multiple options, --params, --policy or gate settings
SESSION_KEYS = ("suite", "max-tokens", "temperature", "system", "limit", "top", "family",   # threshold left with refine's re-probe
                "position", "layers", "positive", "negative", "label")
# v0.19.1: settings are session state that no option carries (nothing is added to the command line): key -> allowed
# v0.20.0: guardrail-level reaches `probe` (refine's --guardrails left in 2026-11-29: refine only corrects)
SESSION_SETTINGS = {"progress": ("verbose", "normal", "quiet"), "guardrail-level": ("0", "1", "2")}
# v0.30.3: what each key is for, printed one per line by `help set` (a drift test pins one entry per
# key); the commands a key fills are read from the command objects, never listed here
KEY_HELP = {
    "suite": "evaluation suite: a built-in suite name or a JSONL path",
    "max-tokens": "most output tokens per evaluation answer",
    "temperature": "sampling temperature for evaluation answers",
    "system": "system prompt sent with each evaluation item",
    "limit": "how many: the first N evaluation items, or the newest N runs of `drift --history`",
    "top": "how many of the largest tensors `inspect` lists",
    "family": "model family filter, e.g. llama, qwen, gpt",
    "position": "token position the contrast directions are read at: last or mean",
    "layers": "comma-separated layers for contrast directions, e.g. 8,12,16",
    "positive": "file of prompts that show the behaviour (contrast directions)",
    "negative": "file of prompts that do not show it (contrast directions)",
    "label": "name suffix for the direction files",
    "progress": "how many progress lines a command prints (-v/-q on a line win, then this, then "
                "$MODELLENS_PROGRESS_LEVEL)",
    "guardrail-level": "guardrail probes `probe` sends (--guardrail-level or --no-guardrails on a line win)",
}
VERBS = ("use", "back", "set", "unset", "help", "?", "version", "history", "clear", "exit", "quit",
         "!")  # + `show options`; `!<command>` runs an OS command (v0.14.0)
BANG_USAGE = "usage: !<command>  (runs it with $SHELL -c; see `help !`)"


def os_shell() -> str:
    """$SHELL when it is an absolute path to an executable file, else /bin/sh (v0.14.0)."""
    v = os.environ.get("SHELL", "")
    if v and os.path.isabs(v) and os.path.isfile(v) and os.access(v, os.X_OK):
        return v
    return "/bin/sh"


def is_bang(line: str) -> bool:
    return line.lstrip().startswith("!")


def row_for(group, name: str, sub: str | None = None) -> Row | None:
    """The row of a top-level command, or (v0.30.1) of its subcommand `sub`: a subcommand row is used only when its
    group has a row of its own (the group belongs to the core or to the loaded plugin its table is for)."""
    cmd = group.commands.get(name)
    if cmd is None:
        return None
    owner = getattr(cmd, "mll_plugin", None)
    row = None
    if owner is None:
        row = CORE_TABLE.get(name)
    elif name in PLUGIN_TABLES.get(owner, {}):
        from . import plugins
        info = plugins.info_for(owner)
        if info is not None and info.status == "loaded":
            row = PLUGIN_TABLES[owner][name]
    # other plugins: runs normally, nothing filled
    if sub is None or row is None:
        return row
    if not isinstance(cmd, click.Group) or sub not in cmd.commands:
        return None
    return SUB_TABLE.get((name, sub))


def missing_rows(group) -> list[str]:
    """Commands the tables should describe but do not (the drift guard): core and first-party plugin commands, and
    (v0.30.1) every subcommand of their groups, as `group sub`."""
    out = []
    for name, cmd in group.commands.items():
        owner = getattr(cmd, "mll_plugin", None)
        table = CORE_TABLE if owner is None else PLUGIN_TABLES.get(owner)
        if table is None:
            continue                      # a third-party plugin: runs normally, nothing filled
        if name not in table:
            out.append(name)
            continue
        if isinstance(cmd, click.Group):
            out.extend(f"{name} {s}" for s in cmd.commands if (name, s) not in SUB_TABLE)
    return sorted(out)


def _rows(group):
    """(display name, command, row) for every top-level command and subcommand that has a row (v0.30.1)."""
    for name in sorted(group.commands):
        cmd = group.commands[name]
        row = row_for(group, name)
        if row is None:
            continue
        if isinstance(cmd, click.Group):
            for s in sorted(cmd.commands):
                srow = row_for(group, name, s)
                if srow is not None:
                    yield f"{name} {s}", cmd.commands[s], srow
        else:
            yield name, cmd, row


def guide_line(path: list[str], typed: list[str], cmd, param: str, selected: str | None, n_given: int, *,
               kind: str | None = None) -> str:
    """v0.30.1: the one line a never-filled model positional gets instead of click's "Missing argument": the typed
    tokens, then each missing positional (the model as the selected ID, else MODEL_ID). v0.30.2:
    `n_given` = positionals click parsed from the line, so an option value is never taken for one. v0.44.3 (H6,
    review m6): the command and the typed tokens are shell-quoted (`shlex.join`; the tail stays bare), and the selected
    ID fills only when its `kind` is one the row takes (else MODEL_ID)."""
    import shlex
    args = [p for p in cmd.params if isinstance(p, click.Argument)]
    row = SUB_TABLE.get(tuple(path))
    if selected and row is not None and row.kinds is not None and kind not in row.kinds:
        selected = None
    tail = []
    for p in args[n_given:]:
        if p.name == param and p.metavar not in (None, "MODEL_ID"):
            tail.append(p.metavar)          # v0.33.0: not a profile (free show/check take the provider's model id)
        elif p.name == param:
            tail.append(selected or "MODEL_ID")
        elif p.required:
            tail.append((p.metavar or p.name).upper())
    what = " ".join(path)
    why = "never uses the selected model" if selected else "never fills MODEL_ID from `use`"
    return f"`{what}` {why} ({row.guide_why if row else 'it changes stored data'}); type: " \
           f"{' '.join([shlex.join([*path, *typed]), *tail])}"


def progress_commands(group) -> list[str]:
    """Commands (and subcommands) that take -v/-q: what `set progress` reaches. Read from the command objects."""
    out = []

    def walk(g, path):
        for n in sorted(g.commands):
            c = g.commands[n]
            names = {o for p in c.params if isinstance(p, click.Option) for o in p.opts}
            if {"--verbose", "--quiet"} <= names:
                out.append(" ".join((*path, n)))
            if isinstance(c, click.Group):
                walk(c, (*path, n))
    walk(group, ())
    return out


def _option(cmd, key: str):
    for p in cmd.params:
        if isinstance(p, click.Option) and f"--{key}" in p.opts and not p.is_flag and not p.multiple \
                and not p.count:
            return p
    return None


# ---------------------------------------------------------------- tokenising (review #13)
def split(line: str) -> list[str]:
    """Shell-like words: quotes group, no escape character (Windows paths keep their backslashes), no
    comments (a comment is a whole line starting with #). Raises ValueError on an unbalanced quote."""
    lex = shlex.shlex(line, posix=True)
    lex.whitespace_split = True
    lex.escape = ""
    lex.commenters = ""
    return list(lex)


# ---------------------------------------------------------------- secrets (review #4)
_SECRET_KEY = re.compile(r"(api[_-]?key|apikey|access[_-]?key|private[_-]?key|token|password|passwd|secret"
                         r"|authorization|auth|credentials?)s?$", re.I)
_NOT_SECRET = re.compile(r"(max|min|num|n)[_-]?(new[_-]?|output[_-]?|input[_-]?)?tokens?$", re.I)
# value shapes: long enough to be a real key, and not a path segment (/data/sk-models, review R4); shared (v0.14.0)
from .secrets import SHAPES as _SHAPES  # noqa: E402
_URL_USER = re.compile(r"(?i)^([a-z][a-z0-9+.-]*://)([^/@\s]+)@")
# "key": value / 'key': value; a nested object or list is not a value, so its own keys are matched (R4)
_JSON_KV = re.compile(r"""(["'])([^"']+)\1(\s*:\s*)("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^,{}\[\]\s]+)""")
_HEADER = re.compile(r"^([^:=\s]+)\s*:\s*(\S.*)$")


def is_secret_key(key: str) -> bool:
    k = key.strip().strip("\"'").lstrip("-")
    if not k:
        return False
    if k.lower() == "key":
        return True
    return bool(_SECRET_KEY.search(k)) and not _NOT_SECRET.fullmatch(k)     # whole key only


def _redact_token(tok: str) -> str:
    t = _URL_USER.sub(r"\1***@", tok)
    if "://" in t and "?" in t:
        base, _, query = t.partition("?")
        parts = []
        for kv in re.split(r"([&;])", query):
            k, eq, _v = kv.partition("=")
            parts.append(f"{k}=***" if eq and is_secret_key(k) else kv)
        t = base + "?" + "".join(parts)
    elif "=" in t and not t.startswith(("{", "[")):
        k, _, _v = t.partition("=")
        if is_secret_key(k):
            t = f"{k}=***"
    elif "://" not in t and not t.startswith(("{", "[")) and (m := _HEADER.match(t)) and is_secret_key(m[1]):
        t = f"{m[1]}:***"               # header form `x-api-key: v`, `Authorization:Bearer` (R4)
    t = _JSON_KV.sub(lambda m: f"{m[1]}{m[2]}{m[1]}{m[3]}{m[1]}***{m[1]}" if is_secret_key(m[2]) else m[0], t)
    return _SHAPES.sub(lambda m: "Bearer ***" if m[0].lower().startswith("bearer") else "***", t)


URL_QUERY_MARK, URL_FRAGMENT_MARK = "?…", "#…"


def strip_url_params(line: str) -> str:
    """v0.43.4 (B7): the line with each `://` URL's query and fragment replaced by `?…`/`#…` (everything else as
    typed). Quote-aware: outside quotes a URL runs to the next whitespace or quote, inside quotes
    to the closing quote; a `?`/`#` outside a `://` token (a NAME, a path) stays. Linear, one pass, no regex. mll-gui's
    `jobs.mask_url_params` is the same function (a test pins them equal)."""
    text = line
    out, last, k, n, quote = [], 0, 0, len(text), None
    while k < n:
        c = text[k]
        if text.startswith("://", k):
            # 0.43.5 (backlog 161): the URL runs to the end of its shell word (unquoted whitespace), through quotes and
            # escapes (`\"` inside double quotes, `'"'"'` from shlex.quote); the kept part's open quote is closed again
            e, wq, cut, cut_q, mark = k + 3, quote, -1, None, ""
            while e < n:
                ch = text[e]
                if wq is None and ch.isspace():
                    break
                if cut == -1 and ch in "?#":
                    cut, cut_q, mark = e, wq, ch
                if wq:
                    if ch == wq:
                        wq = None
                    elif ch == "\\" and wq == '"':
                        e += 1
                elif ch in "'\"":
                    wq = ch
                elif ch == "\\":
                    e += 1
                e += 1
            e = min(e, n)
            if cut == -1:
                out.append(text[last:e])
            else:
                out.append(text[last:cut] + ("?…" if mark == "?" else "") + ("#…" if "#" in text[cut:e] else "")
                           + (cut_q or ""))
            last = k = e
            quote = None
            continue
        if quote:
            if c == quote:
                quote = None
            elif c == "\\" and quote == '"':
                k += 1
        elif c in "'\"":
            quote = c
        elif c == "\\":
            k += 1
        k += 1
    out.append(text[last:])
    return "".join(out)


def redact_line(line: str) -> tuple[str, bool]:
    """(redacted line, whether it held a secret). A line that cannot be tokenised counts as secret."""
    try:
        toks = split(line)
    except ValueError:
        red = _SHAPES.sub("***", line)
        return red, True
    out = []
    for i, t in enumerate(toks):
        prev = toks[i - 1] if i else ""
        if (prev.startswith("-") and is_secret_key(prev)) or prev.lower().endswith("bearer") \
                or (i == 2 and toks[0] == "set" and is_secret_key(toks[1])):
            out.append("***")
        else:
            out.append(_redact_token(t))
    if out == toks:
        return line, False
    return " ".join(shlex.quote(t) if t != "***" else t for t in out), True


# ---------------------------------------------------------------- history file (review #5)
def history_path() -> Path | None:
    v = os.environ.get("MODELLENS_HISTORY")
    if v is None:   # v0.18.0 (review F14): under MODELLENS_HOME, so tests and trials never write the real one
        return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / "history"
    return Path(v).expanduser() if v.strip() else None


class HistoryFile:
    """Append-only, 0600, never through a symlink. Mode bits are a no-op on Windows."""

    _NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)

    def __init__(self, path):
        p = Path(path)
        if p.is_symlink():
            raise ValueError(f"history file {p} is a symlink; not using it")
        if p.parent.is_symlink():
            raise ValueError(f"history folder {p.parent} is a symlink; not using it")
        if not p.parent.exists():
            p.parent.mkdir(parents=True, mode=0o700)
            os.chmod(p.parent, 0o700)
        elif os.name == "posix" and p.parent.stat().st_mode & 0o022:
            raise ValueError(f"history folder {p.parent} is writable by others; not using it")
        if p.exists() and p.lstat().st_nlink > 1:
            raise ValueError(f"history file {p} has other hard links; not using it")
        fd = os.open(p, os.O_CREAT | os.O_APPEND | os.O_WRONLY | self._NOFOLLOW, 0o600)
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        self.path = p

    def append(self, line: str) -> None:
        fd = os.open(self.path, os.O_APPEND | os.O_WRONLY | self._NOFOLLOW)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(f"\n# {datetime.now(timezone.utc).isoformat(timespec='seconds')}\n"
                    + "".join(f"+{x}\n" for x in line.split("\n")))

    def load(self) -> list[str]:
        """Entries, oldest first (prompt_toolkit FileHistory format)."""
        try:
            text = self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        out, cur = [], []
        for ln in text.splitlines():
            if ln.startswith("+"):
                cur.append(ln[1:])
            elif cur:
                out.append("\n".join(cur))
                cur = []
        if cur:
            out.append("\n".join(cur))
        return out


# ---------------------------------------------------------------- entry
def shell_wanted() -> bool:
    if os.environ.get("MODELLENS_NO_SHELL") == "1" or os.environ.get("TERM") == "dumb":
        return False
    try:
        return sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def print_banner(stream) -> None:
    """v0.24.1: the ModeLLens banner, once, before the greeting; only from `loop` on a terminal (`shell_wanted()`),
    never with MODELLENS_NO_BANNER=1. Width read once here; written to the shell's err stream, like the greeting
    (review R2); amber only on a terminal without NO_COLOR. A closed stderr (`2>&-`: None) is skipped (review R1)."""
    from . import brand
    if stream is None or not brand.banner_wanted():
        return
    text = brand.render(brand.terminal_columns(), brand.color_mode(stream))
    try:
        stream.write(text)
        stream.flush()
    except (OSError, ValueError, AttributeError):
        pass


def run_interactive() -> int:
    """`mll` with no arguments on a terminal."""
    from .service import ModelLens
    try:
        lens = ModelLens(os.environ.get("MODELLENS_DB", "modellens.db"))
    except Exception as exc:  # noqa: BLE001
        click.echo(f"error: cannot open the catalog: {type(exc).__name__}: {exc}", err=True)
        return 1
    from .cli import report_cleaning
    report_cleaning(lens)                  # v0.43.3: the start-up cleaning's line
    return Shell(lens).loop()


def _clean(text: str, n: int = 40) -> str:
    text = "".join(c for c in str(text) if not unicodedata.category(c).startswith("C"))
    return text[:n]


class Shell:
    def __init__(self, lens, group=None, out=None, err=None):
        if group is None:
            from .cli import main as group
        self.lens = lens
        self.group = group
        self.out = out if out is not None else sys.stdout
        self.err = err if err is not None else sys.stderr
        self.selected: str | None = None
        self.selected_name = ""
        self.options: dict[str, str] = {}
        self.done = False
        self.exit_code = 0
        self.handle_sigint = True
        self.ids: list[str] = []
        self.names: list[str] = []
        self.job_ids: list[str] = []
        self.history_lines: list[str] = []
        self.history_file: HistoryFile | None = None
        self._last_filled: list[tuple[str, str]] = []
        self._guide: str | None = None

        self.confirm = None          # v0.16.0: set by loop() on a terminal; plugins may ask before paid requests
        self.interactive = False     # v0.36.0: set by loop on a terminal; `chat`'s loop runs only then
        path = history_path()
        if path is not None:
            try:
                self.history_file = HistoryFile(path)
                self.history_lines = self.history_file.load()[-1000:]
            except (OSError, ValueError) as exc:
                self._say(f"history disabled: {exc}")

    # ---------------------------------------------------------------- output
    @contextlib.contextmanager
    def _streams(self):
        if self.out is sys.stdout and self.err is sys.stderr:
            yield
            return
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            yield

    def _say(self, msg: str, err: bool = True) -> None:
        with self._streams():
            click.echo(msg, err=err)

    def _error(self, msg: str, code: int = 1) -> int:
        self._say(f"error: {msg}")
        return code

    def prompt_text(self) -> str:
        if self.selected:
            return f"mll ({_clean(self.selected_name or self.selected)}) > "
        return "mll > "

    # ---------------------------------------------------------------- history
    def record(self, line: str) -> None:
        """An accepted interactive line: shown redacted by `history`; written to the file only without a secret."""
        if is_bang(line):   # v0.14.0 (review R2): other programs' secrets escape redact_line; never in the file
            rest = strip_url_params(line.lstrip()[1:])          # v0.43.4 (B7)
            self.history_lines.append("!" + (redact_line(rest)[0] if rest.strip() else rest))
            return
        # v0.43.4 (B7, re-check minor b): URL queries and fragments are stripped first, so a line whose only secret was
        # in one is written stripped; any other secret (an option, a key shape, a header) still keeps it out of the file
        try:                # 0.43.5: a line that cannot be tokenised as typed stays out of the file (the mask now
            split(line)     # closes a quote it cut, which would otherwise make it tokenisable)
            typed_ok = True
        except ValueError:
            typed_ok = False
        line = strip_url_params(line)
        red, secret = redact_line(line)
        secret = secret or not typed_ok
        self.history_lines.append(red)
        if not secret and self.history_file is not None:
            try:
                self.history_file.append(line)
            except OSError as exc:
                self._say(f"history not written: {exc}")

    # ---------------------------------------------------------------- caches (completion reads only these)
    def refresh_cache(self) -> None:
        try:
            rows = self.lens.store.list()
            self.ids = [r["id"] for r in rows]
            self.names = sorted({r["name"] for r in rows if r.get("name")})
            if "job" in self.group.commands:
                self.job_ids = [r["id"] for r in self.lens.store.execute(
                    "SELECT id FROM jobs ORDER BY created_at DESC LIMIT 500")]
        except Exception:  # noqa: BLE001 — a cache refresh never breaks the shell
            pass

    # ---------------------------------------------------------------- running lines
    def execute(self, line: str) -> int:
        line = line.strip()
        if not line or line.startswith("#"):
            return 0
        if line.startswith("!"):                  # v0.14.0: the rest goes to the OS shell unparsed
            return self._bang(line[1:])
        try:
            argv = split(line)
        except ValueError as exc:
            return self._error(f"cannot parse the line: {exc}", 2)
        return self.execute_argv(argv)

    def execute_argv(self, argv: list[str]) -> int:
        if not argv:
            return 0
        name, rest = argv[0], argv[1:]
        with self._streams():
            if name in ("exit", "quit"):
                self.done = True
                return 0
            if argv == ["show", "options"]:
                return self._show_options()
            if argv == ["show", "options", "--all"]:             # v0.30.1: the exact form only (test_AT14)
                return self._show_options(everything=True)
            if name in ("version", "-V", "--version"):            # the global --version, as one-shot (v0.9.1)
                if len(argv) > 1:
                    return self._error("`version` takes no arguments", 2)
                return self._invoke(["--version"])
            handler = {"use": self._use, "back": self._back, "set": self._set, "unset": self._unset,
                       "help": self._help, "?": self._help, "--help": self._help, "-h": self._help,
                       "history": self._history,
                       "clear": self._clear}.get(name)
            if handler:
                return handler(rest)
            if name in ("shell", "serve") or name.startswith("-"):
                hint = " (global options are read at shell start: `mll --db FILE shell`)" if name.startswith("-") \
                    else ""
                return self._error(f"`{name}` is not available inside the shell{hint}", 2)
            argv = self.expand_argv(argv)
            if self._guide:                                      # v0.30.1: never filled; one line, not click's error
                click.echo(self._guide, err=True)
                return 2
            for k, v in self._last_filled:
                click.echo(f"(session: --{k} {v})", err=True)
            code = self._invoke(argv)
            if not self.done:
                self._after_command()
            return code

    def expand(self, line: str) -> list[str]:
        return self.expand_argv(split(line))

    def expand_argv(self, argv: list[str]) -> list[str]:
        """Fill the selected model and session options (review #8: click's own parsing)."""
        from click.core import ParameterSource
        self._last_filled = []
        self._guide = None
        name, rest = argv[0], list(argv[1:])
        cmd = self.group.commands.get(name)
        row = row_for(self.group, name)
        if cmd is None or row is None:
            return list(argv)
        head = [name]
        # v0.30.1: a group descends one level to its subcommand's own row (SUB_TABLE)
        if isinstance(cmd, click.Group):
            if not rest or rest[0] not in cmd.commands:
                return list(argv)
            sub = rest[0]
            row = row_for(self.group, name, sub)
            if row is None:
                return list(argv)
            cmd, head, rest = cmd.commands[sub], [name, sub], rest[1:]
        try:
            ctx = cmd.make_context(" ".join(head), list(rest), resilient_parsing=True, obj=self.lens)
        except Exception:  # noqa: BLE001 — the real run reports the error
            return list(argv)
        given = lambda p: ctx.get_parameter_source(p.name) == ParameterSource.COMMANDLINE  # noqa: E731
        pre: list[str] = []
        if row.options:
            for key, val in self.options.items():
                if key in SESSION_SETTINGS:       # a setting never becomes an option
                    continue
                p = _option(cmd, key)
                if p is not None and not given(p):
                    pre.append(f"--{key}={val}")
                    self._last_filled.append((key, val))
        fill: list[str] = []
        args = [p for p in cmd.params if isinstance(p, click.Argument)]
        if row.guide and "--help" not in rest and any(p.name == row.guide and p.required and not given(p)
                                                      for p in args):
            sel = self.lens.store.get(self.selected) if self.selected else None
            self._guide = guide_line(head, rest, cmd, row.guide, self.selected, sum(1 for p in args if given(p)),
                                     kind=getattr(getattr(sel, "target", None), "kind", None))
        if row.model_param and self.selected:
            if sum(1 for p in args if given(p)) < sum(1 for p in args if p.required):
                fill = [self.selected]
            elif row.fill_unless and not any(given(p) for p in args if p.name == row.model_param) and not any(
                    given(p) for p in cmd.params if p.name in row.fill_unless):
                fill = [self.selected]
        return [*head, *pre, *fill, *rest]

    def _invoke(self, argv: list[str]) -> int:
        """Run one command line through the click group; map every outcome to an exit code (review #4)."""
        try:
            from . import cli, hooks
            tok = hooks.SHELL_CONFIRM.set(self.confirm)
            stok = cli.IN_SHELL.set(True)                                      # v0.22.0: `remove`'s consent rule
            ptok = cli.PROGRESS_SETTING.set(self.options.get("progress"))     # v0.19.1: `set progress <level>`
            gtok = cli.GUARDRAIL_LEVEL_SETTING.set(self.options.get("guardrail-level"))     # v0.20.0
            itok = cli.SHELL_INTERACTIVE.set(self.interactive)                # v0.36.0: `chat`'s loop
            try:
                with self._sigint():
                    rv = self.group.main(argv, prog_name="mll", standalone_mode=False, obj=self.lens)
            finally:
                cli.SHELL_INTERACTIVE.reset(itok)
                cli.GUARDRAIL_LEVEL_SETTING.reset(gtok)
                cli.PROGRESS_SETTING.reset(ptok)
                cli.IN_SHELL.reset(stok)
                hooks.SHELL_CONFIRM.reset(tok)
            return rv if isinstance(rv, int) and not isinstance(rv, bool) else 0
        except click.UsageError as exc:
            if exc.ctx is not None and exc.ctx.command is self.group:
                # group-level (unknown command): one-shot's "Try 'mll --help'" does not work in the shell (v0.9.1)
                click.echo(f"Error: {exc.format_message()}\nType `help` or `?` to list the commands.", err=True)
            else:
                exc.show()              # command-level hints (`Try 'mll show --help'`) work in the shell too
            return exc.exit_code
        except click.ClickException as exc:
            exc.show()
            return exc.exit_code
        except (click.Abort, KeyboardInterrupt):
            self._after_interrupt()
            return 130
        except SystemExit as exc:
            if exc.code is None:
                return 0
            if isinstance(exc.code, int):
                return exc.code
            click.echo(str(exc.code), err=True)
            return 1
        except Exception as exc:  # noqa: BLE001 — one line, the shell stays alive
            click.echo(f"error: {type(exc).__name__}: {str(exc).splitlines()[0] if str(exc) else ''}", err=True)
            return 1

    def _after_command(self) -> None:
        if self.selected and self.lens.store.get(self.selected) is None:
            click.echo(f"the selected model {self.selected} no longer exists; selection cleared", err=True)
            self.selected, self.selected_name = None, ""
        self.refresh_cache()

    # ---------------------------------------------------------------- Ctrl-C (review #1, #5, #9, #11)
    @contextlib.contextmanager
    def _sigint(self):
        if not self.handle_sigint or threading.current_thread() is not threading.main_thread():
            yield
            return
        jobs = self.lens.jobs
        before = jobs.flag_ids()
        state = {"requested": False}

        def handler(signum, frame):
            # no store access, no locks, no buffered writes here: the main thread may hold the store lock
            if state["requested"]:
                raise KeyboardInterrupt
            try:
                new = jobs.flag_ids() - before
            except RuntimeError:          # the flag dict changed size mid-copy
                new = set()
            if not new:
                raise KeyboardInterrupt
            jobs.request_cancel(new)
            state["requested"] = True
            try:
                os.write(2, b"\ncancelling... (Ctrl-C again to interrupt)\n")
            except OSError:
                pass
        old = signal.signal(signal.SIGINT, handler)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, old)

    def _after_interrupt(self) -> None:
        with self._streams():
            store = self.lens.store
            # the heartbeat thread holds the lock for a moment every 30 s: only a lock that stays held is stuck (R2)
            if not store._lock.acquire(timeout=2):
                click.echo("the catalog lock was left held by the interrupt; restart the shell", err=True)
                self.done, self.exit_code = True, 1
                return
            store._lock.release()
            try:
                live = store.live_jobs()
            except Exception:  # noqa: BLE001
                live = []
            for j in live:
                store.update_job(j["id"], status="interrupted", message="interrupted in the shell (Ctrl-C)")
            if live:
                click.echo("interrupted these jobs (restart the shell if a worker may still be running):", err=True)
                for j in live:
                    where = self.lens.output_dir / j["profile_id"] if j.get("profile_id") else "-"
                    click.echo(f"  {j['id']}  {j['modifier']}  output: {where}", err=True)
            click.echo("interrupted", err=True)


    # ---------------------------------------------------------------- `!<command>` (v0.14.0)
    def _bang(self, cmd: str) -> int:
        """Run `cmd` with $SHELL -c in the current directory, as the user, in a child process (nothing persists).
        Its output streams as it arrives; a non-zero status or a signal is reported. Ctrl-C reaches the child through
        the terminal (same foreground process group); the mll shell only notes it (DEVELOPMENT)."""
        import subprocess
        if not cmd.strip():
            self._say(BANG_USAGE)
            return 2
        for st in (self.out, self.err):
            try:
                st.flush()
            except (AttributeError, OSError, ValueError):
                pass
        try:          # inherit the real file descriptors (terminal, file or pipe): `!less`, colours (review R6)
            fds = (self.out.fileno(), self.err.fileno())
        except (AttributeError, OSError, ValueError):
            fds = None
        state = {"sigint": False}
        main_thread = self.handle_sigint and threading.current_thread() is threading.main_thread()

        def on_sigint(signum, frame):
            state["sigint"] = True              # a flag only: no store, no lock, no output (DEVELOPMENT)

        old = signal.signal(signal.SIGINT, on_sigint) if main_thread else None
        try:
            try:
                proc = subprocess.Popen([os_shell(), "-c", cmd], close_fds=True,   # cwd inherited (review F13)
                                        stdout=fds[0] if fds else subprocess.PIPE,
                                        stderr=fds[1] if fds else subprocess.PIPE)
            except (OSError, ValueError) as exc:          # missing shell, NUL byte, unencodable (review R9)
                self._say(f"error: cannot run the command: {exc}")
                return 127
            readers = [] if fds else [self._pump(proc.stdout, self.out), self._pump(proc.stderr, self.err)]
            rc = proc.wait()
            import time
            deadline = time.monotonic() + 1.0   # a background grandchild may keep a pipe open: one shared second (F6)
            for t in readers:
                t.join(max(0.0, deadline - time.monotonic()))
        finally:
            if main_thread:
                signal.signal(signal.SIGINT, old)
        if rc < 0:
            try:
                name = signal.Signals(-rc).name
            except ValueError:
                name = str(-rc)
            self._say(f"terminated by signal {name}")
            return 128 - rc
        if rc:
            self._say(f"exit status {rc}")
        return rc

    @staticmethod
    def _pump(pipe, stream) -> threading.Thread:
        """Copy a child's pipe to `stream` chunk by chunk, decoding UTF-8 across chunk boundaries."""
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")(errors="replace")

        def run():
            try:
                while True:
                    chunk = os.read(pipe.fileno(), 65536)
                    if not chunk:
                        break
                    stream.write(dec.decode(chunk))
                    stream.flush()
                stream.write(dec.decode(b"", final=True))
            except (OSError, ValueError):
                pass
        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    # ---------------------------------------------------------------- verbs
    def _select(self, pid: str) -> int:
        name = next((r["name"] for r in self.lens.store.list() if r["id"] == pid), "") or pid
        self.selected, self.selected_name = pid, name
        click.echo(f"selected {pid} ({_clean(name, 80)})")
        return 0

    def _use(self, args: list[str]) -> int:
        """Precedence lookups: id, name, path. More than one distinct match selects nothing (review #7, #12)."""
        if len(args) != 1:
            return self._error("usage: use <id|name|path>", 2)
        q = args[0]
        store = self.lens.store
        rows = store.list()
        cands: dict[str, str] = {}
        p = store.get(q)
        if p is not None:
            cands[p.id] = f"id    {p.id}"
        for r in rows:
            if r["name"] == q:
                cands.setdefault(r["id"], f"name  {r['id']}  {r['location']}")
        new_path = None
        path = Path(q).expanduser()
        if path.exists():
            loc = os.path.abspath(path)
            at = [r for r in rows if r["location"] == loc]
            for r in at:
                cands.setdefault(r["id"], f"path  {r['id']}  {r['location']}")
            if not at:
                new_path = loc
        if new_path and cands:
            click.echo(f"`{q}` matches several things; nothing selected:", err=True)
            for v in cands.values():
                click.echo(f"  {v}", err=True)
            click.echo(f"  path  {new_path} (not catalogued)", err=True)
            return 1
        if len(cands) > 1:
            click.echo(f"several models match `{q}`; nothing selected (use the id):", err=True)
            for v in cands.values():
                click.echo(f"  {v}", err=True)
            return 1
        if len(cands) == 1:
            return self._select(next(iter(cands)))
        if new_path:
            try:
                ps = self.lens.scan(new_path)
            except Exception as exc:  # noqa: BLE001
                return self._error(f"scan failed: {exc}")
            self.refresh_cache()
            if len(ps) == 1:
                return self._select(ps[0].id)
            if not ps:
                return self._error(f"no model found in {new_path}")
            click.echo(f"several models found in {new_path}; nothing selected (use one id):", err=True)
            for x in ps:
                click.echo(f"  {x.id}  {x.target.location}", err=True)
            return 1
        from . import cli              # v0.19.1: a unique ID prefix, after id, name and path found nothing
        pid, rows = cli.match_model_id(store, q)
        if pid is not None:
            return self._select(pid)
        if rows:
            for ln in cli.ambiguous_lines(q, rows):
                click.echo(ln, err=True)
            return 1
        return self._error(f"no model, name or path `{q}`")

    def _back(self, args: list[str]) -> int:
        self.selected, self.selected_name = None, ""
        return 0

    @staticmethod
    def _key(raw: str) -> str:
        return raw.lstrip("-").replace("_", "-").lower()

    def _set(self, args: list[str]) -> int:
        key = self._key(args[0]) if args else ""
        if key in SESSION_SETTINGS and len(args) < 2:
            allowed = SESSION_SETTINGS[key]
            return self._error(f"usage: set {key} {'|'.join(allowed)} (allowed: {', '.join(allowed)})", 2)
        if len(args) < 2:
            return self._error("usage: set <key> <value>", 2)
        if is_secret_key(args[0]) or is_secret_key(key):
            return self._error("secrets are never session options; set $MODELLENS_API_KEY before starting "
                               "the shell", 2)
        if key in SESSION_SETTINGS:
            allowed = SESSION_SETTINGS[key]
            if key == "guardrail-level" and args[1:] == ["3"]:
                from .detectors.endpoint import LEVEL3_REFUSED
                return self._error(f"{LEVEL3_REFUSED} (allowed: {', '.join(allowed)})", 2)
            if len(args) != 2 or args[1].lower() not in allowed:
                return self._error(f"usage: set {key} {'|'.join(allowed)} (allowed: {', '.join(allowed)})", 2)
            self.options[key] = args[1].lower()
            click.echo(f"{key} => {self.options[key]}")
            return 0
        if key not in SESSION_KEYS:
            return self._error(f"`{args[0]}` cannot be a session option; allowed: "
                               f"{', '.join((*SESSION_KEYS, *SESSION_SETTINGS))}", 2)
        self.options[key] = " ".join(args[1:])
        click.echo(f"{key} => {self.options[key]}")
        return 0

    def _unset(self, args: list[str]) -> int:
        if len(args) != 1:
            return self._error("usage: unset <key>", 2)
        self.options.pop(self._key(args[0]), None)
        return 0

    def _show_options(self, everything: bool = False) -> int:
        """v0.30.1: one line per settable key: key, value (or -), the commands it applies to. With a
        selected model (and not --all), only keys that apply to a command usable on its kind."""
        with self._streams():
            kind = None
            if self.selected and not everything:
                p = self.lens.store.get(self.selected)
                kind = getattr(getattr(p, "target", None), "kind", None) if p is not None else None
            head = f"selected model: {self.selected or '-'}"
            click.echo(head + (f"  (filtered for {kind})" if kind else ""))
            lines = []
            for k in (*SESSION_KEYS, *SESSION_SETTINGS):
                users = self._key_users(k, kind)
                if kind and not users:
                    continue
                v = self.options.get(k, "-")
                lines.append(f"  {k:<15} {v:<24} applies to: {', '.join(users) or '-'}")
            for ln in lines:
                click.echo(ln)
        return 0

    def _key_users(self, key: str, kind: str | None = None) -> list[str]:
        """The commands a session key or setting reaches; with `kind`, only commands usable on that model kind. The one
        computation behind `show options` and `help set` (v0.45.2, backlog 75)."""
        usable = lambda r: kind is None or r.kinds is None or kind in r.kinds  # noqa: E731
        if key == "progress":                # v0.19.1: a setting; reaches every command with -v/-q
            by_name = {n: r for n, _, r in _rows(self.group)}
            return [n for n in progress_commands(self.group) if n not in by_name or usable(by_name[n])]
        if key == "guardrail-level":         # v0.20.0: a setting; probe only
            return ["probe"] if kind in (None, "endpoint") else []
        return [n for n, c, r in _rows(self.group) if usable(r) and r.options and _option(c, key)]

    def _set_help(self) -> None:
        """`help set` (v0.30.3): one line per key with what it is for and the commands it reaches (all kinds)."""
        click.echo("\nSession options (added as --<key> to the commands that take it):")
        for k in SESSION_KEYS:
            users = self._key_users(k)
            click.echo(f"  {k:<15} {KEY_HELP[k]}; used by: {', '.join(users) or '- (no loaded command)'}")
        click.echo("\nSettings (session state; nothing is added to the command line):")
        for k, allowed in SESSION_SETTINGS.items():
            users = self._key_users(k)
            click.echo(f"  {k:<15} {'|'.join(allowed)}: {KEY_HELP[k]}; used by: {', '.join(users)}")

    def _help(self, args: list[str]) -> int:
        if args and args[0] in ("help", "?", "--help", "-h"):    # help of help is the list (no recursion, R1)
            args = []
        if args and args[0] in ("-V", "--version"):
            args = ["version"]
        if args:
            if args[0] in VERBS or args[0] == "options":
                for k, v in VERB_HELP.items():
                    if args[0] in k.replace("|", " ").split():
                        click.echo(f"{k}: {v}")
                if args[0] == "set":
                    self._set_help()
                return 0
            return self.execute_argv([args[0], "--help"])
        from . import cli              # v0.19.1: Core, then one group per loaded plugin, then the shell's verbs
        first = True
        for head, rows in cli.command_groups(self.group):
            if not rows:
                continue
            click.echo(("" if first else "\n") + f"{head}:")
            first = False
            for n, cmd, drop in rows:
                row = row_for(self.group, n)
                tags = []
                if row and row.model_param:
                    tags.append("(uses the selected model)")
                if n in ("shell", "serve"):
                    tags.append("(not inside the shell)")
                click.echo(f"  {n:<12} {cli.short_help(cmd, 60, drop):<60} {' '.join(tags)}".rstrip())
        click.echo("\nShell:")
        for v, text in VERB_HELP.items():
            click.echo(f"  {v:<22} {text}")
        return 0

    def _history(self, args: list[str]) -> int:
        for i, ln in enumerate(self.history_lines[-200:], 1):
            click.echo(f"{i:>4}  {ln}")
        return 0

    def _clear(self, args: list[str]) -> int:
        if getattr(self.out, "isatty", lambda: False)():
            self.out.write("\033[2J\033[H")
            self.out.flush()
        return 0

    # ---------------------------------------------------------------- scripts (review #13)
    def run_file(self, path: str) -> int:
        try:
            text = Path(path).expanduser().read_text(encoding="utf-8")
        except OSError as exc:
            return self._error(f"cannot read {path}: {exc}", 2)
        return self.run_lines(text.splitlines())

    def run_lines(self, lines) -> int:
        """Parse every line first (an unbalanced quote runs nothing), then run in order, stop on the first error."""
        parsed: list[list[str] | str] = []
        for n, raw in enumerate(lines, 1):
            s = raw.strip()
            if not s or s.startswith("#"):
                continue
            if s.startswith("!"):                 # v0.14.0: the OS shell parses it, at its turn
                parsed.append(s)
                continue
            try:
                parsed.append(split(s))
            except ValueError as exc:
                return self._error(f"line {n}: cannot parse: {exc}; nothing was run", 2)
        for argv in parsed:
            code = self._bang(argv[1:]) if isinstance(argv, str) else self.execute_argv(argv)
            if self.done:
                return self.exit_code
            if code:
                return code
        return 0

    # ---------------------------------------------------------------- the interactive loop
    def loop(self, backend: str = "auto", pt_input=None, pt_output=None) -> int:
        wanted = shell_wanted()      # a terminal on both ends: never in `mll shell -r` or piped input (review m5)
        if wanted:
            print_banner(self.err)
        self.refresh_cache()
        if wanted:
            self.confirm = lambda question: click.confirm(question, default=False, err=True)
            self.interactive = True
        session = None
        if backend in ("auto", "prompt_toolkit"):
            try:
                from prompt_toolkit import PromptSession
                session = PromptSession(history=_pt_history(self), completer=make_completer(self),
                                        complete_while_typing=False, input=pt_input, output=pt_output)
            except ImportError:
                if backend == "prompt_toolkit":
                    raise
        if session is None:
            self._say("plain input, no completion" if backend == "input"
                      else "prompt_toolkit is not available: plain input, no completion")
        self._say("ModelLens shell: `help` lists commands, `use <model>` selects one, Ctrl-D exits.")
        while not self.done:
            try:
                line = session.prompt(self.prompt_text()) if session else input(self.prompt_text())
            except KeyboardInterrupt:
                if session is None:
                    self._say("", err=False)        # input() leaves the cursor after ^C (R10)
                continue
            except EOFError:
                break
            if not line.strip():
                continue
            self.record(line)
            try:
                code = self.execute(line)
            except KeyboardInterrupt:              # outside a click command: `use <path>` scanning, refresh (R1)
                self._after_interrupt()
                code = 130
            if code == 130:
                self._say("")
        return self.exit_code


VERB_HELP = {
    "use <id|name|path>": "select a model by its MODEL_ID (or a unique prefix of at least 4 characters), name or "
                          "path (a new path is scanned first); commands then use it",
    "back": "clear the selection",
    "set <key> <value>": "set a session option or a setting (progress, guardrail-level); `help set` lists every "
                         "key, what it is for and the commands it reaches",
    "unset <key>": "remove a session option or setting (`unset progress`: back to the default)",
    "show options": "the selection and the session options, with the commands they fill",
    "help | ? [command]": "this list, or a command's --help",
    "version": "the version of modellens and its loaded plugins (as `mll --version`)",
    "history": "recent lines, earlier sessions included (lines with secrets are shown redacted and never saved; "
               "`!` lines are never saved)",
    "clear": "clear the screen",
    "! <command>": "run an OS command with $SHELL -c in the current directory, e.g. `!ls -la`; Ctrl-C stops it, not "
                   "the shell; a non-zero exit status is shown (and stops a resource file). Each command is its own "
                   "child process, so `!cd` and `!export` do not persist: `!export MODELLENS_API_KEY=...` does not give "
                   "mll a key (set it before starting mll). `!` lines are never saved to the history file.",
    "exit | quit | Ctrl-D": "leave the shell",
}


# ---------------------------------------------------------------- completion (review #7, #11)
def _paths(cur: str, limit: int = 200, scan_cap: int = 20000) -> list[str]:
    expanded = os.path.expanduser(cur)
    d, base = os.path.split(expanded)
    out = []
    try:
        with os.scandir(d or ".") as it:
            for i, e in enumerate(it):
                if i >= scan_cap or len(out) >= limit:
                    break
                if not e.name.startswith(base) or (e.name.startswith(".") and not base.startswith(".")):
                    continue
                try:
                    isdir = e.is_dir()
                except OSError:
                    isdir = False
                out.append(os.path.join(d, e.name) + (os.sep if isdir else ""))
    except OSError:
        return []
    return sorted(out)


def _value_option(cmd, tok: str):
    for p in cmd.params:
        if isinstance(p, click.Option) and tok in p.opts + p.secondary_opts:
            return None if (p.is_flag or p.count) else p
    return None


def _word_start(text: str) -> int:
    """Index in the raw text where the last word starts (quotes included)."""
    start, quote, in_word = 0, "", False
    for i, c in enumerate(text):
        if quote:
            if c == quote:
                quote = ""
            continue
        if c.isspace():
            in_word = False
            continue
        if not in_word:
            start, in_word = i, True
        if c in "'\"":
            quote = c
    return start


def completions(shell: Shell, text: str) -> list[tuple[str, int]]:
    """(replacement, start offset) pairs for the text before the cursor. Reads only the shell's caches."""
    open_quote = ""
    try:
        toks = split(text)
    except ValueError:                       # inside an open quote: complete the quoted word (R3)
        for q in ("'", '"'):
            try:
                toks = split(text + q)
                open_quote = q
                break
            except ValueError:
                continue
        else:
            return []
    trailing = not open_quote and (not text or text[-1].isspace())
    cur = "" if trailing else toks[-1]
    done = toks if trailing else toks[:-1]
    start = 0 if trailing else -(len(text) - _word_start(text))    # measured on the raw text
    pick = lambda items: [(x, start) for x in items if x.startswith(cur)]  # noqa: E731
    quoted = lambda xs: [(shlex.quote(x) if (open_quote or shlex.quote(x) != x) else x, start)  # noqa: E731
                         for x in xs]
    models = lambda: pick(shell.ids) + pick(shell.names)  # noqa: E731
    group = shell.group
    if text.lstrip().startswith("!"):         # v0.14.0: file paths, the command word too
        if not done:
            return [("!", start)] if cur == "!" else [("!" + x, start) for x in _paths(cur[1:])]
        return quoted(_paths(cur))
    if not done:
        return [(x + " ", start) for x in sorted(set(group.commands) | set(VERBS)) if x.startswith(cur)]
    name = done[0]
    if name == "use":
        return models() + quoted(_paths(cur)) if len(done) == 1 else []
    if name in ("set", "unset"):
        if len(done) == 2 and name == "set" and done[1] in SESSION_SETTINGS:
            return pick(SESSION_SETTINGS[done[1]])
        return pick((*SESSION_KEYS, *SESSION_SETTINGS)) if len(done) == 1 else []
    if name in ("help", "?"):
        return pick(sorted(set(group.commands) | set(VERBS))) if len(done) == 1 else []
    cmd = group.commands.get(name)
    if cmd is None:
        return []
    row = row_for(group, name) or Row(None, "")
    if isinstance(cmd, click.Group):          # a group's subcommands
        if len(done) == 1:
            return [(x + " ", start) for x in sorted(cmd.commands) if x.startswith(cur)]
        sub = cmd.commands.get(done[1])
        if sub is None:
            return []
        cmd, done = sub, [f"{name} {done[1]}", *done[2:]]
    if name == "show" and len(done) == 1 and not cur.startswith("-"):
        return pick(["options"]) + models()
    if cur.startswith("--") and "=" in cur:   # --opt=value (R3)
        oname, _, val = cur.partition("=")
        opt = _value_option(cmd, oname)
        if opt is not None and isinstance(opt.type, click.Choice):
            return [(f"{oname}={c}", start) for c in opt.type.choices if str(c).startswith(val)]
        if opt is not None and (opt.name in row.paths or isinstance(opt.type, click.Path)):
            return [(f"{oname}={x}", start) for x, _ in quoted(_paths(val))]
        return []
    if cur.startswith("-"):
        opts = [o for p in cmd.params if isinstance(p, click.Option) for o in p.opts + p.secondary_opts]
        return pick(sorted(set(opts + ["--help"])))
    prev = done[-1] if len(done) > 1 else ""
    opt = _value_option(cmd, prev) if prev.startswith("-") else None
    if opt is not None:
        if isinstance(opt.type, click.Choice):
            return pick([str(c) for c in opt.type.choices])
        if opt.name in row.paths or isinstance(opt.type, click.Path):
            return quoted(_paths(cur))
        return []
    pos, skip = 0, False
    for t in done[1:]:
        if skip:
            skip = False
            continue
        if t.startswith("-"):
            skip = "=" not in t and _value_option(cmd, t) is not None
            continue
        pos += 1
    args = [p for p in cmd.params if isinstance(p, click.Argument)]
    if pos >= len(args):
        if not args or args[-1].nargs != -1:
            return []
        pos = len(args) - 1                   # v0.22.0: every further position belongs to a nargs=-1 argument
    a = args[pos]
    res = []
    if a.name == row.model_param or a.name in row.models:
        res += pick(shell.ids) if row.ids_only else models()
    if a.name in row.jobs:
        res += pick(shell.job_ids)
    if a.name in row.paths or isinstance(a.type, click.Path):
        res += quoted(_paths(cur))
    return res


def make_completer(shell: Shell):
    from prompt_toolkit.completion import Completer, Completion

    class ShellCompleter(Completer):
        def get_completions(self, document, complete_event):
            for text, start in completions(shell, document.text_before_cursor):
                yield Completion(text, start_position=start, display=text.strip() or text)
    return ShellCompleter()


def _pt_history(shell: Shell):
    from prompt_toolkit.history import History

    class ShellHistory(History):
        def load_history_strings(self):
            entries = shell.history_file.load() if shell.history_file is not None else []
            yield from reversed(entries)

        def store_string(self, string: str) -> None:
            pass        # Shell.record writes (and withholds secret lines) for both backends
    return ShellHistory()
