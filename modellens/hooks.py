# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Request hooks for plugins (v0.16.0, plugin_api 2).

Before a command sends API requests, every loaded api-2 plugin with `before_requests(plan)` sees a `RequestPlan` and may
refuse it by raising `Veto`; any other exception refuses too (fail closed). After every HTTP request, plugins with
`after_request(record)` get a `RequestRecord`; their exceptions are caught and reported once per command.

The plan never carries the API key or the base URL (lesson 31): only the provider style, a host class, the model id
and a salted key alias. Numpy-free and click-free; no thread is started and no signal touched (DEVELOPMENT).
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import hmac
import ipaddress
import os
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

PROVIDER_HOSTS = ("api.anthropic.com", "api.openai.com")    # exact host match only (review m4)


class Veto(Exception):
    """Raised by a plugin's before_requests to refuse a command; the message says why."""


class Refused(Exception):
    """A plugin refused the command (Veto, or its hook failed). No request was sent. v0.23.0: in a plan-only run,
    `record` is the partial plan document (targets, credentials, the plugins that ran before the refusal)."""

    def __init__(self, plugin: str, reason: str):
        super().__init__(f"refused by plugin {plugin}: {reason}")
        self.plugin, self.reason = plugin, reason
        self.record: dict | None = None


class PlanOnly(Exception):
    """v0.23.0: raised instead of entering a command's request scope when `PLAN_ONLY` is set, so no request
    is ever sent. `record` is the plan document. Caught only by the CLI wrapper and the REST handlers; never
    catch it with a bare `except Exception` around `hooks.command`/`request_scope`."""

    def __init__(self, record: dict):
        super().__init__("plan only: nothing was sent")
        self.record = record


class PlanOnlyBreach(RuntimeError):
    """v0.23.0: a request was about to be sent while `PLAN_ONLY` is set; refused, nothing sent."""


class LocalOnlyBreach(RuntimeError):
    """v0.24.0: a request, or a request plan, was about to be made while `LOCAL_ONLY` is set
    (an exporter runs); refused, nothing sent. Every one raised is counted in the scope, so an exporter that catches it
    is refused all the same."""


@dataclass(frozen=True)
class ExportContext:
    """v0.24.0 (plugin_api 2 addition): what an exporter gets beside the profile. `history`: every stored
    run (ts, profile), oldest first, in full; `lens`: the real ModelLens (read it; plugins are trusted code);
    `generated_at`: the profile's `updated_at` in UTC with `Z` (D5), never the time of the export."""
    history: list
    lens: Any
    generated_at: str


@dataclass(frozen=True)
class Exporter:
    """v0.24.0 (plugin_api 2 addition): one `show --format NAME` output. `export(profile, ctx)` returns the
    whole document as text; it runs locally (no request, no plan) and writes nothing (the core writes `-o`).

    `LOCAL_ONLY`  covers the exporter's own context: mll's request paths (`ChatClient`, request scopes,
    plans) called from it are refused and counted. It does not reach threads the exporter starts (they begin with an
    empty context) or direct `urllib`/`requests`/socket use. Plugins are trusted code: an exporter must not do either."""
    media_type: str                   # e.g. "application/vnd.cyclonedx+json"
    suffix: str                       # e.g. ".cdx.json"
    export: Callable[[Any, ExportContext], str]


@dataclass(frozen=True)
class PlannedStage:
    name: str
    requests_min: int
    requests_max: int | None          # None: not bounded in advance (e.g. paged model listings)
    prompts: tuple[str, ...] = ()     # mll's own probe texts, never user secrets
    max_output_tokens: int = 0        # per request
    n: int = 1                        # samples per request
    # v0.39.0 (plugin_api 2 addition, last field): the media modalities the stage may send (`input:image`,
    # `input:audio`, `output:audio`); empty for text-only stages. A cost plugin has no price rule for them
    media: tuple[str, ...] = ()


@dataclass(frozen=True)
class RequestPlan:
    command: str
    provider: str                     # api style: openai | anthropic
    model: str | None                 # None when unknown before GET /models (review M3)
    host_class: str                   # loopback | private | public | api.anthropic.com | api.openai.com
    key_alias: str
    stages: tuple[PlannedStage, ...]
    options: dict = field(default_factory=dict)     # plugin request options, by plugin name
    confirm: Callable[[str], bool] | None = field(default=None, repr=False)   # shell on a TTY only (m5)
    part: tuple[int, int] = (1, 1)    # v0.18.0 (review F1): plan i of n guarded together for one command
    # v0.21.0 (plugin_api 2 addition): `deployment.listed_price` of the stored profile of this target (exact base URL +
    # model) with its date (`as_of`), never fetched; for display only ("endpoint reports"), never a price on file
    listed_price: dict | None = None
    # v0.23.0 (plugin_api 2 addition): the command runs with --plan-only: nothing will be sent, no confirm is asked;
    # a dict returned by before_requests is shown in the plan document under plugins[<plugin name>]
    plan_only: bool = False

    @property
    def requests_min(self) -> int:
        return sum(s.requests_min for s in self.stages)

    @property
    def requests_max(self) -> int | None:
        if any(s.requests_max is None for s in self.stages):
            return None
        return sum(s.requests_max for s in self.stages)


@dataclass(frozen=True)
class RequestRecord:
    command: str                      # "library" when no command context is active (review M2)
    provider: str
    model: str | None
    key_alias: str
    method: str
    path: str                         # the path the client added, scrubbed and escaped
    status: int | None
    outcome: str                      # ok | http_error | transport_error
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    max_tokens: int | None = None
    n: int | None = None
    error: str | None = None          # scrubbed and escaped
    host_class: str | None = None     # v0.45.0: set by `plugin_api.passive_record` only; core records: None


_LIBRARY_WARNED: set[str] = set()      # review F10: outside a command, warn once per process
_LOCK = threading.RLock()             # hook calls are serialised (review M2: MODELLENS_WORKERS > 1)
_COMMAND: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mll_command", default=None)
_CLI: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mll_cli", default=None)
# set by the interactive shell on a terminal around each line it runs (never by `mll shell -r`; review m5)
SHELL_CONFIRM: contextvars.ContextVar[Callable[[str], bool] | None] = contextvars.ContextVar("mll_shell_confirm",
                                                                                            default=None)
# v0.23.0: set by the CLI wrapper (`--plan-only`) and the REST handlers (`plan_only`) around one command
PLAN_ONLY: contextvars.ContextVar[bool] = contextvars.ContextVar("mll_plan_only", default=False)
PLAN_LABEL: contextvars.ContextVar[str | None] = contextvars.ContextVar("mll_plan_label", default=None)
# v0.23.0 F12: set by the CLI's text output; called with the plan document before any plugin sees the plan
PLAN_HEADER: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar("mll_plan_header",
                                                                                          default=None)
# v0.24.0: set around an exporter; {"reason": "export", "breaches": n}. Separate from PLAN_ONLY on
# purpose: export must not start any plan machinery
LOCAL_ONLY: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mll_local_only", default=None)
# v0.53.0: extra top-level keys of a plan-only document (`notify`, `every`), set by the drift command
# around a sweep; not a request stage, so request counts, credentials and plugin estimates are unchanged
PLAN_EXTRA: contextvars.ContextVar[dict | None] = contextvars.ContextVar("mll_plan_extra", default=None)
PLAN_VERSION = 1
LOCAL_NOTE = "no API requests (local model)"
# plan-only only: what the core prints about each plan's target (credential origin) and plugins never see; by plan id,
# the plan object kept with it so the id stays unique until the entry is taken
_TARGETS: dict[int, tuple] = {}


# ---------------------------------------------------------------- local-only scope (v0.24.0)

@contextlib.contextmanager
def local_only(reason: str = "export"):
    """Nothing in this scope may send a request or build a request plan; every attempt raises LocalOnlyBreach and is
    counted in the yielded state (`state["breaches"]`)."""
    state = {"reason": reason, "breaches": 0}
    tok = LOCAL_ONLY.set(state)
    try:
        yield state
    finally:
        LOCAL_ONLY.reset(tok)


def check_local(what: str) -> None:
    """Raise (and count) LocalOnlyBreach when a local-only scope is active; otherwise nothing."""
    state = LOCAL_ONLY.get()
    if state is not None:
        state["breaches"] += 1
        raise LocalOnlyBreach(f"{state['reason']} is local: refused to {what}")


# ---------------------------------------------------------------- plan inputs

def host_class(base_url: str) -> str:
    """From literal IPs, `localhost` and exact provider hosts only; never a DNS lookup (review m4)."""
    try:
        host = (urlsplit(base_url).hostname or "").lower()
    except ValueError:
        return "public"
    if host in PROVIDER_HOSTS:
        return host
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "public"
    if ip.is_loopback:
        return "loopback"
    return "private" if ip.is_private or ip.is_link_local else "public"


def _salt() -> bytes:
    """32 random bytes in mll_home()/key-alias-salt (0600). Written to a temporary file and linked into place, so no
    process ever reads it half-written (review r3, N5); the first link wins."""
    from .paths import mll_home
    p = mll_home() / "key-alias-salt"
    if p.exists():
        return p.read_bytes()
    tmp = p.with_name(f".key-alias-salt.{os.getpid()}.{threading.get_ident()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(32))
        try:
            os.link(tmp, p)
        except FileExistsError:
            pass
    finally:
        tmp.unlink(missing_ok=True)
    return p.read_bytes()


def key_alias(key: str | None, *, create: bool = True) -> str:
    """`MODELLENS_KEY_ALIAS`, else `key-` + 12 hex of HMAC-SHA-256(local salt, key) (review n1), else `no-key`.
    v0.23.0: `create=False` (plan-only) never writes the salt: without one it returns `key-unsalted`."""
    if os.environ.get("MODELLENS_KEY_ALIAS"):
        return os.environ["MODELLENS_KEY_ALIAS"][:64]
    if not key:
        return "no-key"
    if not create:
        p = Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / "key-alias-salt"
        if not p.is_file():
            return "key-unsalted"
        return "key-" + hmac.new(p.read_bytes(), key.encode(), hashlib.sha256).hexdigest()[:12]
    return "key-" + hmac.new(_salt(), key.encode(), hashlib.sha256).hexdigest()[:12]


# ---------------------------------------------------------------- plugins

def _listeners(method: str) -> list:
    from . import plugins
    return [p for p in plugins.active() if getattr(p, "api", None) == 2 and callable(getattr(p, method, None))]


def listening() -> bool:
    return bool(_listeners("before_requests") or _listeners("after_request"))


@contextlib.contextmanager
def cli_scope(options: dict | None = None, confirm: Callable[[str], bool] | None = None):
    """Set by the CLI around a command: the plugin request options and, in the interactive shell, a confirm."""
    tok = _CLI.set({"options": options or {}, "confirm": confirm})
    try:
        yield
    finally:
        _CLI.reset(tok)


@contextlib.contextmanager
def cap_option(plugin: str, name: str, value: float):
    """v0.28.0 (plugin_api `cap_request_option`): inside the block, plugin `plugin`'s request option `name` is at most
    `value`: the lower of the user's own value (e.g. `--max-cost`) and this one; None from the user takes this one.
    Only ever tightens (a campaign plan's `budget.max_cost` handed to mll-cost)."""
    cur = _CLI.get() or {"options": {}, "confirm": None}
    opts = {k: dict(v) for k, v in (cur.get("options") or {}).items()}
    mine = opts.setdefault(plugin, {})
    old = mine.get(name)
    mine[name] = value if old is None else min(old, value)
    tok = _CLI.set({**cur, "options": opts})
    try:
        yield
    finally:
        _CLI.reset(tok)


def shell_confirm() -> Callable[[str], bool] | None:
    return SHELL_CONFIRM.get()


def plan_only() -> bool:
    """v0.23.0: True while the current command runs with --plan-only (CLI) or `plan_only` (REST)."""
    return bool(PLAN_ONLY.get())


def _sends_no_key(style: str, auth_header: str | None, profile) -> bool:
    """v0.43.2 (A3): the client of this target is built without the key (`endpoint.client_for`: NO_AUTH)."""
    from .detectors import endpoint as ep
    try:
        return ep.effective_auth_header(style, auth_header, profile) == ep.NO_AUTH
    except ValueError:      # a header the style cannot take is refused by the command itself
        return False


def make_plan(command: str, base_url: str, provider: str, model: str | None, api_key: str | None,
              stages: list[PlannedStage], part: tuple[int, int] = (1, 1),
              listed_price: dict | None = None, *, auth_header: str | None = None, profile=None,
              no_key: bool | str = False, route_pref: dict | None = None,
              creds: dict | None = None, ladder: dict | None = None) -> RequestPlan | None:
    """The plan for this command, or None when no plugin listens (then no salt file is ever created).

    v0.23.0: in plan-only a plan is always built (`plan_only=True`, no confirm, a key alias that never
    writes the salt), and the target's credential origin is kept for the plan document from `auth_header` (the
    explicit one), `profile` (its stored header) and `no_key`; none of these reach the plan itself. v0.27.0: `route_pref`
    (the router `provider` object the run sends; None = the profile's stored one, if any) is shown in the document."""
    check_local(f"plan requests for {command}")     # v0.24.0: before the salt or any listener is touched
    from .detectors.endpoint import check_url
    check_url(base_url)         # v0.43.3 (review M2): the last net under every plan (plugins' scopes too)
    po = plan_only()
    if not po and not _listeners("before_requests"):
        return None
    cli = _CLI.get() or {}
    # v0.43.2 (A3, review M1): an `auth: none` target gets "no-key" (as --no-key does), never a salted alias
    sent_key = None if no_key or not api_key or _sends_no_key(provider, auth_header, profile) else api_key
    plan = RequestPlan(command=command, provider=provider, model=model, host_class=host_class(base_url),
                       key_alias=key_alias(sent_key, create=not po), stages=tuple(stages),
                       options=dict(cli.get("options") or {}), confirm=None if po else cli.get("confirm"), part=part,
                       listed_price=dict(listed_price) if isinstance(listed_price, dict) else None, plan_only=po)
    if po:
        from .detectors.endpoint import credential_origin
        if creds is None:       # 0.31.1: a keyed reference source passes its own origin (endpoint.source_origin)
            creds = credential_origin(base_url, provider, api_key, auth_header=auth_header, profile=profile,
                                      no_key=no_key)
        if route_pref is None and provider == "openai":       # v0.48.0 (R1): never another family's
            from .routing import stored
            sp_ = stored(profile)
            route_pref = sp_["provider"] if sp_ else None
        with _LOCK:
            _TARGETS[id(plan)] = (plan, creds, route_pref, ladder)
    return plan


KEYLESS_STAGES = ("keyless", "listing paths (no key)",     # v0.41.0: stages sent without any credential
                  "host details",                           # v0.42.0 (review M5): DNS and the RDAP registries
                  "anonymous check", "free:anonymous-check")      # v0.54.0: the anonymous check
# v0.42.0 (review M5): stages whose requests go somewhere other than the target; the plan document and text say where
STAGE_DESTINATIONS = {"host details": "the resolver and the RDAP registries (not the endpoint)"}


def _target_record(plan: RequestPlan) -> dict:
    with _LOCK:
        _, creds, route_pref, ladder = _TARGETS.pop(id(plan), (None, None, None, None))
    if creds is None:                       # a plan built elsewhere (a plugin's own make_plan): no origin known
        creds = {"sent": None, "reason": "unknown"}
    sent = creds.get("sent") is True
    unknown = creds.get("sent") is None     # F4: never "none" when the core does not know
    stages = [{"name": s.name, "requests_min": s.requests_min, "requests_max": s.requests_max,
               "max_output_tokens": s.max_output_tokens, "n": s.n,
               "credentials": "unknown" if unknown else "key" if sent and s.name not in KEYLESS_STAGES else "none",
               **({"media": list(s.media)} if getattr(s, "media", ()) else {}),     # v0.39.0: only when non-empty
               **({"to": STAGE_DESTINATIONS[s.name]} if s.name in STAGE_DESTINATIONS else {})}     # v0.42.0
              for s in plan.stages]
    out = {"part": list(plan.part), "provider": plan.provider, "model": plan.model, "host_class": plan.host_class,
           "credentials": creds, "stages": stages, "requests_min": plan.requests_min,
           "requests_max": plan.requests_max}
    if route_pref:                          # v0.27.0: only when one is sent (0.26.2's document otherwise)
        out["route_pref"] = route_pref
    if ladder:                              # v0.60.0: the check ladder of this target (names, never a key)
        out["ladder"] = ladder
    return out


def needs_confirm(targets: list[dict]) -> bool:
    """v0.60.0: True when any target sends a credential (or may: unknown) or any stage is keyed (a keyed request can
    cost money). False only for a plan that is anonymous throughout (tier 0/1, local servers without a key)."""
    for t in targets:
        if (t.get("credentials") or {}).get("sent") is not False:
            return True
        if any(s.get("credentials") != "none" and (s.get("requests_max") is None or s.get("requests_max", 0) > 0)
               for s in t.get("stages") or []):
            return True
    return False


def new_record(command: str) -> dict:
    """An empty plan document."""
    return {"plan_only": True, "command": command, "plan_version": PLAN_VERSION, "targets": [], "plugins_ran": [],
            "plugins": {}, "refused": None, "notes": []}


def _jsonable(v) -> bool:
    import json
    try:
        json.dumps(v)
    except (TypeError, ValueError):
        return False
    return True


def _run_guard(plan: RequestPlan, record: dict | None = None) -> None:
    """Every listening plugin sees the plan in loader order; the first Veto or failure raises Refused (later hooks do
    not run). In plan-only, a plugin's JSON-serialisable dict return value is kept in `record["plugins"]` (the last
    non-None value per plugin across parts) and `record["plugins_ran"]` names each plugin that ran."""
    with _LOCK:
        for p in _listeners("before_requests"):
            if record is not None and p.name not in record["plugins_ran"]:
                record["plugins_ran"].append(p.name)
            try:
                ret = p.before_requests(plan)
            except Veto as v:
                exc = Refused(p.name, str(v) or "vetoed")
                raise _with_record(exc, record) from None
            except Exception as e:  # noqa: BLE001 — fail closed
                exc = Refused(p.name, f"failed in before_requests: {type(e).__name__}: {e}")
                raise _with_record(exc, record) from None
            if record is not None and isinstance(ret, dict) and _jsonable(ret):
                record["plugins"][p.name] = ret


def _with_record(exc: Refused, record: dict | None) -> Refused:
    if record is not None:
        record["refused"] = {"plugin": exc.plugin, "reason": exc.reason}
        exc.record = record
    return exc


def _plan_only_stop(command_name: str, plans: list, notes=()) -> None:
    """Plan-only: guard every plan (collecting what plugins return), then raise PlanOnly with the document.
    v0.42.0: `notes` (the core's own, e.g. a `--max-requests` cut) go into the document's notes."""
    record = new_record(command_name)
    record["notes"] += [str(n) for n in notes]
    record.update(PLAN_EXTRA.get() or {})      # v0.53.0 (S6)
    if record.get("key_vars"):                 # v0.60.0 (owner item 4): names and origins only, never a value
        record["notes"].append("keys: " + "; ".join(f"{v} → {', '.join(o)}" for v, o in record["key_vars"].items()))
    real = [p for p in plans if p is not None]
    record["targets"] = [_target_record(p) for p in real]
    record["needs_confirm"] = needs_confirm(record["targets"])      # v0.60.0 (coordination, mll-gui)
    if not real:
        record["notes"].append(LOCAL_NOTE)
    header = PLAN_HEADER.get()
    if header is not None:                  # F12: the CLI prints the core plan lines before plugins speak
        header(record)
    for p in real:
        _run_guard(p, record)
    raise PlanOnly(record)


def stop_at_notify_plan(notify: dict, command_name: str = "notify test") -> None:
    """v0.53.0: `notify test --plan-only`: raise PlanOnly with the notify object (no endpoint
    target, no local-model note); the CLI prints "plan only: nothing was sent"."""
    record = new_record(command_name)
    record["notify"] = notify
    raise PlanOnly(record)


def guard(plan: RequestPlan | None) -> None:
    """Show the plan to every listening plugin; raises Refused. Plugin commands that send requests call this.
    v0.23.0: in plan-only it raises PlanOnly after the plugins ran, so a caller never goes on to send.
    v0.24.0: under LOCAL_ONLY it raises LocalOnlyBreach before any plugin sees the plan."""
    check_local("guard a request plan")
    if plan_only():
        _plan_only_stop(current_command() if _COMMAND.get() else (PLAN_LABEL.get() or "library"), [plan])
    if plan is None:
        return
    _run_guard(plan)


def stop_if_plan_only(command: str | None = None) -> None:
    """v0.23.0: for work that sends no request (a local model): in plan-only, raise PlanOnly with the
    note "no API requests (local model)" before anything runs; otherwise nothing."""
    if plan_only():
        _plan_only_stop(command or PLAN_LABEL.get() or current_command(), [])


@contextlib.contextmanager
def command(name: str, plan: RequestPlan | None, *, notes=()):
    """The scope of one command: plugins see the plan first (may refuse), then every request is attributed to it.
    v0.23.0: in plan-only (also with plan=None) the body never runs: PlanOnly is raised instead.
    v0.24.0: under LOCAL_ONLY it raises LocalOnlyBreach before anything runs. v0.42.0: `notes` for the
    plan-only document."""
    check_local(f"open the request scope of {name}")
    tok = _COMMAND.set({"command": name, "warned": set()})
    try:
        if plan_only():
            _plan_only_stop(name, [plan], notes)
        guard(plan)
        yield
    finally:
        _COMMAND.reset(tok)


@contextlib.contextmanager
def command_parts(name: str, plans: list):
    """v0.30.0: the scope of one core command over several plans built by the core (a drift
    sweep or `--repeat`: part i of n each, already carrying their listed price, auth header and route preference).
    Every plan is shown to the plugins once, in order, before any request (mll-cost decides on the total at part n);
    in plan-only the body never runs: PlanOnly carries every part. Under LOCAL_ONLY it raises LocalOnlyBreach."""
    check_local(f"open the request scope of {name}")
    tok = _COMMAND.set({"command": name, "warned": set()})
    try:
        if plan_only():
            _plan_only_stop(name, list(plans))
        for plan in plans:
            if plan is not None:
                _run_guard(plan)
        yield
    finally:
        _COMMAND.reset(tok)


@contextlib.contextmanager
def request_scope(command_name: str, base_url: str, provider: str, model: str | None, api_key: str | None,
                  stages: list[PlannedStage], *, more: tuple | list = (), profiles: tuple | list | None = None):
    """v0.18.0 (plugin_api): a guarded, attributed scope for a plugin command that sends requests, exactly as core
    commands get one: listening plugins see the plan (built here: host class, salted key alias; never the key or the
    base URL) and may refuse it before any request; every request inside is attributed to `command_name`.

    `more`: further targets `(base_url, provider, model, api_key, stages)` of the same command (review F1: `compare` on a
    child and a parent at different hosts or models). Every plan is shown, as part i of n, before any request.

    v0.23.0: `profiles`, keyword-only: one stored profile (or None) per target in target order, used only
    by the core for the plan-only credential origin (its stored auth header); never passed to plugins. In plan-only the
    body never runs: PlanOnly is raised after every plan was guarded. v0.24.0: under LOCAL_ONLY it raises
    LocalOnlyBreach before any plan is built (no salt written, no plugin hook called)."""
    check_local(f"open the request scope of {command_name}")
    targets = [(base_url, provider, model, api_key, stages), *more]
    profs = list(profiles or [])
    profs += [None] * (len(targets) - len(profs))
    plans = [make_plan(command_name, *t, part=(i + 1, len(targets)), profile=profs[i]) for i, t in enumerate(targets)]
    tok = _COMMAND.set({"command": command_name, "warned": set()})
    try:
        if plan_only():
            _plan_only_stop(command_name, plans)
        for plan in plans:
            if plan is not None:
                _run_guard(plan)
        yield plans[0]
    finally:
        _COMMAND.reset(tok)


def current_command() -> str:
    ctx = _COMMAND.get()
    return ctx["command"] if ctx else "library"


# v0.54.0: set around the anonymous check only (`unrecorded`): an unkeyed request bills nobody, so
# its record never reaches a plugin (no mll-cost ledger row, no usage under the no-key alias)
_UNRECORDED: contextvars.ContextVar[bool] = contextvars.ContextVar("mll_unrecorded", default=False)


@contextlib.contextmanager
def unrecorded():
    tok = _UNRECORDED.set(True)
    try:
        yield
    finally:
        _UNRECORDED.reset(tok)


def after(make_record: Callable[[str], RequestRecord]) -> None:
    """Deliver one request record (built only when someone listens). Never raises."""
    if _UNRECORDED.get():
        return
    ls = _listeners("after_request")
    if not ls:
        return
    ctx = _COMMAND.get()
    try:
        record = make_record(current_command())
    except Exception:  # noqa: BLE001
        return
    _deliver(ls, record, ctx)


def deliver_passive(make_record: Callable[[], RequestRecord]) -> None:
    """v0.45.0: one record of traffic mll did not send, through `after`'s delivery (one lock, a failure warned
    once per process, never raises). Built only when someone listens."""
    ls = _listeners("after_request")
    if not ls:
        return
    try:
        record = make_record()
    except Exception:  # noqa: BLE001
        return
    _deliver(ls, record, None)


def _deliver(ls: list, record: RequestRecord, ctx: dict | None) -> None:
    with _LOCK:
        for p in ls:
            try:
                p.after_request(record)
            except Exception as exc:  # noqa: BLE001 — a broken ledger never ends a paid-for run
                warned = ctx["warned"] if ctx else _LIBRARY_WARNED
                if p.name not in warned:
                    warned.add(p.name)
                    try:
                        sys.stderr.write(f"warning: plugin {p.name} failed in after_request "
                                         f"({type(exc).__name__}: {exc}); usage may be missing\n")
                    except (OSError, ValueError):
                        pass


def stage(name: str, requests_min: int, requests_max: int | None, prompts=(), max_output_tokens: int = 0,
          n: int = 1, media=()) -> PlannedStage:
    return PlannedStage(name, int(requests_min), None if requests_max is None else int(requests_max),
                        tuple(str(p) for p in prompts), int(max_output_tokens), int(n), tuple(str(m) for m in media))

