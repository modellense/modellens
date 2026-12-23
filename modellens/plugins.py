# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Plugin loader (v0.8.0).

A plugin is an object with:
  name (str), version (str), api (int == plugin_api.PLUGIN_API)
  commands -> list[click.Command]          optional: CLI commands
  setup(lens) -> object                      optional: stored as lens.ext[name]; runs startup sweeps
  routes(lens, api) -> list[Route]           optional: REST routes (mounted inside the auth middleware)
  doctor -> dict                           optional: dependency report
  path_keys: set[str]                        optional: request parameters the API must root-check
  path_exception(key, value, lens) -> bool   optional: allow a path outside the scan roots (e.g. own outputs)
v0.16.0, plugin_api 2 (called only for plugins declaring api = 2; see hooks.py):
  before_requests(plan)                      optional: price or refuse (raise plugin_api.Veto) a command's requests
  after_request(record)                      optional: usage and status of every HTTP request
  request_options -> list[click.Option]    optional: options added to every request-sending core command
  source_prefixes: set[str]                  optional: evidence namespaces for ModelLens.add_evidence
v0.24.0 (still plugin_api 2):
  exporters -> dict[str, plugin_api.Exporter]   optional: `mll show --format NAME` outputs (validated at discovery)
v0.28.0 (still plugin_api 2):
  secret_token_forms -> list[dict]          optional: token forms as data ({name, prefix, alphabet, length, suffix});
                                              the core builds the pattern (secrets.form_pattern) and masks matches
  secret_literals -> list[str]              optional: exact strings to mask (e.g. a canary's AWS secret)
  secret_literal_hashes -> list[dict]       optional: {name, sha256, length, alphabet}: runs of that length and
                                              alphabet whose sha256 is listed are masked (the secret is never kept)
  Both are read on every scrub of a loaded plugin; checked once at discovery (a failure or an invalid form refuses
  the plugin). Marked subcommands of a plugin's group (`mll canary seed`) get the request options too.
v0.31.0 (still plugin_api 2):
  refdata_sources -> list[plugin_api.RefSource]   optional: reference data sources for `mll refdata` (validated at
                                              discovery; a name two plugins claim is withdrawn from both)
v0.67.0 (still plugin_api 2):
  settings -> list[plugin_api.Setting]      optional: the plugin's own settings, as data: shown in mll-gui's Settings panel
                                              under the plugin's name and read with plugin_api.plugin_settings(name)
                                              (validated at discovery)

Discovery: entry points in group "modellens.plugins" from installed distributions, plus
MODELLENS_PLUGINS="pkg.module[:attr],..." (dotted names only, never paths; attr defaults to `plugin`).
MODELLENS_PLUGINS=none disables all plugins. Environment variables are trusted input (like MODELLENS_PYTHON).

Loading is all-or-nothing per plugin: an import error, an API mismatch, a name/command/route collision
or a failing setup refuses the whole plugin; the core keeps running and `mll doctor` says why.
Command names may not repeat a core command or a RESERVED_NAMES entry (the interactive shell's verbs, v0.9.0);
a plugin that uses one is refused even when the shell is never opened.
MODELLENS_PLUGINS_STRICT=1 turns any failure into an error (tests, releases).
"""
from __future__ import annotations

import importlib
import os
import re
from dataclasses import dataclass, field
from typing import Any

GROUP = "modellens.plugins"
SPEC_RE = re.compile(r"^[A-Za-z_][\w]*(?:\.[A-Za-z_][\w]*)*(?::[A-Za-z_]\w*)?$")
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
# commands a known plugin provides, for a helpful message when it is not installed
KNOWN_PLUGIN_COMMANDS = {c: "mll-modify" for c in ("modify", "modifiers", "jobs", "job", "compare", "edit-search",
                                                  "directions")}
# the interactive shell's verbs and the `shell` command itself (v0.9.0): no plugin command may take these
RESERVED_NAMES = frozenset({"shell", "use", "back", "set", "unset", "help", "?", "version", "history", "clear", "exit",
                            "quit", "!"})   # v0.14.0: `!` and any name starting with it
# command name -> name of the plugin that installed it (v0.9.0), for reports and tests; the shell reads the
# per-object `cmd.mll_plugin` instead, which cannot go stale when several groups are built (review R8)
COMMAND_PLUGIN: dict[str, str] = {}
# v0.16.0: evidence source prefixes the core uses; a plugin may not declare one (review M4: kept complete by a test that
# scans every `source=` in the core and the plugins)
from .refine import CORE_SOURCE_PREFIXES  # noqa: E402  (v0.16.0, review N2: one list)
PREFIX_RE = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
V2_HOOKS = ("before_requests", "after_request", "request_options", "source_prefixes", "exporters",
            "secret_token_forms", "secret_literals", "secret_literal_hashes",         # v0.28.0
            "refdata_sources",                                                        # v0.31.0
            "settings")                                                               # v0.67.0
# v0.24.0: exporters. The core's own formats; a plugin exporting one of these is refused
BUILTIN_FORMATS = ("text", "json")
EXPORTER_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,23}$")
MEDIA_TYPE_RE = re.compile(r"^[a-z]+/[A-Za-z0-9.+-]{1,64}$")
SUFFIX_RE = re.compile(r"^\.[a-z0-9.]{1,16}$")
# formats a known plugin provides, for the "which plugin would add it" line only (as KNOWN_PLUGIN_COMMANDS)
KNOWN_EXPORTERS = {"cyclonedx": "mll-cyclonedx", "stix": "mll-stix"}
KNOWN_EXPORTER_INSTALL = {"mll-cyclonedx": "install it with: uv sync --extra cyclonedx",
                          "mll-stix": "install it with: uv sync --extra stix"}      # v0.25.0


@dataclass
class Info:
    name: str
    module: str
    status: str = "loaded"            # loaded | skipped (could not import) | refused
    reason: str = ""
    version: str = ""
    dist: str = ""
    path: str = ""
    doctor: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)     # v0.16.0: e.g. v2 hooks ignored on an api-1 plugin

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("name", "module", "status", "reason", "version", "dist", "path", "doctor",
                                              "notes")}


_BY_OBJ: dict = {}
_EXPORTERS_OF: dict[int, dict] = {}   # v0.24.0: validated exporters by plugin object id (rebuilt with the discover cache)
_REFSOURCES_OF: dict[int, list] = {}  # v0.31.0: validated refdata sources by plugin object id (same cache)
_SETTINGS_OF: dict[str, list] = {}    # v0.67.0: validated settings by plugin name (same cache)
_INFOS: dict[str, Info] = {}          # by module spec
_STATE: dict[str, Any] = {"key": None, "loaded": []}


def _strict() -> bool:
    return os.environ.get("MODELLENS_PLUGINS_STRICT") == "1"


def _fail(info: Info, status: str, reason: str) -> None:
    info.status, info.reason = status, reason
    if _strict():
        raise RuntimeError(f"plugin {info.name or info.module}: {reason}")


def _candidates(use_entry_points: bool) -> list[tuple[str, Any]]:
    """(spec, loader) pairs; loader() returns the plugin object or raises."""
    env = os.environ.get("MODELLENS_PLUGINS", "")
    if disabled():
        return []
    out: list[tuple[str, Any]] = []
    if use_entry_points:
        from importlib.metadata import entry_points
        for ep in entry_points(group=GROUP):
            out.append((f"{ep.value}", ep.load))
    for spec in [s.strip() for s in env.split(",") if s.strip()]:
        if not SPEC_RE.fullmatch(spec):
            out.append((spec, None))
            continue
        mod, _, attr = spec.partition(":")
        out.append((spec, lambda mod=mod, attr=attr or "plugin": getattr(importlib.import_module(mod), attr)))
    return out


def _dist_of(module_name: str) -> tuple[str, str]:
    try:
        from importlib.metadata import packages_distributions, version
        top = module_name.split(".")[0]
        dists = packages_distributions().get(top) or []
        if dists:
            return dists[0], version(dists[0])
    except Exception:  # noqa: BLE001
        pass
    return "", ""


def discover(use_entry_points: bool = True) -> list:
    """Import candidate plugins and check name/API; cached per environment setting."""
    from .plugin_api import PLUGIN_API, SUPPORTED_APIS
    key = (os.environ.get("MODELLENS_PLUGINS", ""), use_entry_points, _strict())
    if _STATE["key"] == key:
        return list(_STATE["loaded"])
    _INFOS.clear()
    _BY_OBJ.clear()
    _EXPORTERS_OF.clear()
    _REFSOURCES_OF.clear()
    _SETTINGS_OF.clear()
    loaded, names = [], set()
    taken_prefixes: dict[str, str] = {}
    for spec, loader in _candidates(use_entry_points):
        if spec in _INFOS:          # the same spec from an entry point and MODELLENS_PLUGINS: one candidate
            continue
        info = Info(name="", module=spec)
        _INFOS[spec] = info
        if loader is None:
            _fail(info, "refused", "MODELLENS_PLUGINS accepts dotted module names only (pkg.module[:attr])")
            continue
        try:
            obj = loader()
        except Exception as exc:  # noqa: BLE001 — a broken plugin never breaks the core
            _fail(info, "skipped", f"import failed: {type(exc).__name__}: {exc}")
            continue
        info.name = str(getattr(obj, "name", ""))
        info.version = str(getattr(obj, "version", ""))
        mod = getattr(type(obj), "__module__", spec.split(":")[0])
        info.path = getattr(importlib.import_module(mod), "__file__", "") or ""
        info.dist, dist_version = _dist_of(mod)
        if not NAME_RE.fullmatch(info.name):
            _fail(info, "refused", f"invalid plugin name {info.name!r}")
            continue
        api = getattr(obj, "api", None)
        if type(api) is not int or api not in SUPPORTED_APIS:      # review B3: True == 1, 2.0 == 2 are refused
            _fail(info, "refused", f"plugin API {api!r} not supported (core PLUGIN_API {PLUGIN_API}, "
                                   f"accepts {', '.join(map(str, SUPPORTED_APIS))})")
            continue
        if api < 2 and (ignored := [h for h in V2_HOOKS if hasattr(obj, h)]):
            info.notes.append(f"declares api 1: v2 hook(s) {', '.join(ignored)} ignored")
        if api >= 2 and (bad := _bad_prefixes(obj, taken_prefixes)):
            _fail(info, "refused", bad)
            continue
        exporters_ = {}
        if api >= 2 and hasattr(obj, "exporters"):     # v0.24.0: called once, before the plugin is accepted
            exporters_, bad = _validated_exporters(obj)
            if bad:
                _fail(info, "refused", bad)
                continue
        if api >= 2 and (bad := _bad_secrets(obj)):          # v0.28.0 (M3): data only, checked before accepting
            _fail(info, "refused", bad)
            continue
        refsources = []
        if api >= 2 and hasattr(obj, "refdata_sources"):      # v0.31.0: called once, before the plugin is accepted
            from .refdata.sources import validated as _validated_refsources
            refsources, bad = _validated_refsources(obj)
            if bad:
                _fail(info, "refused", bad)
                continue
        settings_ = []
        if api >= 2 and hasattr(obj, "settings"):             # v0.67.0: called once, before the plugin is accepted
            from .plugin_settings import validated as _validated_settings
            settings_, bad = _validated_settings(obj)
            if bad:
                _fail(info, "refused", bad)
                continue
        if any(o is obj for o in loaded):   # another spelling of an already loaded plugin object
            del _INFOS[spec]
            continue
        if info.name in names:
            _fail(info, "refused", f"another plugin is already named {info.name!r}")
            continue
        names.add(info.name)
        if api >= 2:
            for px in getattr(obj, "source_prefixes", None) or ():
                taken_prefixes[px] = info.name
        loaded.append(obj)
        _BY_OBJ[id(obj)] = info
        _EXPORTERS_OF[id(obj)] = exporters_
        _REFSOURCES_OF[id(obj)] = refsources
        _SETTINGS_OF[info.name] = settings_
    _STATE.update(key=key, loaded=loaded)
    return list(loaded)


def _bad_prefixes(obj, taken: dict[str, str]) -> str | None:
    pxs = getattr(obj, "source_prefixes", None)
    if pxs is None:
        return None
    if not isinstance(pxs, (set, frozenset, tuple, list)):
        return "source_prefixes must be a set of strings"
    for px in pxs:
        if not isinstance(px, str) or not PREFIX_RE.fullmatch(px):
            return f"invalid evidence source prefix {px!r} (lowercase letters, digits, '-', 2-24 characters)"
        if px in CORE_SOURCE_PREFIXES:
            return f"evidence source prefix {px!r} is used by the core"
        if px in taken:
            return f"evidence source prefix {px!r} is already used by plugin {taken[px]}"
    return None


def _bad_secrets(obj) -> str | None:
    """v0.28.0: `secret_token_forms` must give valid forms (data, never a regex) and `secret_literals`
    a list of strings; called once here, then on every scrub (`_secret_source`)."""
    from .secrets import form_problem, hashed_problem
    for hook in ("secret_token_forms", "secret_literals", "secret_literal_hashes"):
        if not hasattr(obj, hook):
            continue
        try:
            got = getattr(obj, hook)()
        except Exception as exc:  # noqa: BLE001 — a broken plugin never breaks the core
            return f"{hook}() failed: {type(exc).__name__}: {exc}"
        if not isinstance(got, (list, tuple)):
            return f"{hook}() must return a list"
        for item in got:
            why = form_problem(item) if hook == "secret_token_forms" else hashed_problem(item) \
                if hook == "secret_literal_hashes" else \
                (None if isinstance(item, str) else "secret_literals() must return strings")
            if why:
                return f"{hook}(): {why}"
    return None


def _secret_source() -> tuple[list, list, list]:
    """v0.28.0: the token forms and literals of the plugins active now (only once discovery ran: scrubbing never
    triggers an import). Registered with `secrets` at import."""
    if _STATE["key"] is None:
        return [], [], []
    forms: list = []
    lits: list = []
    hashes: list = []
    for p in active():
        if getattr(p, "api", None) != 2:
            continue
        for hook, out in (("secret_token_forms", forms), ("secret_literals", lits),
                          ("secret_literal_hashes", hashes)):
            if hasattr(p, hook):
                try:
                    out += list(getattr(p, hook)() or ())
                except Exception:  # noqa: BLE001 — a failing source gives nothing; scrubbing goes on
                    continue
    return forms, lits, hashes


def _validated_exporters(obj) -> tuple[dict, str | None]:
    """v0.24.0: ({name: Exporter}, None), or ({}, the reason the whole plugin is refused)."""
    from .hooks import Exporter
    try:
        got = obj.exporters()
    except Exception as exc:  # noqa: BLE001 — a broken plugin never breaks the core
        return {}, f"exporters() failed: {type(exc).__name__}: {exc}"
    if not isinstance(got, dict):
        return {}, "exporters() must return a dict of name -> plugin_api.Exporter"
    reserved = [n for n in got if n in BUILTIN_FORMATS]
    if reserved:
        return {}, f"exporter name(s) reserved by the core: {', '.join(reserved)}"
    for n, e in got.items():
        if not isinstance(n, str) or not EXPORTER_NAME_RE.fullmatch(n):
            return {}, (f"invalid exporter name {n!r} (lowercase letters, digits, '-', 2-24 characters, starting with a "
                        "letter)")
        if not isinstance(e, Exporter):
            return {}, f"exporter {n}: not a plugin_api.Exporter"
        if not isinstance(e.media_type, str) or not MEDIA_TYPE_RE.fullmatch(e.media_type):
            return {}, f"exporter {n}: invalid media type {e.media_type!r}"
        if not isinstance(e.suffix, str) or not SUFFIX_RE.fullmatch(e.suffix):
            return {}, f"exporter {n}: invalid suffix {e.suffix!r} (a dot, then lowercase letters, digits or dots)"
        if not callable(e.export):
            return {}, f"exporter {n}: export is not callable"
    return dict(got), None


def _exporter_claims() -> dict[str, list[tuple[str, object]]]:
    """name -> [(plugin name, Exporter)] over the plugins active now, in loader order."""
    claims: dict[str, list] = {}
    for p in active():
        if getattr(p, "api", None) != 2:
            continue
        for n, e in (_EXPORTERS_OF.get(id(p)) or {}).items():
            claims.setdefault(n, []).append((p.name, e))
    return claims


def exporters() -> dict[str, tuple[str, object]]:
    """v0.24.0: name -> (plugin name, Exporter), computed from the plugins active at use
    time. A name two plugins claim is withdrawn from both (see `withdrawn_exporters`); a plugin refused after discovery
    (commands, request options, setup, routes) loses its exporters, and another claimant then gets the name back. The
    only source for help, doctor and the unknown-format message."""
    return {n: c[0] for n, c in sorted(_exporter_claims().items()) if len(c) == 1}


def refdata_sources_of(p) -> list:
    """v0.31.0: the validated refdata sources of a loaded plugin object (empty when it has none)."""
    return list(_REFSOURCES_OF.get(id(p)) or [])


def settings_of(name: str) -> list:
    """v0.67.0: the validated settings of a loaded plugin, by name (empty when it has none or is refused). Never starts
    discovery: a plugin that asks while it is being imported gets nothing instead of a second discovery."""
    info = info_for(name)
    return list(_SETTINGS_OF.get(name) or []) if info is not None and info.status == "loaded" else []


def withdrawn_exporters() -> dict[str, list[str]]:
    """D1: name -> the plugins that all claim it (two or more)."""
    return {n: [pn for pn, _ in c] for n, c in sorted(_exporter_claims().items()) if len(c) > 1}


def plugin_label(name: str) -> str:
    """A plugin's distribution name when known (mll-cyclonedx), else its plugin name."""
    info = info_for(name)
    return (info.dist or info.name) if info is not None else name


def format_names() -> list[str]:
    """The `show --format` names available now: the core's, then the exporters (sorted)."""
    return [*BUILTIN_FORMATS, *exporters()]


def prefixes_of(name: str) -> set[str]:
    """The evidence source prefixes of a loaded api-2 plugin (empty when it declares none or is not loaded)."""
    for p in active():
        if getattr(p, "name", None) == name and getattr(p, "api", None) == 2:
            return set(getattr(p, "source_prefixes", None) or ())
    return set()


PLAN_ONLY_HELP = ("show what would be sent (stages, request counts, where credentials go, plugin estimates) and exit 0 "
                  "without sending anything; writes nothing of its own (no profile, history, eval, job, "
                  "bundle, salt or ledger row; start-up housekeeping every mll command does still runs)")
PLAN_JSON_HELP = "with --plan-only: print the plan as one JSON document"


def _core_plan_options(cmd) -> None:
    """v0.23.0: `--plan-only` on every request command and, where the command has no
    `--json` of its own, a plan `--json` (valid only with --plan-only). Marked, so copies are never given them twice."""
    import click
    if not any(getattr(q, "mll_core_plan", False) and q.name == "plan_only" for q in cmd.params):
        o = click.Option(["--plan-only", "plan_only"], is_flag=True, default=False, help=PLAN_ONLY_HELP)
        o.mll_core_plan = True
        cmd.params.append(o)
    if not any("--json" in getattr(q, "opts", ()) for q in cmd.params):
        o = click.Option(["--json", "plan_json"], is_flag=True, default=False, help=PLAN_JSON_HELP)
        o.mll_core_plan = o.mll_plan_json = True
        cmd.params.append(o)


def _own_plan_option(cmd) -> str | None:
    """A plugin command's own `--plan-only` (flag or dest) or dest `plan_json`: the core's option would clash."""
    for q in cmd.params:
        if getattr(q, "mll_core_plan", False):
            continue
        flags = {*getattr(q, "opts", ()), *getattr(q, "secondary_opts", ())}
        if "--plan-only" in flags or q.name in ("plan_only", "plan_json"):
            return "/".join(sorted(flags)) or q.name
    return None


def _refuse_with_commands(info, reason: str, group) -> None:
    """All or nothing (as install_cli): the plugin is refused and every command it added leaves the group."""
    if info is None:
        return
    _fail(info, "refused", reason)
    if group is not None:
        for n, c in list(group.commands.items()):
            if getattr(c, "mll_plugin", None) == info.name:
                del group.commands[n]
                if COMMAND_PLUGIN.get(n) == info.name:
                    COMMAND_PLUGIN.pop(n, None)


def install_request_options(commands: list, plugins_: list, group=None) -> None:
    """v0.16.0 (review m3): add each api-2 plugin's request options to every request-sending command,
    all or nothing per plugin. A long or short flag or a destination name that a command (or an earlier plugin)
    already has refuses the plugin. Plugin values are stripped before the core callback and handed to
    hooks.cli_scope, from where they reach `RequestPlan.options[plugin]`.

    v0.23.0: the core's `--plan-only` (and a plan `--json`) go on first, so a plugin request option
    with either name is refused by the same check; a marked plugin command that has its own `--plan-only` refuses its
    plugin (its commands leave `group`)."""
    import click
    commands = list(commands)
    for cmd in list(commands):
        own = _own_plan_option(cmd)
        if own is not None and getattr(cmd, "mll_plugin", None):
            _refuse_with_commands(info_for(cmd.mll_plugin), f"command {cmd.name} has its own {own}: --plan-only is "
                                  "the core's option on every command that sends requests", group)
            commands.remove(cmd)
            continue
        _core_plan_options(cmd)
    added: dict[int, dict[str, str]] = {}           # command id -> destination -> plugin
    for p in plugins_:
        info = _info(p)
        if getattr(p, "api", None) != 2 or not hasattr(p, "request_options") or (info and info.status != "loaded"):
            continue
        try:
            opts = list(p.request_options())
        except Exception as exc:  # noqa: BLE001
            _fail(info, "refused", f"request_options() failed: {exc}")
            continue
        if not all(isinstance(o, click.Option) for o in opts):
            _fail(info, "refused", "request_options() must return click.Option objects")
            continue
        clash = []
        for cmd in commands:
            flags = {f for q in cmd.params for f in (*q.opts, *getattr(q, "secondary_opts", []))}
            flags |= {"-h", "--help"}            # review F5: the help option is not in cmd.params
            dests = {q.name for q in cmd.params}
            for o in opts:
                mine = {*o.opts, *o.secondary_opts}
                if mine & flags or o.name in dests or o.name in {"lens", "ctx"}:
                    clash.append(f"{'/'.join(sorted(mine))} on {cmd.name}")
        if clash:
            _fail(info, "refused", f"request option(s) already taken: {', '.join(dict.fromkeys(clash))}")
            continue
        for cmd in commands:
            for o in opts:
                cmd.params.append(o)
                added.setdefault(id(cmd), {})[o.name] = p.name
    for cmd in commands:                 # always: the shell's confirm reaches the plan even with no plugin option
        _wrap_callback(cmd, added.get(id(cmd), {}))


def _wrap_callback(cmd, dests: dict[str, str]) -> None:
    import click

    from . import hooks
    inner = getattr(cmd.callback, "_mll_inner", cmd.callback)    # a copied command is re-wrapped, never nested
    core_json = any(getattr(q, "mll_plan_json", False) for q in cmd.params)
    own_json = next((q.name for q in cmd.params if "--json" in getattr(q, "opts", ()) and
                     not getattr(q, "mll_plan_json", False)), None)

    def callback(*args, **kwargs):
        plan_only = bool(kwargs.pop("plan_only", False))
        plan_json = bool(kwargs.pop("plan_json", False)) if core_json else False
        options: dict[str, dict] = {}
        for d, plugin in dests.items():
            if d in kwargs:
                options.setdefault(plugin, {})[d] = kwargs.pop(d)
        label = getattr(cmd, "mll_label", None) or cmd.name
        if plan_json and not plan_only:
            raise click.UsageError(f"--json on {label} needs --plan-only")
        if not plan_only:
            with hooks.cli_scope(options, hooks.shell_confirm()):
                return inner(*args, **kwargs)
        as_json = plan_json if core_json else bool(own_json and kwargs.get(own_json))
        from .cli import run_plan_only
        return run_plan_only(lambda: inner(*args, **kwargs), label, options, as_json)
    callback.__wrapped__ = inner
    callback._mll_inner = inner
    cmd.callback = callback


def _installed(dist: str) -> bool:
    try:
        from importlib.metadata import distribution
        distribution(dist)
        return True
    except Exception:  # noqa: BLE001
        return False


def info_for(name: str) -> Info | None:
    """The record for this plugin name; the loaded one wins over a refused namesake (review m3)."""
    named = [i for i in _INFOS.values() if i.name == name]
    return next((i for i in named if i.status == "loaded"), named[0] if named else None)


def _info(p) -> Info | None:
    return _BY_OBJ.get(id(p))


def active() -> list:
    """Plugins discovered and not refused (discovering once if nothing was discovered yet)."""
    plugs = _STATE["loaded"] if _STATE["key"] is not None else discover()
    return [p for p in plugs if (i := _info(p)) and i.status == "loaded"]


def install_cli(group, plugins_: list) -> None:
    """Add each plugin's commands to the click group, all or nothing per plugin."""
    for p in plugins_:
        info = _info(p)
        try:
            cmds = list(p.commands()) if hasattr(p, "commands") else []
        except Exception as exc:  # noqa: BLE001
            _fail(info, "refused", f"commands() failed: {exc}")
            continue
        clash = [c.name for c in cmds if c.name in group.commands]
        if clash:
            _fail(info, "refused", f"command name(s) already taken: {', '.join(clash)}")
            continue
        reserved = [c.name for c in cmds if c.name in RESERVED_NAMES or str(c.name).startswith("!")]
        if reserved:
            _fail(info, "refused", f"command name(s) reserved for the interactive shell: {', '.join(reserved)}")
            continue
        for c in cmds:
            _guard(c, info)
            group.add_command(c)
            COMMAND_PLUGIN[c.name] = info.name
            c.mll_plugin = info.name        # per command object: what the shell checks


def _guard(cmd, info) -> None:
    """A plugin command (or group) runs only while its plugin is loaded: after a failed setup it refuses
    (review m2). Wraps `invoke`, so groups without a callback of their own work too."""
    import click
    inner = cmd.invoke

    def invoke(ctx):
        if info.status != "loaded":
            raise click.ClickException(f"plugin {info.name} is not loaded: {info.reason} (see `mll doctor`)")
        return inner(ctx)
    cmd.invoke = invoke


def setup_all(lens) -> None:
    """Run setup() for every active plugin; a failure unloads that plugin (no ext, refused)."""
    for p in active():
        info = _info(p)
        if not hasattr(p, "setup"):
            continue
        try:
            lens.ext[p.name] = p.setup(lens)
        except Exception as exc:  # noqa: BLE001
            lens.ext.pop(p.name, None)
            _fail(info, "refused", f"setup failed ({type(exc).__name__}: {exc}); safety sweeps did not run")


def routes_for(lens, api, existing: list) -> list:
    """Routes of loaded plugins, all or nothing per plugin. A plugin route is refused when its path pattern
    and a core (or earlier plugin) path pattern can match the same request path, compared through the
    routes' compiled path regexes (v0.9.2; a catch-all such as `/{rest:path}` answered other methods on core
    paths before)."""
    core = list(existing)
    taken = list(existing)
    out = []
    for p in active():
        if p.name not in lens.ext or not hasattr(p, "routes"):
            continue
        info = _info(p)
        try:
            rs = list(p.routes(lens, api))
        except Exception as exc:  # noqa: BLE001
            _fail(info, "refused", f"routes() failed: {exc}")
            continue
        clash = []
        for r in rs:
            hit = next((t for t in taken if _overlaps(r, t)), None)
            if hit is not None:
                where = "a core path" if any(hit is c for c in core) else "another plugin's path"
                clash.append(f"{getattr(r, 'path', r)!s} (matches {where}: {getattr(hit, 'path', hit)!s})")
        if clash:
            _fail(info, "refused", f"route(s) already taken: {'; '.join(clash)}")
            continue
        taken += rs
        out += rs
    return out


# one request path per convertor type, to try a route pattern against another route's regex
_SAMPLE = {"str": "x", "path": "x/y", "int": "1", "float": "1.5", "uuid": "00000000-0000-0000-0000-000000000000"}


def _samples(route, other=None) -> list[str]:
    """Request paths this route answers: its path format (a Mount's includes `{path}`) filled with sample
    values: all parameters with the same sample; each with the first sample its convertor accepts; and,
    segment by segment, with the other route's literal segment at the same position (so `/{a}/abc/history`
    and `/models/{model_id}/history` meet at `/models/abc/history`)."""
    fmt = getattr(route, "path_format", None)
    if not isinstance(fmt, str):
        return []
    convs = getattr(route, "param_convertors", {}) or {}
    names = re.findall(r"\{(\w+)\}", fmt)
    fills = [{n: v for n in names} for v in (*_SAMPLE.values(), "")]
    fills.append({n: next((v for v in _SAMPLE.values() if _converts(convs.get(n), v)), "x") for n in names})
    ofmt = getattr(other, "path_format", None)
    if isinstance(ofmt, str):
        mine, theirs = fmt.split("/"), ofmt.split("/")
        aligned = {}
        for i, seg in enumerate(mine):
            m = re.fullmatch(r"\{(\w+)\}", seg)
            if m:
                lit = theirs[i] if i < len(theirs) and "{" not in theirs[i] else "x"
                aligned[m.group(1)] = lit
                if convs.get(m.group(1)) is not None and getattr(convs[m.group(1)], "regex", "") == ".*":
                    aligned[m.group(1)] = "/".join(theirs[i:]) if "{" not in "".join(theirs[i:]) else lit
        fills.append({n: aligned.get(n, "x") for n in names})
    return list(dict.fromkeys(fmt.format(**f) for f in fills))


def _converts(conv, value: str) -> bool:
    rx = getattr(conv, "regex", None)
    return isinstance(rx, str) and re.fullmatch(rx, value) is not None


def _overlaps(a, b) -> bool:
    """True when some request path could match both routes, by each route's compiled `path_regex`.
    A route without a regex (a custom route class) is treated as overlapping: fail closed."""
    ra, rb = getattr(a, "path_regex", None), getattr(b, "path_regex", None)
    if ra is None or rb is None:
        return True
    if _shape(getattr(a, "path", "")) == _shape(getattr(b, "path", "")):
        return True
    if (_custom(a) or _custom(b)) and _first_meets(a, b):
        return True          # a convertor the samples do not cover, beside a core path: fail closed (review R4)
    # a sample counts only when it is a path of both routes (review R3)
    return any(ra.match(s) and rb.match(s) for s in [*_samples(a, b), *_samples(b, a)])


_BUILTIN_CONVERTORS = ("StringConvertor", "PathConvertor", "IntegerConvertor", "FloatConvertor", "UUIDConvertor")


def _custom(route) -> bool:
    convs = getattr(route, "param_convertors", {}) or {}
    return any(type(c).__name__ not in _BUILTIN_CONVERTORS or type(c).__module__ != "starlette.convertors"
               for c in convs.values())


def _first_meets(a, b) -> bool:
    """The two routes' first path segments could be equal (a parameter there could be anything)."""
    sa, sb = ((getattr(r, "path_format", "") or "").lstrip("/").split("/")[0] for r in (a, b))
    return "{" in sa or "{" in sb or sa == sb


def _shape(path: str) -> str:
    """/models/{model_id} and /models/{id:str} are the same route (parameter names never matter)."""
    return re.sub(r"\{[^}]*\}", "{}", path)


def path_keys() -> set[str]:
    keys: set[str] = set()
    for p in active():
        keys |= set(getattr(p, "path_keys", set()) or set())
    return keys


def path_exception(key: str, value: str, lens) -> bool:
    for p in active():
        if p.name in lens.ext and hasattr(p, "path_exception"):
            try:
                if p.path_exception(key, value, lens):
                    return True
            except Exception:  # noqa: BLE001
                continue
    return False


def disabled() -> bool:
    return os.environ.get("MODELLENS_PLUGINS", "").strip().lower() == "none"


def note() -> str | None:
    """Why `mll doctor` / GET /doctor list no plugin (v0.9.2); None when there is something to list."""
    if _STATE["key"] is None:         # as report(): never re-discover (that would wipe setup statuses)
        discover()
    if _INFOS:
        return None
    if disabled():
        return "disabled by MODELLENS_PLUGINS=none"
    return "none (mll-modify: uv sync --extra modify)"


def version_lines() -> list[str]:
    """`--version` lines (v0.9.2): every plugin `mll doctor` lists, those not loaded marked with their status.
    Call after setup ran (see cli._version), so a plugin refused at setup() is not shown as loaded."""
    if _STATE["key"] is None:         # as report(): never re-discover (that would wipe setup statuses)
        discover()
    out = []
    for i in _INFOS.values():
        head = " ".join(x for x in ("  plugin", i.name or i.module, i.version) if x)
        out.append(head if i.status == "loaded" else f"{head} ({i.status}, see `mll doctor`)")
    return out


def report() -> list[dict]:
    """v0.24.0: each entry also has `exporters` (a loaded plugin's exporters in use: name, media type,
    suffix; empty otherwise) and, computed now, a note per exporter name withdrawn by D1 (existing keys unchanged)."""
    if _STATE["key"] is None:
        discover()
    for p in _STATE["loaded"]:
        info = _info(p)
        if info and info.status == "loaded" and hasattr(p, "doctor"):
            try:
                info.doctor = p.doctor()
            except Exception as exc:  # noqa: BLE001
                info.doctor = {"error": str(exc)}
    in_use, withdrawn = exporters(), withdrawn_exporters()
    out = []
    for i in _INFOS.values():
        d = i.as_dict()
        d["notes"] = list(d["notes"])
        d["exporters"] = [{"name": n, "media_type": e.media_type, "suffix": e.suffix}
                          for n, (pn, e) in in_use.items() if pn == i.name and i.status == "loaded"]
        if i.status == "loaded":
            for n, owners in withdrawn.items():
                if i.name in owners:
                    others = " and ".join(o for o in owners if o != i.name)
                    d["notes"].append(f"exporter {n!r} is also provided by {others}: withdrawn from both")
        out.append(d)
    return out


from . import secrets as _secrets  # noqa: E402
_secrets.register_source(_secret_source)      # v0.28.0
