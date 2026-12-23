# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The GUI's flows (with): plain runs, plan → confirm with
one-time tokens and a re-plan at confirm, the keyless check before a keyed probe (W1-W5), and removal by dry run →
confirm. Every route resolves the command against the CLI's command tree itself; argv never comes from the client."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import modellens.plugin_api as plugin_api
from modellens.plugin_api import mll_home

from . import argv, docfile, introspect, paths, shellparse
from .jobs import USERINFO, Busy, clean_text
from .reads import clean_location

TOKEN_TTL = 15 * 60
TOKEN_KEEP = 16
ROUTE_NAMES = {"run": "/api/run", "plan": "/api/plan", "remove": "/api/remove/dry-run"}
# 0.7.0 ("List", review B1/M1): a targets list for `probe`, only as /api/plan's `targets_text`. The text fits
# MAX_BODY as JSON (core's own 64 KiB limit is not reached); `targets` itself stays refused as a client value
TARGETS_MAX = 60 * 1024
# 0.33.0: the CLI's `--targets` refusals, turned into "Line N: <problem>" without the usage text
_TARGETS_ERR = re.compile(r"Error: --targets:? (lines? [0-9]{1,6}(?: and [0-9]{1,6})?)(:?) ([^\n]{1,400})")
LIST_ONLY = ("parallel", "host_interval")           # accepted only together with targets_text
LIST_REFUSED = ("base_url", "model", "contribute", "contributor",       # core's P3 set and the single-target fields
                "prompts")                         # 0.19.0: core refuses --prompts with --targets
# W2: a keyless rule names the service (`nokey-<service>[-variant]`, `nf-<service>`); a few services
# answer under other names in endpoint names and hosts
SERVICE_ALIASES = {"zhipu": {"zai", "z", "bigmodel"}, "dashscope": {"qwen", "aliyuncs"},
                   "minimax": {"minimaxi"}, "gemini": {"googleapis", "google"}, "moonshot": {"kimi"},
                   "together": {"togetherai"}, "openai": {"openai"}, "fireworks": {"fireworks"}}
WARNING_TEXT = {
    "W1": "no key needed: {why}, while MODELLENS_API_KEY is set; a keyed probe sends the key anyway",
    "W2": "service differs: the service answering is not {name}; your key would go to {origin}",
    # 0.32.0: plain words, what it means and what to do; the codes are internal (ticks only)
    "W3": "ModelLens does not know this host. Your API key will be sent to {origin}. Continue only if you trust it.",
    "W3u": "ModelLens cannot tell where this command sends credentials (a plugin built its own plan). Your API key may "
           "be sent to a {host_class} host. Continue only if you trust it.",
    "W4": "keyless check failed: {error}",
    "W5": "auth scheme differs: the keyless reply names {scheme}, this plan sends {header} (choose --auth-header in "
          "the form, then plan again)",
}


def intensity_of(path, args) -> dict:
    """0.39.0: a probe plan's reply names its intensity, read from the argv it was planned with (the CLI
    default 0 when none is on it); any other command gets nothing."""
    if list(path) != ["probe"]:
        return {}
    for a in args:
        if isinstance(a, str) and a.startswith("--intensity="):
            try:
                return {"intensity": int(a.split("=", 1)[1])}
            except ValueError:
                return {}
    return {"intensity": 0}


# 0.37.0: Probe all
PROBE_ALL_HOST = re.compile(r"https?://[A-Za-z0-9.\-\[\]:]{1,300}:[0-9]{1,5}")
PROBE_ALL_HOSTS_MAX = 256
PROBE_ALL_NEEDS = "Probe all needs modellens 0.57.0 or later"
BOUND_ONLY = "--bound-keys-only"
KEYS_NEED = "keys need modellens 0.60.0 or later"
SETTINGS_NEED = "plugin settings need modellens 0.67.0 or later"


class _StoreView:
    """The gui command's store as the `lens` argument of `plugin_api.probe_all` (it reads `lens.store` only)."""

    def __init__(self, store):
        self.store = store


def ack_of(wid: str, text: str) -> str:
    """0.32.0: a tick names the warning and the text the person saw: `<id>:<12 hex>`; a changed text is a new
    tick."""
    return f"{wid}:{hashlib.sha256((wid + chr(10) + text).encode('utf-8')).hexdigest()[:12]}"


def with_acks(warnings: list[dict]) -> list[dict]:
    return [{**w, "ack": ack_of(w["id"], w["text"])} for w in warnings]


def tick_first(n: int) -> str:
    """0.32.0 (owner): one warning reads singular; the codes are never shown."""
    return "tick the warning first" if n == 1 else "tick each warning first"


def plan_digest(doc: dict) -> str:
    """0.32.0: names the plan a person saw (its essentials, as confirm compares them)."""
    return hashlib.sha256(json.dumps(essentials(doc), sort_keys=True, default=str).encode("utf-8")).hexdigest()


# core cli._print_keyless (0.44.3); 0.21.1 (backlog 187): the core's own string when it exports one (core 0.47.1)
AUTH_NOT_LEARNED = getattr(plugin_api, "KEYLESS_AUTH_NOT_LEARNED", "auth: not learned (no answer)")


class Refusal(Exception):
    def __init__(self, status: int, error: str, **extra):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra

    def payload(self) -> dict:
        return {"error": self.error, **self.extra}


class Tokens:
    """Server-side tokens: `secrets.token_urlsafe(32)`, expire after 15 minutes, only the newest 16 kept.
    0.7.0 (review M3): `on_discard(entry)` runs for every entry that leaves without being taken (drop,
    eviction past `keep`, expiry, an expired restore); `issue` sweeps expired entries first. A taken entry is the
    caller's."""

    def __init__(self, ttl: float = TOKEN_TTL, keep: int = TOKEN_KEEP, on_discard=None):
        self.ttl, self.keep = ttl, keep
        self.entries: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.on_discard = on_discard

    def _discard(self, gone: list) -> None:
        if self.on_discard is None:
            return
        for e in gone:
            try:
                self.on_discard(e)
            except Exception:  # noqa: BLE001 — bookkeeping never breaks a request
                pass

    def _expired(self, e: dict) -> bool:
        return time.monotonic() - e["created"] > self.ttl

    def _trim(self, gone: list) -> None:
        while len(self.entries) > self.keep:
            gone.append(self.entries.pop(next(iter(self.entries))))

    def issue(self, entry: dict) -> str:
        tok = secrets.token_urlsafe(32)
        gone: list = []
        with self._lock:
            for k in [k for k, e in self.entries.items() if self._expired(e)]:
                gone.append(self.entries.pop(k))
            entry["created"] = time.monotonic()
            self.entries[tok] = entry
            self._trim(gone)
        self._discard(gone)
        return tok

    def peek(self, tok) -> dict | None:
        if not isinstance(tok, str) or not tok:
            return None
        gone: list = []
        with self._lock:
            e = self.entries.get(tok)
            if e is not None and self._expired(e):
                gone.append(self.entries.pop(tok))
                e = None
        self._discard(gone)
        return e

    def take(self, tok) -> dict | None:
        with self._lock:
            e = self.entries.pop(tok, None) if isinstance(tok, str) else None
        if e is not None and self._expired(e):
            self._discard([e])
            return None
        return e

    def restore(self, tok: str, entry: dict) -> None:
        """Put a taken entry back unchanged (its age kept), unless it expired meanwhile."""
        gone: list = []
        with self._lock:
            if not self._expired(entry):
                self.entries[tok] = entry
                self._trim(gone)
            else:
                gone.append(entry)
        self._discard(gone)

    def drop(self, tok) -> None:
        with self._lock:
            e = self.entries.pop(tok, None) if isinstance(tok, str) else None
        if e is not None:
            self._discard([e])

    def clear(self) -> None:
        with self._lock:
            gone = list(self.entries.values())
            self.entries.clear()
        self._discard(gone)


def parse_plan(out: str) -> dict | None:
    try:
        doc = json.loads(out)
    except (ValueError, TypeError):
        return None
    if not isinstance(doc, dict) or doc.get("plan_only") is not True or not isinstance(doc.get("targets"), list):
        return None
    return doc


def essentials(doc: dict) -> dict:
    """Revision M4: what must not change between plan and confirm: the command, and per target its provider, model,
    host class, credentials (origin and header) and stage counts."""
    ts = []
    for t in doc.get("targets") or []:
        if not isinstance(t, dict):
            ts.append(t)
            continue
        ts.append({"part": t.get("part"), "provider": t.get("provider"), "model": t.get("model"),
                   "host_class": t.get("host_class"), "credentials": t.get("credentials"),
                   "stages": [[s.get("name"), s.get("requests_min"), s.get("requests_max"), s.get("n"),
                               s.get("credentials"), s.get("max_output_tokens")] if isinstance(s, dict) else s
                              for s in t.get("stages") or []],
                   "requests_min": t.get("requests_min"), "requests_max": t.get("requests_max")})
    return {"command": doc.get("command"), "targets": ts}


def _usd(x) -> str:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return str(x)
    return f"${x:.2f}" if x == 0 or x >= 0.01 else f"${x:.4f}"


def cost_text(doc: dict) -> str:
    c = (doc.get("plugins") or {}).get("cost")
    if not isinstance(c, dict):
        refused = doc.get("refused") or {}
        if isinstance(refused, dict) and refused.get("plugin") == "cost":      # T1: a veto returns no estimate
            return f"refused by cost: {refused.get('reason')}"
        if "cost" in (doc.get("plugins_ran") or []):
            return "no estimate: mll-cost returned none"
        return "no estimate: mll-cost not loaded"
    usd = c.get("usd")
    if c.get("priced") and isinstance(usd, list) and len(usd) == 2:
        lo, hi = usd
        return f"estimate: {_usd(lo)}" if lo == hi else f"estimate: {_usd(lo)}–{_usd(hi)}"
    if c.get("token_free"):
        return "estimate: $0 (token-free)"
    if c.get("media_unpriced"):                  # 0.14.0: never a dollar bound for a media plan
        return "no estimate: media is not priced"
    return f"no estimate: {c.get('why_unpriced') or 'not priced'}"


LARGE_PLAN = 100      # 0.26.0 (review m1): a skip stops at the plan from this many requests (summed requests_max)


def _sends_no_key(cred) -> bool:
    return isinstance(cred, dict) and cred.get("sent") is False


def _listing_read(stage) -> bool:
    """A stage that says it is a keyless read: no credential, no output asked from a model. Anything odd = no."""
    tokens = stage.get("max_output_tokens") if isinstance(stage, dict) else None
    return type(tokens) is int and tokens == 0 and stage.get("credentials") == "none"


def _counted_max(doc: dict, ts: list[dict]) -> list:
    """Each target's requests_max for the size stops (None = no maximum). Keyless listing reads do not count when the
    core says the plan is keyless throughout (`needs_confirm` literally false) and it is `free update`, or a probe or
    drift of one target: they cost nothing, and their maximum is a guard (free update) or unknown (a paged listing), so
    Run now could never run them. Sweeps, lists and prompts count as before."""
    cmd = doc.get("command")
    if doc.get("needs_confirm") is not False or not (cmd == "free update" or (cmd in ("probe", "drift") and len(ts) == 1)):
        return [t.get("requests_max") for t in ts]
    out = []
    for t in ts:
        stages = t.get("stages")
        if not isinstance(stages, list) or not stages:
            out.append(t.get("requests_max"))
            continue
        left = [s.get("requests_max") if isinstance(s, dict) else None for s in stages if not _listing_read(s)]
        out.append(sum(left) if all(type(n) is int for n in left) else None)      # an odd maximum = no maximum
    return out


def big_plan(doc: dict) -> str | None:
    """0.26.0 (review m1): why a one-click run stops at the plan even without a warning, or None."""
    ts = [t for t in doc.get("targets") or [] if isinstance(t, dict)]
    counts = _counted_max(doc, ts)
    if any(n is None for n in counts):
        return "the plan is unbounded (no request maximum): look at it before Run"
    # in a plan the core calls keyless, a target that sends no key is no credential origin, whatever reason it gives
    keyless = doc.get("needs_confirm") is False
    origins = {origin_of(t.get("credentials")) or repr(t.get("credentials")) for t in ts
               if not (keyless and _sends_no_key(t.get("credentials")))}
    if len(origins) > 1:
        return f"the plan reaches {len(origins)} credential origins: look at it before Run"
    total = sum(int(n or 0) for n in counts)
    if total >= LARGE_PLAN:
        return f"the plan sends up to {total} requests (≥ {LARGE_PLAN}): look at it before Run"
    return None


NEEDS_CONFIRM = "the plan sends a credential or a keyed request that can cost money: look at it before Run"


def needs_confirm(doc: dict) -> str | None:
    """0.39.1 (core 0.60.0's check ladder): the plan document's top-level `needs_confirm` (true when any part sends a
    credential or a keyed POST that can cost money) stops a one-click run at the plan, Plan first off included. Only a
    literal true counts; a missing field (an older core) or any other value = no stop, as before."""
    return NEEDS_CONFIRM if isinstance(doc, dict) and doc.get("needs_confirm") is True else None


def origin_of(cred: dict) -> str | None:
    if not isinstance(cred, dict) or cred.get("sent") is not True:
        return None
    return f"{cred.get('scheme')}://{cred.get('host')}:{cred.get('port')}{cred.get('path_prefix') or ''}"


def targets_refusal(stderr: str) -> str | None:
    """0.33.0: `Error: --targets line 3: …` / `--targets: line 3: …` / `--targets lines 2 and 5 name …`
    from a plan capture → "Line 3: …" / "Lines 2 and 5 name …" (the click usage lines dropped); None for anything else."""
    for ln in str(stderr or "").splitlines():
        m = _TARGETS_ERR.match(ln.strip())
        if m:
            where, colon, rest = m.groups()
            return where[:1].upper() + where[1:] + colon + " " + rest
    return None


def key_hosts(doc: dict) -> dict:
    """0.33.0: which hosts of a list plan get the key (`key_hosts`, distinct origins in plan order) and
    how many parts send none (`keyless_parts`); a part whose credentials are unknown counts as keyed (F4)."""
    hosts: list[str] = []
    keyless = 0
    for t in (doc.get("targets") if isinstance(doc, dict) else None) or []:
        if not isinstance(t, dict):
            continue
        cred = t.get("credentials")
        if isinstance(cred, dict) and cred.get("sent") is False:
            keyless += 1
            continue
        if creds_unknown(cred) or not isinstance(cred, dict):
            o = f"an unknown origin ({t.get('host_class') or 'unknown'})"
        else:
            o = f"{cred.get('scheme')}://{cred.get('host')}:{cred.get('port')}"
        o = clean_text(str(o), ())[:200]
        if o not in hosts:
            hosts.append(o)
    return {"key_hosts": hosts, "keyless_parts": keyless}


def creds_unknown(cred) -> bool:
    """F4: anything but sent True/False is "unknown", and counts as sent for W3."""
    return not isinstance(cred, dict) or cred.get("sent") not in (True, False)


def unknown_host(host_class) -> bool:
    return host_class not in ("loopback", "private") and (host_class in ("public", "unknown", None)
                                                          or not isinstance(host_class, str))


# F3: modify (mll-modify is frozen) sends data and the key to the target's API with the openai backend, the default
# for endpoint profiles; the GUI refuses that instead of running it unplanned
MODIFY = ["modify"]
REMOTE_MODIFY = "sends data to a remote API: use the terminal"


def _names_remote(value) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip()
    m = re.match(r"([A-Za-z0-9_.-]+)\s*=\s*(.*)$", v, re.S)
    if m:
        k, rest = m[1].lower(), m[2].strip().strip('"\'').lower()
        return k == "base_url" or (k == "backend" and rest == "openai")
    if v.startswith("{"):
        try:
            doc = json.loads(v)
        except (ValueError, RecursionError):
            return "base_url" in v or "openai" in v.lower()     # unreadable here: the plugin may still read it
        if isinstance(doc, dict):
            return "base_url" in doc or str(doc.get("backend", "")).lower() == "openai"
    return False


def rule_service(rule: str) -> str:
    name = rule.split("-", 1)[1] if "-" in rule else rule
    return name.split("-")[0].lower()


def target_tokens(base: str, known: dict | None) -> set:
    toks = set()
    if known is not None:
        toks |= set(re.split(r"[-_.]", str(known.get("name", "")).lower()))
    try:                                     # 0.18.2: clean_location no longer always carries a port
        host = (urlsplit(clean_location(base)).hostname or "").lower()
    except ValueError:
        host = ""
    toks |= set(re.split(r"[-.]", host))
    return {t for t in toks if t}


def service_matches(rule: str, tokens: set) -> bool:
    svc = rule_service(rule)
    return bool(({svc} | SERVICE_ALIASES.get(svc, set())) & tokens)


def w2_mismatch(sigs, base: str, known: dict | None) -> bool:
    """0.28.0: the W2 rule, one function for the plan warning and the Overview badge: the stored keyless
    signature rule ids (`nokey-<svc>`, `nf-<svc>`) name no service of the target's tokens (known endpoint name, host).
    No signature = never."""
    sigs = [s for s in (sigs or []) if isinstance(s, str) and s]
    if not sigs:
        return False
    toks = target_tokens(base, known)
    return not any(service_matches(r, toks) for r in sigs)


def _header_scheme(header) -> str:
    return "x-api-key" if header == "x-api-key" else "bearer"


# 0.7.1 (B7): the core's refusal of a keyed list over two hosts (cli.py, `probe --targets`) names a file and a flag the
# GUI does not offer; that one line is reworded, per line after the newline is stripped, every other line passes as is
TWO_HOST_TAIL = "use one file per host, or --same-key-all-hosts"
TWO_HOST_GUI = "use one list per host (the GUI sends one key to one host only)"


def gui_line(line: str) -> str:
    if line.startswith("Error: --targets line ") and line.endswith(TWO_HOST_TAIL):
        return line[:-len(TWO_HOST_TAIL)] + TWO_HOST_GUI
    return line


class Flows:
    def __init__(self, runner, reads, tree: list):
        self.runner, self.reads, self.tree = runner, reads, tree
        self.key_set = bool(runner.env.get("MODELLENS_API_KEY"))
        self.plans = Tokens(on_discard=self._discard_plan)
        self.removals = Tokens()
        self.checks = Tokens()
        self.targets_files: set[str] = set()          # 0.7.0: every live targets file (the server's stop deletes)
        self._files_lock = threading.Lock()

    # ---- shared
    @staticmethod
    def _only(body: dict, allowed: set) -> None:
        extra = sorted(str(k) for k in body if k not in allowed)
        if extra:
            raise Refusal(400, f"unexpected field(s): {', '.join(x[:40] for x in extra)}")

    def _command(self, body: dict, route: str) -> dict:
        """The command for `path`, refused unless `route` is its route. F1: a request command with its history flag
        ticked (drift --history) is a plain run."""
        path = body.get("path")
        if not isinstance(path, list) or not path or not all(isinstance(x, str) for x in path):
            raise Refusal(400, "path must be a list of command names")
        cmd = introspect.find(self.tree, path)
        if cmd is None:
            raise Refusal(403, "not a command this GUI runs")
        label = " ".join(path)
        why = introspect.excluded_reason(cmd)
        if why:
            raise Refusal(403, f"`{label}` is not run by the GUI: {why}")
        self._refuse_values(cmd, body.get("values"))         # 0.2.1 (O1): on every route
        r = introspect.route_of(cmd)
        if r == "plan" and introspect.history_requested(cmd, body.get("values")):
            r = "run"
        if r != route:
            raise Refusal(409, f"`{label}` runs through {ROUTE_NAMES[r]}")
        return cmd

    def _values(self, body: dict) -> dict:
        v = body.get("values", {})
        if not isinstance(v, dict):
            raise Refusal(400, "values must be an object")
        return v

    @staticmethod
    def _refuse_values(cmd: dict, values) -> None:
        refused = introspect.refused_values(cmd, values)          # 0.2.1 (O1): show -o / --overwrite
        if refused:
            names = ", ".join(sorted(n for n, _ in refused))
            raise Refusal(403, f"`{' '.join(cmd['path'])}` {names}: {refused[0][1]}")

    @staticmethod
    def _scan_path(cmd: dict, values: dict) -> dict:
        """0.7.0 ("Local model", review minor): `scan`'s path on every route: absolute, no NUL/CR/LF, not a
        symlink itself, an existing readable file or folder, not inside mll's home. Passed on as typed (~ expanded)."""
        if cmd["path"] != ["scan"] or not isinstance(values, dict) or argv._blank(values.get("path")):
            return values
        try:
            paths.check(values["path"], folder_ok=True, outside=str(mll_home()), name="path")
        except paths.PathRefused as exc:
            raise Refusal(400, str(exc)) from None
        if paths.inside(str(mll_home()), os.path.expanduser(values["path"])):   # 0.18.1 (row C1): `~`, `/`, …
            raise Refusal(400, "path: a folder that contains mll's own home folder is not scanned; choose the model's folder")
        return {**values, "path": os.path.expanduser(values["path"])}

    def _build(self, cmd: dict, values: dict, *, owned_ok: bool = False) -> argv.Built:
        self._refuse_values(cmd, values)
        values = self._scan_path(cmd, values)
        try:
            built = argv.build(cmd, values, resolve_id=self.reads.resolve, owned_ok=owned_ok)
        except argv.ArgvError as exc:
            raise Refusal(400, str(exc)) from None
        if cmd["path"] == ["probe"] and hasattr(plugin_api, "key_status") \
                and not ({"--no-key", "--auth=anonymous"} & set(built.opts)):      # anonymous: no key to decide
            # core 0.60.0 (owner item 5): every GUI probe, list mode included; the core decides (a stored
            # target, by every spelling it folds, gets MODELLENS_API_KEY only by binding, vendor or shape)
            built.opts.append(BOUND_ONLY)
        return built

    def _start(self, args: list, path: list, kind: str):
        try:
            return self.runner.start(args, path, kind)
        except Busy as exc:
            raise Refusal(409, str(exc)) from None

    def _keys(self) -> list:
        return self.runner.keys

    def _stderr(self, cap) -> str:
        return "\n".join(gui_line(ln) for ln in clean_text(cap.err, self._keys()).split("\n"))

    def _no_document(self, cap, what: str = "the plan") -> Refusal:
        code = cap.code
        why = "timed out" if code is None else f"exit {code}"
        return Refusal(422, f"{what} could not be read ({why}); nothing was run", exit=code,
                       stdout=clean_text(cap.out, self._keys()), stderr=self._stderr(cap))

    def _plan_capture(self, cmd: dict, b: argv.Built):
        extra = ["--plan-only"] + ([] if "--json" in b.opts else ["--json"])
        cap = self.runner.capture(b.args(extra))
        return parse_plan(cap.out), cap

    def _stored_auth(self, b: argv.Built) -> dict:
        out = {}
        for pid in b.model_ids:
            a = self.reads.stored_auth(pid)
            if a is not None:
                out[pid] = a
        return out

    # ---- plain runs (M3)
    def _history_only(self, cmd: dict, values: dict) -> None:
        allowed = introspect.history_allowed(cmd)
        extra = sorted(str(k)[:40] for k, v in values.items() if k not in allowed and not argv._blank(v))
        if extra:
            raise Refusal(400, f"`{' '.join(cmd['path'])} --history` sends no request and takes only "
                               f"{', '.join(sorted(allowed))}; {', '.join(extra)} would make it send: untick History "
                               "to plan it")

    def _modify_check(self, b: argv.Built, values: dict) -> None:
        """F3: modify --apply with the openai backend (named, or the default for an endpoint profile) or a base_url."""
        if values.get("do_apply") is not True:
            return
        items = []
        for k in ("params", "sets"):
            v = values.get(k)
            items += v if isinstance(v, list) else [v]
        remote = any(_names_remote(i) for i in items)
        if not remote:
            for pid in b.model_ids:
                if any(m["id"] == pid and m["kind"] == "endpoint" for m in self.reads.models()):
                    remote = True
        if remote:
            raise Refusal(409, f"`modify --apply` here {REMOTE_MODIFY}")

    @staticmethod
    def _applying(body: dict) -> None:
        """0.2.0: commands that write models run only through the Modify tab's token flows."""
        path, values = body.get("path"), body.get("values")
        values = values if isinstance(values, dict) else {}
        if path == ["directions"] or (path in (["modify"], ["edit-search"]) and values.get("do_apply") is True):
            label = " ".join(path) + ("" if path == ["directions"] else " --apply")
            raise Refusal(409, f"`{label}` runs through the Modify tab here: use the Modify tab: dry run → apply")

    def run(self, body: dict) -> dict:
        self._only(body, {"path", "values"})
        self._applying(body)
        cmd = self._command(body, "run")
        values = self._values(body)
        if introspect.route_of(cmd) == "plan":            # only drift --history gets here (F1)
            self._history_only(cmd, values)
        if cmd["path"] == ["endpoints", "lookup"]:       # 0.17.0: the URL box; user info is a credential
            t = values.get("targets")
            if any(isinstance(x, str) and USERINFO.search(x) for x in (t if isinstance(t, list) else [t])):
                raise Refusal(400, "targets: a URL with user info (user:password@) is not taken")
        b = self._build(cmd, values)
        if cmd["path"] == MODIFY:
            self._modify_check(b, values)
        job = self._start(b.args(), cmd["path"], "run")
        return {"job": job.id, "cmdline": job.cmdline}

    # ---- 0.26.0: Plan first off = plan and confirm in one call, through the same confirm, stopping at the plan
    @staticmethod
    def _skip(body: dict) -> bool:
        v = body.get("skip_plan", False)
        if not isinstance(v, bool):
            raise Refusal(400, "skip_plan must be true or false")
        return v

    def _run_now(self, out: dict, confirm, acks=(), expect=None) -> dict:
        """`out` is a plan reply with its token. 0.32.0: a warning stops at the plan unless the person
        ticked it as shown (its text-bound `ack`); `expect` = the digest of the plan the person saw: a different plan
        stops, the same one runs even when big. A refused confirm (busy, the plan changed) stops too, with the token
        kept only while it is still valid."""
        if any(w.get("ack") not in acks for w in out.get("warnings") or []):
            return {**out, "ran": False, "stopped": "a warning needs a look at the plan before Run"}
        seen = expect is not None and expect == out.get("plan_digest")
        if expect is not None and not seen:
            return {**out, "ran": False, "stopped": "the plan changed since you saw it: look at it before Run"}
        plan = out.get("plan") or {}
        why = None if seen else (needs_confirm(plan) or big_plan(plan))
        if why:                                  # review m1: sweeps, open-ended plans
            return {**out, "ran": False, "stopped": why}
        try:
            done = confirm({"token": out["token"]})
        except Refusal as exc:
            kept = out if self._peek_any(out["token"]) else {k: v for k, v in out.items() if k != "token"}
            return {**kept, "ran": False, "stopped": exc.error}
        return {**out, **done, "plan_cmdline": out.get("cmdline"), "ran": True}

    def _peek_any(self, tok: str) -> bool:
        return self.plans.peek(tok) is not None

    # ---- plan → confirm
    def plan(self, body: dict) -> dict:
        self._only(body, {"path", "values", "keyless_check", "check", "acks", "targets_text", "skip_plan",
                          "expect_plan"})
        expect = body.get("expect_plan")
        if expect is not None and (not isinstance(expect, str) or not re.fullmatch(r"[0-9a-f]{64}", expect)):
            raise Refusal(400, "expect_plan must be a plan digest (64 hex characters)")
        if self._skip(body):
            out = self._plan_one({k: v for k, v in body.items() if k not in ("skip_plan", "expect_plan")})
            acks = body.get("acks") if isinstance(body.get("acks"), list) else []
            return self._run_now(out, self.confirm, acks, expect)
        if expect is not None:
            raise Refusal(400, "expect_plan is taken only with skip_plan")
        return self._plan_one(body)

    def _plan_one(self, body: dict) -> dict:
        if "targets_text" in body:
            return self._plan_list(body)
        self._applying(body)
        cmd = self._command(body, "plan")
        values = self._values(body)
        b = self._build(cmd, values)
        keyed_probe = cmd["path"] == ["probe"] and values.get("no_key") is not True
        base = known = None
        if keyed_probe:
            base, known = self._resolve_target(values.get("base_url"))
        doc, cap = self._plan_capture(cmd, b)
        if doc is None:
            raise self._no_document(cap)
        common = {"plan": doc, "cmdline": argv.cmdline(b.args()), "cost": cost_text(doc),
                  "stderr": self._stderr(cap), "stored_auth": self._stored_auth(b), **intensity_of(cmd["path"], b.args())}
        if cap.code != 0:
            if doc.get("refused"):
                raise Refusal(409, "refused at plan time; nothing was sent", refused=doc["refused"], exit=cap.code,
                              **common)
            raise self._no_document(cap)
        warnings = with_acks(self._warnings(body, doc, base, known) if keyed_probe else self._unknown_warnings(doc))
        common["plan_digest"] = plan_digest(doc)
        self._check_acks(body, warnings, common)
        tok = self.plans.issue({"built": b, "path": list(cmd["path"]), "doc": doc})
        return {"token": tok, "warnings": warnings, **common}

    @staticmethod
    def _check_acks(body: dict, warnings: list[dict], common: dict) -> None:
        """A warning counts as ticked by its id (0.26.0's ticks) or its text-bound ack (0.32.0); the refusal names no
        code."""
        if not warnings:
            return
        acks = body.get("acks", [])
        if not isinstance(acks, list) or not all(isinstance(a, str) for a in acks):
            raise Refusal(400, "acks must be a list of warning ids")
        missing = [w for w in warnings if w["id"] not in acks and w["ack"] not in acks]
        if missing:
            raise Refusal(409, tick_first(len(warnings)), warnings=warnings, **common)

    def confirm(self, body: dict) -> dict:
        self._only(body, {"token"})
        tok = body.get("token")
        if not isinstance(tok, str):
            raise Refusal(400, "token must be text")
        entry = self.plans.peek(tok)
        if entry is None:
            raise Refusal(409, "token unknown, used or expired: plan again")
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        cmd = introspect.find(self.tree, entry["path"])
        bad = introspect.refused_args(cmd, entry["built"].opts) if cmd is not None else []
        bad = [x for x in bad if not self._own_list_arg(entry, x[0], cmd)]
        if bad:                                  # the stored argv is checked again, never run
            self.plans.drop(tok)
            raise Refusal(403, f"`{' '.join(entry['path'])}` {bad[0][0][:40]}: {bad[0][1]}")
        doc, cap = self._plan_capture(cmd, entry["built"])
        if doc is None or cap.code != 0:
            self.plans.drop(tok)
            raise Refusal(409, "the plan could not be made again; review it again", exit=cap.code,
                          stderr=self._stderr(cap), **({"plan": doc} if doc else {}))
        if essentials(doc) != essentials(entry["doc"]):
            self.plans.drop(tok)
            raise Refusal(409, "the plan changed; review it again", plan=doc, cost=cost_text(doc))
        tf = entry.get("targets_file")
        if tf is not None and file_sha256(tf) != entry["targets_sha256"]:
            self.plans.drop(tok)
            raise Refusal(409, "the targets list changed or is gone since the plan; plan again")
        if self.plans.take(tok) is None:
            raise Refusal(409, "token unknown, used or expired: plan again")
        b = entry["built"]
        done = (lambda job: self._remove_file(tf)) if tf is not None else None      # the job owns the file now
        try:
            job = self.runner.start(b.args(), entry["path"], "confirm", before_done=done)
        except Busy as exc:                     # F8: a job started during the re-plan: the token stays usable
            self.plans.restore(tok, entry)
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}

    # ---- 0.7.0: a targets list ("List", review B1, M1, M3)
    @staticmethod
    def _own_list_arg(entry: dict, arg: str, cmd: dict | None = None) -> bool:
        """At confirm, the refused probe options the server itself put in a list plan: exactly `--targets=<its
        file>`, and the LIST_ONLY options (their long forms from the command tree), which only a list plan carries."""
        tf = entry.get("targets_file")
        if tf is None:
            return False
        if arg == f"--targets={tf}":
            return True
        longs = tuple(o + "=" for p in (cmd or {}).get("params", []) if p["name"] in LIST_ONLY
                      for o in p.get("opts", []) if o.startswith("--"))
        return bool(longs) and arg.startswith(longs)

    def _discard_plan(self, entry: dict) -> None:
        if entry.get("targets_file"):
            self._remove_file(entry["targets_file"])

    def _remove_file(self, path: str) -> None:
        docfile.remove(path)
        with self._files_lock:
            self.targets_files.discard(path)

    def _write_targets(self, text: str) -> tuple[str, str]:
        data = text.encode("utf-8")
        path = os.path.join(self.runner.docdir(), f"targets-{secrets.token_hex(16)}.txt")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with self._files_lock:
            self.targets_files.add(path)
        try:
            try:
                view = memoryview(data)
                while view:                      # os.write may write less than asked
                    n = os.write(fd, view)
                    if n <= 0:                   # never loop on a write that makes no progress
                        raise OSError("the targets file could not be written (no progress)")
                    view = view[n:]
                os.fsync(fd)
            finally:
                os.close(fd)
        except BaseException:
            self._remove_file(path)              # 0.7.1 (B2): no partial file left until the server stops
            raise
        return path, hashlib.sha256(data).hexdigest()

    @staticmethod
    def _check_targets_text(text) -> str:
        if not isinstance(text, str):
            raise Refusal(400, "targets_text must be text")
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:              # a lone surrogate (JSON "\ud800") is no UTF-8
            raise Refusal(400, "the targets list is not valid UTF-8 text (a lone surrogate)") from None
        if len(text.encode("utf-8")) > TARGETS_MAX:
            raise Refusal(413, f"the targets list is larger than {TARGETS_MAX // 1024} KiB")
        if "\x00" in text:
            raise Refusal(400, "the targets list holds a NUL character")
        if not any(ln.strip() and not ln.lstrip().startswith("#") for ln in text.splitlines()):
            raise Refusal(400, "the targets list is empty: one `URL|NAME` or `URL|NAME MODEL` per line")
        for i, ln in enumerate(text.split("\n"), 1):     # 0.33.0: lines counted as core counts them
            if USERINFO.search(ln):
                raise Refusal(400, f"Line {i}: a URL with user info (user:password@) is not taken; the key comes "
                                   "from MODELLENS_API_KEY")
        return text

    def _plan_list(self, body: dict) -> dict:
        if body.get("path") != ["probe"]:
            raise Refusal(403, "a targets list is planned only for `probe`")
        if body.get("keyless_check") not in (None, False) or body.get("check") not in (None, ""):
            raise Refusal(400, "a targets list has no keyless check: untick it")
        text = self._check_targets_text(body.get("targets_text"))
        self._check_targets_lines(text)
        values = self._values(body)
        cmd = self._command({"path": ["probe"],
                             "values": {k: v for k, v in values.items() if k not in LIST_ONLY}}, "plan")
        both = sorted(k for k in LIST_REFUSED if not argv._blank(values.get(k)))
        if both:
            raise Refusal(403, f"`probe` with a targets list takes no {', '.join(both)}: each line names its target")
        path, digest = self._write_targets(text)
        owned = True                             # the plan call owns the file until a token is issued
        try:
            try:
                b = argv.build(cmd, {**values, "targets": path}, resolve_id=self.reads.resolve)
            except argv.ArgvError as exc:
                raise Refusal(400, str(exc)) from None
            if hasattr(plugin_api, "key_status") and not ({"--no-key", "--auth=anonymous"} & set(b.opts)):
                b.opts.append(BOUND_ONLY)        # list mode too (the core decides per stored target)
            doc, cap = self._plan_capture(cmd, b)
            if doc is None:
                plain = targets_refusal(self._stderr(cap))
                if plain:
                    raise Refusal(400, plain, exit=cap.code)
                raise self._no_document(cap)
            common = {"plan": doc, "cmdline": argv.cmdline(b.args()),
                      "cost": cost_text(doc), "stderr": self._stderr(cap), "stored_auth": {}, **key_hosts(doc),
                      **intensity_of(["probe"], b.args())}
            if cap.code != 0:
                if doc.get("refused"):
                    raise Refusal(409, "refused at plan time; nothing was sent", refused=doc["refused"],
                                  exit=cap.code, **common)
                raise self._no_document(cap)
            warnings = with_acks(self._list_warnings(doc))
            common["plan_digest"] = plan_digest(doc)
            self._check_acks(body, warnings, common)
            tok = self.plans.issue({"built": b, "path": ["probe"], "doc": doc, "targets_file": path,
                                    "targets_sha256": digest})
            owned = False                        # the token entry owns it now (Tokens.on_discard)
            return {"token": tok, "warnings": warnings, **common}
        finally:
            if owned:
                self._remove_file(path)

    @staticmethod
    def _check_targets_lines(text: str) -> None:
        """0.33.0: the core's own parse of the list before any file or subprocess, so a bad line is
        named in plain words ("Line 3: …"), never as CLI usage text. Capability check: an older core has no
        `targets_check`, and the CLI's refusal is mapped afterwards (`targets_refusal`)."""
        check = getattr(plugin_api, "targets_check", None)
        if check is None:
            return
        res = check(text)
        if isinstance(res, dict) and not res.get("ok"):
            problem = str(res.get("problem") or "the list could not be read")[:300]
            line = res.get("line")
            raise Refusal(400, f"Line {line}: {problem}" if isinstance(line, int) else problem[:1].upper() + problem[1:])

    # ---- 0.37.0 (review M1): Probe all. The parts come from the core (`plugin_api.probe_all`), read
    # under reads.lock from the gui command's store; the client names a part by number and digest, never its lines
    PROBE_ALL_KEYS = {"keyed", "hosts", "part", "digest", "chat_check", "acks", "skip_plan", "expect_plan",
                      "intensity",                    # 0.39.0: every part at this intensity
                      "verbose"}                      # 0.52.0: one progress line per request (the 3D skin reads them)

    @staticmethod
    def probe_all_hosts(hosts) -> tuple:
        if hosts is None:
            return ()
        if not isinstance(hosts, list) or len(hosts) > PROBE_ALL_HOSTS_MAX or \
                not all(isinstance(h, str) and PROBE_ALL_HOST.fullmatch(h) for h in hosts):
            raise Refusal(400, "hosts must be a list of origins (scheme://host:port)")
        return tuple(hosts)

    def probe_all_doc(self, keyed: bool, hosts: tuple) -> dict:
        fn = getattr(plugin_api, "probe_all", None)
        if fn is None:
            raise Refusal(503, PROBE_ALL_NEEDS)
        with self.reads.lock:
            return fn(_StoreView(self.reads.store), keyed=bool(keyed), hosts=hosts)

    def probe_all_summary(self, keyed: bool, hosts: tuple) -> dict:
        doc = self.probe_all_doc(keyed, hosts)
        out = {k: v for k, v in doc.items() if k != "parts"}
        out["parts"] = [{k: v for k, v in p.items() if k != "lines"} for p in doc.get("parts", [])]
        return out

    # ---- 0.40.0 (core 0.60.0, check ladder): the keys panel and the per-host consent (`mll keys bind`); the GUI never
    # sees a key value: plugin_api gives names, set/unset and origins only
    @staticmethod
    def keys_status() -> dict:
        fn = getattr(plugin_api, "key_status", None)
        if fn is None:
            raise Refusal(503, KEYS_NEED)
        doc = fn()
        m = doc.get("modellens_api_key") or {}
        return {"modellens_api_key": {k: m.get(k) for k in ("var", "set", "shape_vendor", "bound", "shape_origins")},
                "vars": [{k: r.get(k) for k in ("var", "set", "origins")} for r in doc.get("vars") or []]}

    # ---- 0.53.0 (core 0.67.0): the settings plugins declare; checked and kept by the core
    @staticmethod
    def settings() -> dict:
        fn = getattr(plugin_api, "plugin_settings_doc", None)
        if fn is None:
            return {"available": False, "reason": SETTINGS_NEED, "plugins": [], "problem": None}
        return {"available": True, "reason": None, **fn()}

    def settings_set(self, body: dict) -> dict:
        """{plugin, key, value} keeps a value; {plugin, key, reset: true} goes back to the default."""
        self._only(body, {"plugin", "key", "value", "reset"})
        if getattr(plugin_api, "set_plugin_setting", None) is None:
            raise Refusal(503, SETTINGS_NEED)
        plugin, key = body.get("plugin"), body.get("key")
        if not isinstance(plugin, str) or not isinstance(key, str):
            raise Refusal(400, "plugin and key must be names")
        if ("value" in body) == ("reset" in body) or body.get("reset", True) is not True:
            raise Refusal(400, "give a value, or reset: true")
        try:
            value = plugin_api.reset_plugin_setting(plugin, key) if "reset" in body else \
                plugin_api.set_plugin_setting(plugin, key, body["value"])
        except ValueError as exc:
            raise Refusal(400, str(exc)[:400]) from None
        except OSError as exc:
            raise Refusal(500, f"the settings file could not be written: {exc.strerror or type(exc).__name__}") from None
        return {"plugin": plugin, "key": key, "value": value}

    def _bind(self, body: dict, unbind: bool) -> dict:
        self._only(body, {"host"})
        host = body.get("host")
        if not isinstance(host, str) or not PROBE_ALL_HOST.fullmatch(host):
            raise Refusal(400, "host must be an origin (scheme://host:port)")
        fn = getattr(plugin_api, "key_unbind" if unbind else "key_bind", None)
        if fn is None:
            raise Refusal(503, KEYS_NEED)
        if not unbind:            # only a host Probe all offered (measured with a key, never assumed)
            offered = {h.get("origin") for h in self.probe_all_doc(True, ()).get("key_hosts") or []}
            if host not in offered:
                raise Refusal(400, "only a host Probe all offers for the key can be ticked")
        try:
            origin, changed = fn(host)
        except ValueError as e:
            raise Refusal(400, str(e)[:200]) from None
        return {"origin": origin, "changed": changed, "bound": not unbind}

    def keys_bind(self, body: dict) -> dict:
        return self._bind(body, False)

    def keys_unbind(self, body: dict) -> dict:
        return self._bind(body, True)

    def probe_all_plan(self, body: dict) -> dict:
        self._only(body, self.PROBE_ALL_KEYS)
        keyed = body.get("keyed", True)               # 0.40.0: optional (the switch is gone); false = all anonymous
        if not isinstance(keyed, bool):
            raise Refusal(400, "keyed must be true or false")
        hosts = self.probe_all_hosts(body.get("hosts"))
        n, digest = body.get("part"), body.get("digest")
        if not isinstance(n, int) or isinstance(n, bool) or not isinstance(digest, str) or \
                not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise Refusal(400, "part must be a number and digest the parts' digest (64 hex characters)")
        chat = body.get("chat_check", False)
        if not isinstance(chat, bool):
            raise Refusal(400, "chat_check must be true or false")
        level = body.get("intensity", 0)
        if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 9:
            raise Refusal(400, "intensity must be a whole number 0-9")
        verbose = body.get("verbose", False)
        if not isinstance(verbose, bool):
            raise Refusal(400, "verbose must be true or false")
        doc = self.probe_all_doc(keyed, hosts)
        if doc.get("digest") != digest:
            raise Refusal(409, "the catalogue changed since the parts were read: read them again")
        parts = doc.get("parts") or []
        if not 1 <= n <= len(parts):
            raise Refusal(400, f"part must be 1 to {len(parts)}")
        part = parts[n - 1]
        if part["kind"] == "keyed" and body.get("skip_plan") not in (None, False):
            raise Refusal(400, "a part that sends your key is always planned first: press Plan")
        values: dict = {"style": part["style"]}             # always explicit: a stored style is never re-guessed
        # 0.40.0 (core 0.60.0): an anonymous part is `--auth anonymous` (tier 0, and the chat check when due: chat_check
        # is accepted and ignored); a keyed part is `--auth key` (refused when no key is bound to its host any more)
        if part["kind"] == "anonymous" and getattr(plugin_api, "key_status", None) is not None:
            values["auth"] = "anonymous"
        elif part["kind"] == "anonymous":
            values["no_key"] = True
            if chat and part.get("chat_ok"):
                values["chat_check"] = True
        else:
            if getattr(plugin_api, "key_status", None) is not None:
                values["auth"] = "key"
            if part.get("auth_header"):
                values["auth_header"] = part["auth_header"]
        if level:                                         # 0 = the CLI default: never on the argv
            values["intensity"] = str(level)
        if verbose:
            values["verbose"] = True
        inner = {"path": ["probe"], "values": values, "targets_text": "\n".join(part["lines"]) + "\n",
                 "acks": body.get("acks") if isinstance(body.get("acks"), list) else []}
        for k in ("skip_plan", "expect_plan"):
            if k in body:
                inner[k] = body[k]
        out = self.plan(inner)
        return {**out, "part": n, "kind": part["kind"], "origin": part.get("origin")}

    def _known_origins(self) -> set:
        eps, _ = self._endpoints()
        out = set()
        for e in eps:
            try:
                u = urlsplit(str(e.get("base_url", "")))
                out.add((u.scheme, (u.hostname or "").lower(), u.port or (443 if u.scheme == "https" else 80)))
            except ValueError:
                continue
        return out

    def _list_warnings(self, doc: dict) -> list[dict]:
        """Review M1: W3 (W3u) over every target, one per distinct credential origin; no W1/W2/W5 for lists."""
        texts: list[str] = []
        seen: set = set()
        known = None
        for t in doc.get("targets") or []:
            if not isinstance(t, dict):
                continue
            cred = t.get("credentials")
            if creds_unknown(cred) and unknown_host(t.get("host_class")):
                key = ("unknown", t.get("host_class"))
                text = WARNING_TEXT["W3u"].format(host_class=t.get("host_class") or "unknown")
            elif origin_of(cred) is not None and t.get("host_class") == "public":
                if known is None:
                    known = self._known_origins()
                if (cred.get("scheme"), str(cred.get("host", "")).lower(), cred.get("port")) in known:
                    continue
                key = origin_of(cred)
                text = WARNING_TEXT["W3"].format(origin=key)
            else:
                continue
            if key not in seen:
                seen.add(key)
                texts.append(text)
        return [{"id": "W3" if i == 0 else f"W3-{i + 1}", "text": t} for i, t in enumerate(texts)]

    def close(self) -> None:
        """The server's stop: the last owner of every targets file still there."""
        self.plans.clear()
        with self._files_lock:
            left = list(self.targets_files)
        for p in left:
            self._remove_file(p)

    # ---- 0.7.0: the GUI shell's parse: parsing only, never a subprocess
    def shell_parse(self, body: dict) -> dict:
        self._only(body, {"line"})
        line = body.get("line")
        keys = self._keys()
        try:
            out = shellparse.parse(self.tree, line, keys)
        except shellparse.ShellRefused as exc:
            kept = None if exc.secret or not isinstance(line, str) else \
                clean_text(line[:shellparse.MAX_LINE], keys)
            raise Refusal(400, exc.error, secret=exc.secret, kept=kept) from None
        return {**out, "kept": clean_text(line, keys)}

    # ---- the keyless check
    def _endpoints(self) -> tuple[list, str | None]:
        cap = self.runner.capture(["endpoints", "--json"])
        if cap.code == 0:
            try:
                rows = json.loads(cap.out)
                if isinstance(rows, list):
                    return [r for r in rows if isinstance(r, dict)], None
            except ValueError:
                pass
        return [], clean_text(cap.err, self._keys()) or f"exit {cap.code}"

    def _resolve_target(self, value) -> tuple[str, dict | None]:
        """The resolved base URL and the known endpoint (by name, or a URL equal to its base URL), as the CLI resolves
        `URL|NAME` (a URL always wins)."""
        if not isinstance(value, str) or not value:
            raise Refusal(400, "base_url: a URL or a known endpoint name is needed")
        eps, _ = self._endpoints()
        if "://" in value:
            norm = value.rstrip("/")
            return value, next((e for e in eps if str(e.get("base_url", "")).rstrip("/") == norm), None)
        e = next((e for e in eps if e.get("name") == value), None)
        return (str(e["base_url"]), e) if e else (value, None)

    @staticmethod
    def _known_view(known: dict | None) -> dict | None:
        if known is None:
            return None
        return {"name": known.get("name"), "location": clean_location(known.get("base_url")),
                "style": known.get("api_style"), "auth": known.get("auth"), "region": known.get("region")}

    def keyless(self, body: dict) -> dict:
        self._only(body, {"path", "values"})
        if body.get("path", ["probe"]) != ["probe"]:
            raise Refusal(400, "the keyless check is a probe")
        cmd = self._command({"path": ["probe"]}, "plan")
        values = self._values(body)
        self._refuse_values(cmd, values)                 # 0.7.0: `targets` & co. refused here too, never dropped
        sub = {k: values[k] for k in ("base_url", "model", "style") if k in values}
        sub["no_key"] = True
        if getattr(plugin_api, "key_status", None) is not None:
            sub["skip"] = ["chat-check"]      # 0.40.0 (core 0.60.0): the keyless check stays one GET, never the chat check
        b = self._build(cmd, sub)
        base, known = self._resolve_target(values.get("base_url"))
        doc, cap = self._plan_capture(cmd, b)
        if doc is None or (cap.code != 0 and not doc.get("refused")):
            raise self._no_document(cap, "the keyless check's plan")
        if cap.code != 0:
            raise Refusal(409, "the keyless check was refused at plan time", plan=doc, refused=doc["refused"],
                          stderr=self._stderr(cap))
        if any((t.get("credentials") or {}).get("sent") is not False for t in doc["targets"]):
            raise Refusal(409, "the keyless check's plan would send credentials; nothing was run", plan=doc)
        since = datetime.now(timezone.utc).isoformat()
        job = self._start(b.args(), ["probe"], "keyless")
        t = doc["targets"][0] if doc["targets"] else {}
        check = self.checks.issue({"base": base, "known": known, "provider": t.get("provider"),
                                   "model": t.get("model"), "since": since, "job": job.id, "result": None})
        return {"check": check, "job": job.id, "plan": doc, "cmdline": job.cmdline, "location": clean_location(base),
                "known": self._known_view(known)}

    def _check_result(self, entry: dict) -> dict:
        if entry["result"] is not None:
            return entry["result"]
        job = self.runner.get(entry["job"])
        base = {"location": clean_location(entry["base"]), "known": self._known_view(entry["known"])}
        if job is None:
            return {"ok": False, "error": "the check's output is gone", **base}
        if job.returncode != 0:
            res = {"ok": False, "error": ("stopped; see its output" if job.stopped() else
                                          f"exit {job.returncode} ({job.snapshot(0)['meaning']}); see its output"),
                   **base}
        else:
            r = self.reads.keyless_result(entry["base"], entry["model"], entry["since"],
                                          style=entry.get("provider"))   # 0.21.2: the plan's style (core 0.48.0 M1)
            res = ({"ok": False, "error": "exit 0, but no profile was written by this check", **base} if r is None
                   else {"ok": True, **r, **base})
            if r is not None:                    # 0.20.4 (backlog 175): the core's own line says whether auth was learned
                res["auth_learned"] = not any(AUTH_NOT_LEARNED in ln.get("t", "") for ln in job.lines)
        entry["result"] = res
        return res

    def keyless_status(self, tok: str) -> dict:
        entry = self.checks.peek(tok)
        if entry is None:
            raise Refusal(404, "unknown or expired keyless check")
        job = self.runner.get(entry["job"])
        if job is not None and not job.done:
            return {"state": "running", "job": entry["job"]}
        return {"state": "done", "job": entry["job"], "result": self._check_result(entry)}

    @staticmethod
    def _unknown_warnings(doc: dict) -> list[dict]:
        """F4: a target whose credential origin the core does not know (a plugin's own plan) on a host that is not
        loopback/private needs W3 on any planned command."""
        for t in doc.get("targets") or []:
            if isinstance(t, dict) and creds_unknown(t.get("credentials")) and unknown_host(t.get("host_class")):
                return [{"id": "W3", "text": WARNING_TEXT["W3u"].format(host_class=t.get("host_class") or "unknown")}]
        return []

    def _warnings(self, body: dict, doc: dict, base: str, known: dict | None) -> list[dict]:
        t = doc["targets"][0] if doc.get("targets") else {}
        cred = t.get("credentials") or {}
        origin = origin_of(cred)
        unknown = creds_unknown(t.get("credentials"))
        sent = origin is not None                 # W2/W5 need a known origin; W3 also covers unknown (F4)
        on = body.get("keyless_check", True)
        if not isinstance(on, bool):
            raise Refusal(400, "keyless_check must be true or false")
        out: dict[str, str] = {}
        if on:
            tok = body.get("check")
            entry = self.checks.peek(tok)
            if entry is None:
                raise Refusal(409, "run the keyless check first (or untick it)")
            if (entry["base"], entry["provider"], entry["model"]) != (base, t.get("provider"), t.get("model")):
                self.checks.drop(tok)
                raise Refusal(409, "the target changed since the keyless check: run the keyless check again",
                              invalidated=True)
            job = self.runner.get(entry["job"])
            if job is not None and not job.done:
                raise Refusal(409, "the keyless check is still running")
            res = self._check_result(entry)
            if not res["ok"]:
                out["W4"] = WARNING_TEXT["W4"].format(error=res["error"])
            else:
                auth = res.get("auth")
                if self.key_set and (auth == "public listing" or (known or {}).get("auth") == "none"):
                    why = "the listing is public" if auth == "public listing" else \
                        f"known endpoint {known.get('name')} expects no key"
                    out["W1"] = WARNING_TEXT["W1"].format(why=why)
                sigs = res.get("signatures") or []
                identifiable = known is not None or t.get("host_class") not in ("loopback", "private")
                if sent and identifiable and w2_mismatch(sigs, base, known):
                    name = known.get("name") if known else clean_location(base)
                    out["W2"] = WARNING_TEXT["W2"].format(name=name, origin=origin)
                m = re.fullmatch(r"required \((x-api-key|bearer)\)", str(auth or ""))
                if sent and m and m[1] != _header_scheme(cred.get("header")):
                    out["W5"] = WARNING_TEXT["W5"].format(scheme=m[1], header=cred.get("header"))
        if unknown and unknown_host(t.get("host_class")) and known is None:     # F4
            out["W3"] = WARNING_TEXT["W3u"].format(host_class=t.get("host_class") or "unknown")
        elif sent and t.get("host_class") == "public" and known is None:      # check or not
            out["W3"] = WARNING_TEXT["W3"].format(origin=origin)
        return [{"id": k, "text": out[k]} for k in sorted(out)]

    # ---- removal
    def _remove_cmd(self) -> dict:
        cmd = introspect.find(self.tree, ["remove"])
        if cmd is None:
            raise Refusal(403, "remove is not available")
        return cmd

    def remove_dry_run(self, body: dict) -> dict:
        self._only(body, {"values"})
        values = self._values(body)
        allowed = {"model_ids", "family", "kind", "force"}
        for k in values:
            if k in ("yes", "dry_run", "as_json", "plan_only"):
                raise Refusal(400, f"{k} is set by the GUI's flow, not by a form value")
            if k not in allowed:
                raise Refusal(400, f"unknown parameter for `remove`: {str(k)[:40]}")
        force = values.get("force", False)
        if not isinstance(force, bool):
            raise Refusal(400, "force: expected true or false")
        ids = values.get("model_ids") or []
        if not isinstance(ids, list):
            raise Refusal(400, "model_ids must be a list")
        ids = [i for i in ids if i not in (None, "")]
        family, kind = values.get("family") or None, values.get("kind") or None
        if ids and (family is not None or kind is not None):
            raise Refusal(400, "name the profiles or use family/kind, not both")
        if not ids and family is None and kind is None:
            raise Refusal(400, "name the profiles to remove or choose a family/kind")
        cmd = self._remove_cmd()
        b = self._build(cmd, {"model_ids": ids, "family": family, "kind": kind, "dry_run": True, "force": force,
                              "as_json": True}, owned_ok=True)
        cap = self.runner.capture(b.args())
        try:
            doc = json.loads(cap.out)
        except (ValueError, TypeError):
            doc = None
        if not isinstance(doc, dict) or doc.get("dry_run") is not True or not isinstance(doc.get("removed"), list):
            raise self._no_document(cap, "the dry run")
        common = {"cmdline": argv.cmdline(b.args()), "stderr": self._stderr(cap), "refused": doc.get("refused"),
                  "errors": doc.get("errors"), "stopped": doc.get("stopped"), "already_gone": doc.get("already_gone")}
        if cap.code != 0 or not doc["removed"]:
            raise Refusal(409, "the dry run removes nothing; nothing to confirm", exit=cap.code, **common)
        rm = [str((r.get("profile") or {}).get("id")) for r in doc["removed"] if isinstance(r, dict)]
        rows = {m["id"]: m for m in self.reads.models()}
        items = []
        for r in doc["removed"]:
            pid = str((r.get("profile") or {}).get("id"))
            m = rows.get(pid, {})
            items.append({"id": pid, "kind": m.get("kind"), "family": m.get("family"), "name": m.get("name"),
                          "location": m.get("location"), "history": len(r.get("history") or []),
                          "evals": len(r.get("evals") or []), "jobs": len(r.get("jobs") or []),
                          "corrections": self.reads.corrections(pid),       # 0.17.0 (review M5c)
                          "fields": self.reads.fields(pid)})                 # 0.18.3 (E4)
        whole = set(rm) == self.reads.ids()
        tok = self.removals.issue({"ids": rm, "force": force, "whole": whole})
        return {"token": tok, "items": items, "count": len(rm), "whole_catalogue": whole, **common}

    def remove_confirm(self, body: dict) -> dict:
        self._only(body, {"token", "typed_count"})
        entry = self.removals.peek(body.get("token"))
        if entry is None:
            raise Refusal(409, "token unknown, used or expired: run the dry run again")
        n = len(entry["ids"])
        if entry["whole"] or set(entry["ids"]) == self.reads.ids():
            typed = body.get("typed_count")
            ok = (isinstance(typed, int) and not isinstance(typed, bool) and typed == n) or \
                 (isinstance(typed, str) and typed.strip() == str(n))
            if not ok:
                raise Refusal(400, f"this removes the whole catalogue: type the number of profiles ({n}) to confirm")
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        if self.removals.take(body.get("token")) is None:
            raise Refusal(409, "token unknown, used or expired: run the dry run again")
        b = self._build(self._remove_cmd(), {"model_ids": entry["ids"], "yes": True, "force": entry["force"],
                                             "as_json": True}, owned_ok=True)
        try:
            job = self.runner.start(b.args(), ["remove"], "remove")
        except Busy as exc:                     # F8: as at confirm, a busy slot keeps the token
            self.removals.restore(body.get("token"), entry)
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}


def file_sha256(path: str) -> str | None:
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None
