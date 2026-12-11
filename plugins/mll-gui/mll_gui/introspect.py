# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Forms from the CLI's own command tree. Nothing here is a list of commands:
groups, commands and params come from `plugin_api.command_tree`; only the GUI's own rules are named here (which
commands it never runs, which flags its flows set)."""
from __future__ import annotations

import re

# commands the GUI never runs: a second server, the shell, itself; `!` exists only in the shell
EXCLUDED = {"serve": "a network server: use the terminal", "shell": "the interactive shell: use the terminal",
            "gui": "this GUI", "!": "shell only",
            # 0.8.0: owned by the model's Chat tab (plan → confirm → a server-side session)
            "chat": "owned by the Chat tab: open the model and use its Chat tab (key 8)",
            "key": "the old name of `keys` (hidden)"}
SECRET_REASON = "takes a secret: use the terminal"
# flags the flows set: never ordinary fields, refused when a client sends them
FLOW_OWNED = ("yes", "force", "dry_run", "plan_only")
REMOVE = ("remove",)
# 0.2.1 (to review B2): params the GUI never renders and refuses (403) when a client
# sends them, by command path. `show -o FILE [--overwrite]` writes or replaces a file; `--format` (stdout) stays
WRITE_REASON = "writing files from the GUI is not offered; use the terminal"
# core 0.35.0: multi-target probes are terminal-only (a file path chosen in a form is
# outside the GUI's path rules); URL|NAME stays required in the probe form (`REQUIRED_ARGS`)
TARGETS_REASON = ("a targets list is planned in New analysis → List (one key per host), never as a form value "
                  "(or in the terminal: `mll probe --targets FILE`)")      # 0.7.0
# 0.34.2 (core 0.53.0): `drift --every` runs until Ctrl-C (it would hold the run slot forever); delivery
# targets and the schedule listing stay terminal choices in 0.53.0
EVERY_REASON = "drift --every runs until Ctrl-C: start it from a terminal (`mll drift --all --every 6h`)"
NOTIFY_REASON = "alert delivery targets (--notify) are a terminal choice: use the terminal"
SCHEDULES_REASON = "the --every schedules are listed in the terminal: `mll drift --schedules`"
REFUSED_PARAMS = {("show",): {"o": WRITE_REASON, "overwrite": WRITE_REASON},
                  ("probe",): {"targets": TARGETS_REASON, "parallel": TARGETS_REASON, "host_interval": TARGETS_REASON,
                               "same_key": TARGETS_REASON},
                  ("drift",): {"every": EVERY_REASON, "notify": NOTIFY_REASON, "notify_required": NOTIFY_REASON,
                               "schedules": SCHEDULES_REASON,
                               # 0.35.0 (core 0.54.0): --no-chat-check goes only with --every (refused above)
                               "no_chat_check": EVERY_REASON}}
REQUIRED_ARGS = {("probe",): {"base_url"}}
# F1: a request command whose history view sends no request runs through /api/run when this flag is
# ticked, with only these parameters (anything that would make it send is refused)
# owner (2026-11-29): keyless lookups run at once, without a plan (DNS + RDAP only, no credential, capped by the
# command's own --max-requests)
DIRECT_RUN = frozenset({("endpoints", "lookup")})
HISTORY_RUN = {("drift",): ("show_history", frozenset({"pid", "show_history", "limit", "as_json", "verbose", "quiet"}))}
_TOKEN = re.compile(r"[A-Z0-9_]+")


def is_model_id(metavar) -> bool:
    """Revision n2: MODEL_ID as a token of the metavar (CHILD_MODEL_ID, [PARENT_MODEL_ID], URL|MODEL_ID|PATH)."""
    if not metavar:
        return False
    return any(t == "MODEL_ID" or t.endswith("_MODEL_ID") for t in _TOKEN.findall(str(metavar)))


def find(tree: list, path) -> dict | None:
    """The command entry for `path` (a list of names), or None."""
    if not isinstance(path, list) or not path or not all(isinstance(p, str) for p in path):
        return None
    for g in tree:
        for c in g["commands"]:
            if c["path"] == path:
                return c
    return None


# 0.19.0: the writing `prompts` subcommands belong to the Prompt sets view (typed confirm, the
# server's own file); Advanced and the palette never run them
EXCLUDED_SUB = {("keys", "bind"): "a key's hosts are ticked in New analysis → Probe all, or `mll keys bind` in the terminal",
                ("keys", "unbind"): "a key's hosts are unticked in New analysis → Probe all, or `mll keys unbind` in the terminal",
                ("prompts", "import"): "owned by the Prompt sets view (#/prompts)",
                ("prompts", "remove"): "owned by the Prompt sets view (#/prompts)",
                ("prompts", "new"): "owned by the Prompt sets view (#/prompts)",
                # 0.19.3 (backlog 176): mll-proxy's listener runs until Ctrl-C and would hold the run slot; 0.20.0: the
                # Proxy view starts it in a slot of its own and owns removal (dry run → typed count → confirm)
                ("proxy", "run"): "start it in Monitor → Proxy (#/monitor/proxy) or the terminal",
                ("proxy", "remove"): "owned by Monitor → Proxy (#/monitor/proxy)",
                # 0.34.2 (core 0.53.0): a removal flow and a send the GUI does not plan
                ("alerts", "remove"): "removing alerts is a terminal command: `mll alerts remove`",
                ("notify", "test"): "a test delivery is sent from the terminal: `mll notify test NAME`",
                # 0.36.0 (backlog 215): a bulk write of profiles from typed paths: dry run → token → confirm
                ("import", "aimap"): "owned by New analysis → Import scan (#/new)"}


def excluded_reason(cmd: dict) -> str | None:
    if cmd["path"][0] in EXCLUDED:
        return EXCLUDED[cmd["path"][0]]
    if tuple(cmd["path"][:2]) in EXCLUDED_SUB:
        return EXCLUDED_SUB[tuple(cmd["path"][:2])]
    if any(p.get("secret") for p in cmd["params"]):
        return SECRET_REASON
    return None


def route_of(cmd: dict) -> str | None:
    """run | plan | remove, or None for an excluded command."""
    if excluded_reason(cmd):
        return None
    if tuple(cmd["path"]) == REMOVE:
        return "remove"
    if tuple(cmd["path"]) in DIRECT_RUN:
        return "run"
    return "plan" if cmd.get("sends_requests") else "run"


def history_flag(cmd: dict) -> str | None:
    rule = HISTORY_RUN.get(tuple(cmd["path"]))
    if rule is None or not any(p["name"] == rule[0] for p in cmd["params"]):
        return None
    return rule[0]


def history_requested(cmd: dict, values) -> bool:
    flag = history_flag(cmd)
    return flag is not None and isinstance(values, dict) and values.get(flag) is True


def history_allowed(cmd: dict) -> frozenset:
    return HISTORY_RUN[tuple(cmd["path"])][1]


def is_flow_owned(cmd: dict, p: dict) -> bool:
    if p.get("plan_json") or p["name"] in FLOW_OWNED:
        return True
    return tuple(cmd["path"]) == REMOVE and p["name"] == "as_json"     # remove --json is the flow's


def refused_param(cmd: dict, p: dict) -> str | None:
    """0.2.1: why this param of this command is never offered by the GUI, or None."""
    return REFUSED_PARAMS.get(tuple(cmd["path"]), {}).get(p["name"])


def refused_values(cmd: dict, values) -> list[tuple[str, str]]:
    """0.2.1: (name, reason) of every refused param a client sent with a value argv would render. Blank is exactly
    `argv._blank` (None, "", False, []):, `0`/`0.0` compare equal to False but are rendered (`-o0`)."""
    if not isinstance(values, dict):
        return []
    from .argv import _blank
    rules = REFUSED_PARAMS.get(tuple(cmd["path"]), {})
    return [(k, rules[k]) for k, v in values.items() if k in rules and not _blank(v)]


def refused_args(cmd: dict, opts) -> list[tuple[str, str]]:
    """Work review R2 (defence in depth at confirm): (option, reason) for every built option of a refused param
    (`--flag`, `--opt=value`, or a short option with its value attached, `-oVALUE`)."""
    rules = REFUSED_PARAMS.get(tuple(cmd["path"]), {})
    out = []
    for p in cmd["params"]:
        if p["name"] not in rules:
            continue
        for flag in (o for o in p.get("opts", []) if o.startswith("-")):
            short = not flag.startswith("--")
            for a in opts:
                if a == flag or a.startswith(flag + "=") or (short and a.startswith(flag)):
                    out.append((a, rules[p["name"]]))
    return out


# 0.2.4: fields whose valid values are known locally get a pick-list from /api/reads/lists.
# (source, strict): strict = only listed values are valid (a <select>); otherwise free text is valid too (a combo box)
LIST_SOURCES = ("providers", "suites", "families", "route_pref", "formats",
                "guardrail_levels", "packs",
                "free_sources", "free_providers",       # 0.4.2 (G7); 0.12.0: guardrail_levels_refine gone (refine corrects)
                "prompt_sets")          # 0.19.0: probe --prompts (plugin_api.prompt_set_names())
FREE_LISTS = (("free", "list"), ("free", "show"), ("free", "check"), ("free", "update"))   # 0.6.0 (F1): update
_PROVIDER_FIELDS = {("provider", "show"): {"name": True}, ("provider", "unlink"): {"name": True},
                    ("provider", "link"): {"name": False}, ("provider", "rename"): {"old": True, "new": False}}


def list_source(cmd: dict, p: dict):
    """(source, strict) for a field with locally known values, or None. Never a model ID (the catalogue does that)."""
    path, name, opts = tuple(cmd["path"]), p["name"], p.get("opts", [])
    if is_model_id(p.get("metavar")):
        return None
    if path in _PROVIDER_FIELDS and name in _PROVIDER_FIELDS[path]:
        return "providers", _PROVIDER_FIELDS[path][name]
    if path in FREE_LISTS and "--source" in opts:            # 0.4.2 (G7): the core's free source names only
        return "free_sources", True
    if path in FREE_LISTS and "--provider" in opts:          # 0.4.2 (G7): the stored free offers' providers
        return "free_providers", False
    if path == ("probe",) and "--prompts" in opts:          # 0.19.0: one stored set, strict
        return "prompt_sets", True
    if "--provider" in opts:                     # drift/triage filter stored providers; canary's ledger may name others
        return "providers", path in (("drift",), ("triage",))
    if "--suite" in opts:
        return "suites", False                   # a suite file path is valid too
    if "--family" in opts:
        return "families", False
    if "--route-pref" in opts:
        return "route_pref", False
    if path == ("show",) and "--format" in opts:
        return "formats", True
    if "--guardrail-level" in opts:
        return "guardrail_levels", True
    if path[:1] == ("pack",) and name == "pack_id" and p["param"] == "argument":
        return "packs", True
    if path == ("match",) and "--pack" in opts:
        return "packs", True
    return None


def browse_field(cmd: dict, p: dict) -> bool:
    """0.17.0: a field naming a local model file or folder gets the folder browser: `scan PATH` and every
    argument whose metavar has a PATH token (MODEL_ID|PATH, URL|MODEL_ID|PATH)."""
    if cmd["path"] == ["scan"] and p["name"] == "path":
        return True
    return p["param"] == "argument" and "PATH" in _TOKEN.findall(str(p.get("metavar") or ""))


# 0.17.0: New → List shows probe's list-mode options (refused as Advanced form values) with their bounds
LIST_MODE = {("probe",): ("parallel", "host_interval")}


def _packs_loaded(tree: list) -> bool:
    return find(tree, ["pack", "list"]) is not None


def _widget(cmd: dict, p: dict, packs: bool) -> str:
    if p["kind"] == "flag":
        return "checkbox"
    if p["kind"] == "multiple":
        return "repeat"
    if list_source(cmd, p) is not None and not (packs and "--pack" in p.get("opts", [])):
        return "list"
    if p["kind"] == "choice":
        return "select"
    if p["kind"] in ("int", "float"):
        return "number"
    if is_model_id(p.get("metavar")):
        return "model"
    if packs and "--pack" in p.get("opts", []):
        return "pack"
    tokens = set(_TOKEN.findall(str(p.get("metavar") or "")))
    if cmd["path"] == ["probe"] and p["param"] == "argument" and {"URL", "NAME"} <= tokens:
        return "endpoint"
    return "text"


def field(cmd: dict, p: dict, packs: bool) -> dict:
    opts = [o for o in p.get("opts", []) if o.startswith("-")]
    out = {"name": p["name"], "param": p["param"], "kind": p["kind"], "widget": _widget(cmd, p, packs),
           "opt": max(opts, key=len) if opts else None, "choices": p.get("choices"), "default": p.get("default"),
           "required": bool(p.get("required")) or p["name"] in REQUIRED_ARGS.get(tuple(cmd["path"]), ()),
           "help": p.get("help"), "metavar": p.get("metavar"),
           "multiple": p["kind"] == "multiple", "model": is_model_id(p.get("metavar"))}
    src = list_source(cmd, p)
    out["source"], out["strict"] = (src if src else (None, False))
    out["browse"] = browse_field(cmd, p)                 # 0.17.0: path field + Browse…
    for k in ("min", "max"):
        if k in p:
            out[k] = p[k]
    return out


def form(cmd: dict, packs: bool) -> dict:
    why = excluded_reason(cmd)
    fields = [] if why else [field(cmd, p, packs) for p in cmd["params"]
                             if not p.get("hidden") and not is_flow_owned(cmd, p) and not refused_param(cmd, p)]
    lm = LIST_MODE.get(tuple(cmd["path"]), ())
    extra = {"list_mode": [field(cmd, p, packs) for p in cmd["params"] if p["name"] in lm]} if lm and not why else {}
    return {**extra, "path": list(cmd["path"]), "label": " ".join(cmd["path"]), "help": cmd.get("help"),
            "epilog": cmd.get("epilog"), "plugin": cmd.get("plugin"), "sends_requests": bool(cmd.get("sends_requests")),
            "route": route_of(cmd), "excluded": why, "fields": fields,
            "has_force": tuple(cmd["path"]) == REMOVE, "history_flag": None if why else history_flag(cmd),
            "group_help": _text(cmd.get("group_help"))}      # 0.30.1 (core): optional


def _text(v):
    """An optional help text from `command_tree()` (already escaped by the core): a string, else None (older core)."""
    return v if isinstance(v, str) and v else None


def forms(tree: list) -> list[dict]:
    """[{group, about, commands: [form]}] in `mll --help` order (0.30.1: `about`, None from an older core)."""
    packs = _packs_loaded(tree)
    return [{"group": g["group"], "about": _text(g.get("about")), "commands": [form(c, packs) for c in g["commands"]]}
            for g in tree]
