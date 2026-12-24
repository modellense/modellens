# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.60.0 (plan): API keys from environment variables, each bound to origins.

Owner 2026-12-10: keys come from environment variables only (no Keychain), and a key never reaches an origin it is not
bound to. An origin is (scheme, host, port), read as `endpoint.location_key` reads a URL (`probeall.origin`).

- A per-vendor variable (`VARS`) is bound to the origins of its vendor's shipped `endpoints.yaml` entries (never the
  user file).
- MODELLENS_API_KEY is bound to the origins in `$MODELLENS_HOME/keys.json` (`mll keys bind HOST`; origins only, never a
  value), to its vendor's origins when its shape names one (`free.KEY_VENDORS`), and, when its shape names no vendor, to
  the one origin of an explicit single target (the user typed or named it: today's behaviour).

`pick(url, explicit)` is the one decision. Inside a ladder command (`ladder`, a contextvar copied into worker threads)
`env_key` returns None, so the old `MODELLENS_API_KEY` fallbacks of the sending sites never add a key `pick` did not
choose. Nothing here prints, stores or returns a key except `Picked.key` to the caller that sends it.
"""
from __future__ import annotations

import contextlib
import functools
import contextvars
import ipaddress
import json
import os
import re
import socket
from dataclasses import dataclass
from typing import Any

ENV = "MODELLENS_API_KEY"
FILE = "keys.json"
VERSION = 1
MAX_BOUND = 256

# (variable, shipped endpoints.yaml names it is bound to); first match wins for one origin
VARS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("OPENAI_API_KEY", ("openai",)),
    ("ANTHROPIC_API_KEY", ("anthropic",)),
    ("OPENROUTER_API_KEY", ("openrouter", "openrouter-anth")),
    ("HF_TOKEN", ("hf-router",)),
    ("GEMINI_API_KEY", ("gemini",)),
    ("GOOGLE_API_KEY", ("gemini",)),
    ("MISTRAL_API_KEY", ("mistral",)),
    ("XAI_API_KEY", ("xai",)),
    ("DEEPSEEK_API_KEY", ("deepseek", "deepseek-anth")),
    ("GROQ_API_KEY", ("groq",)),
    ("TOGETHER_API_KEY", ("together", "together-xyz")),
    ("FIREWORKS_API_KEY", ("fireworks", "fireworks-anth", "fireworks-us", "fireworks-us-anth")),
    ("CEREBRAS_API_KEY", ("cerebras", "cerebras-public")),
    ("SAMBANOVA_API_KEY", ("sambanova",)),
    ("DEEPINFRA_API_KEY", ("deepinfra",)),
    ("NVIDIA_API_KEY", ("nvidia",)),
    ("COHERE_API_KEY", ("cohere",)),
    ("PERPLEXITY_API_KEY", ("perplexity",)),
    ("MOONSHOT_API_KEY", ("moonshot", "moonshot-anth", "moonshot-cn")),
    ("ZAI_API_KEY", ("zai", "zai-anth", "zai-coding")),
    ("MINIMAX_API_KEY", ("minimax", "minimax-anth")),
    ("DASHSCOPE_API_KEY", ("qwen-sg", "qwen-us", "qwen-bj", "qwen-hk", "qwen-anth", "qwen-us-anth", "qwen-bj-anth",
                           "qwen-hk-anth", "qwen-coding-sg", "qwen-coding-sg-anth", "qwen-token-sg",
                           "qwen-token-sg-anth")),
    ("NEBIUS_API_KEY", ("nebius",)),
    ("NOVITA_API_KEY", ("novita",)),
    ("SILICONFLOW_API_KEY", ("siliconflow", "siliconflow-cn", "siliconflow-anth")),
    ("HYPERBOLIC_API_KEY", ("hyperbolic",)),
    ("OLLAMA_API_KEY", ("ollama-cloud", "ollama-cloud-anth")),
)

AUTH_MODES = ("auto", "anonymous", "key")
SKIPPABLE = ("chat-check",)

LADDER: contextvars.ContextVar[bool] = contextvars.ContextVar("mll_keys_ladder", default=False)


@contextlib.contextmanager
def ladder():
    """A ladder command: the env fallbacks of the sending sites are off (`env_key`)."""
    tok = LADDER.set(True)
    try:
        yield
    finally:
        LADDER.reset(tok)


def env_key() -> str | None:
    """MODELLENS_API_KEY as the pre-0.60.0 fallback of a sending site; None inside a ladder command."""
    if LADDER.get():
        return None
    return os.environ.get(ENV) or None


def values() -> list[str]:
    """Every set key variable's value (for `secrets.scrub`; never printed)."""
    out = [os.environ.get(ENV)] + [os.environ.get(v) for v, _ in VARS]
    return [x for v in out if v for x in {v, v.strip()} if x]       # the stripped value is the one sent


# ---------------------------------------------------------------- origins

def origin(url: Any) -> tuple | None:
    from . import probeall
    try:
        return probeall.origin(str(url))
    except Exception:  # noqa: BLE001
        return None


def origin_text(o: tuple) -> str:
    return f"{o[0]}://{o[1]}:{o[2]}"


def parse_host(text: Any) -> tuple | None:
    """A HOST argument: a URL (its origin) or `host[:port]` (https). None when it is not one."""
    if not isinstance(text, str) or not text.strip() or any(c.isspace() for c in text.strip()):
        return None
    t = text.strip()
    if "://" not in t:
        t = "https://" + t
    from .detectors import endpoint as ep
    if ep.url_credential_problem(t) is not None:
        return None
    o = origin(t)
    if o is None or not o[1] or o[0] not in ("http", "https"):
        return None
    return o


@functools.lru_cache(maxsize=64)
def _endpoint_origins(names: tuple[str, ...]) -> frozenset:
    """only https, public shipped origins (a vendor key never goes to a loopback, private or plain
    http entry, e.g. a local ollama)."""
    from . import endpoints, hooks
    out = set()
    for e in endpoints.load(user=False)[0]:
        if e.name in names and (o := origin(e.base_url)) is not None and o[0] == "https" \
                and hooks.host_class(str(e.base_url)) not in ("loopback", "private"):
            out.add(o)
    return frozenset(out)          # the shipped file only, read once per process


def var_origins(var: str) -> set:
    names = next((n for v, n in VARS if v == var), ())
    return _endpoint_origins(names)


def shape_vendor(key: str | None) -> str | None:
    """The shipped endpoint name a key's shape names (`free.KEY_VENDORS`), else None."""
    from . import probeall
    return probeall.key_vendor(key)


def shape_origins(key: str | None) -> set:
    vendor = shape_vendor(key)
    if vendor is None:
        return set()
    group = next((n for _, n in VARS if vendor in n), (vendor,))
    return _endpoint_origins(group)


# ---------------------------------------------------------------- bindings file (origins only)

def path(create: bool = False):
    """keys.json; reading never creates mll's home (a chat or a plan-only run writes nothing of its own)."""
    from pathlib import Path

    from .paths import mll_home
    if create:
        return mll_home() / FILE
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / FILE


def bound() -> list[str]:
    """The origins MODELLENS_API_KEY is bound to (`mll keys bind`); a missing or damaged file = none."""
    p = path()
    try:
        if p.is_symlink() or not p.is_file():
            return []
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = doc.get("bound") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return []
    out = []
    for r in rows[:MAX_BOUND]:
        o = parse_host(r) if isinstance(r, str) else None
        if o is not None and origin_text(o) not in out:
            out.append(origin_text(o))
    return out


def _write(rows: list[str]) -> None:
    p = path(create=True)
    if p.is_symlink():
        raise ValueError(f"{p} is a symbolic link; not written")
    tmp = p.with_name(f".{FILE}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"version": VERSION, "bound": sorted(rows)}, fh, indent=2)
            fh.write("\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def bind(host: str) -> tuple[str, bool]:
    """Bind MODELLENS_API_KEY to HOST's origin; (origin text, whether it was added)."""
    o = parse_host(host)
    if o is None:
        raise ValueError("HOST is a URL or host[:port] (http or https, no user info, query or fragment)")
    from . import hooks
    if o[0] != "https" and hooks.host_class(f"{o[0]}://{o[1]}:{o[2]}/") != "loopback":
        raise ValueError("a key is bound over https only (plain http only to this machine: 127.0.0.1, localhost)")
    rows = bound()
    t = origin_text(o)
    if t in rows:
        return t, False
    if len(rows) >= MAX_BOUND:
        raise ValueError(f"at most {MAX_BOUND} bound origins")
    _write(rows + [t])
    return t, True


def unbind(host: str) -> tuple[str, bool]:
    o = parse_host(host)
    if o is None:
        raise ValueError("HOST is a URL or host[:port] (http or https, no user info, query or fragment)")
    rows = bound()
    t = origin_text(o)
    if t not in rows:
        return t, False
    _write([r for r in rows if r != t])
    return t, True


# ---------------------------------------------------------------- the decision

@dataclass(frozen=True)
class Picked:
    key: str
    var: str            # the variable's name (never its value)
    origin: str         # origin text
    rule: str           # bound | vendor | shape | explicit | run

    def shown(self) -> str:
        return f"{self.var} → {self.origin}"


def pick(url: Any, explicit: bool = False, run_bound: tuple | frozenset = (), *, env_value: str | None = None
         ) -> Picked | None:
    """The key for `url`'s origin, or None. `explicit`: the user typed or named this one target. `run_bound`: origins
    a deprecated `--same-key-all-hosts` binds for this run only (MODELLENS_API_KEY). `env_value`: a caller's stand-in
    for MODELLENS_API_KEY (Probe all's `key`, tests)."""
    o = origin(url)
    if o is None:
        return None
    t = origin_text(o)
    env = ((env_value if env_value is not None else os.environ.get(ENV)) or "").strip() or None
    if env and (t in bound() or t in set(run_bound)):
        return Picked(env, ENV, t, "bound" if t in bound() else "run")
    for var, _names in VARS:
        val = (os.environ.get(var) or "").strip()
        if val and o in var_origins(var):
            return Picked(val, var, t, "vendor")
    if env and o in shape_origins(env):
        return Picked(env, ENV, t, "shape")
    if env and explicit and shape_vendor(env) is None:
        return Picked(env, ENV, t, "explicit")
    return None


def stored_ok(profile: Any) -> bool:
    """rule 4 (MODELLENS_API_KEY to the one named target) for a stored profile only when mll measured
    it with a key there (`probeall.measured_with_key`: keyed-stage evidence, not keyless-only, not `auth: none`, not
    imported-only)."""
    from . import drift as dm
    from . import probeall
    try:
        return not dm.imported_only(profile) and probeall.measured_with_key(profile)
    except Exception:  # noqa: BLE001 — unreadable = no
        return False


LAN_SUFFIXES = (".local", ".lan", ".internal", ".home.arpa", ".home", ".localdomain")
SHARED_NET = ipaddress.ip_network("100.64.0.0/10")      # carrier-grade NAT; Tailscale and similar private networks


def lan_name(host: str) -> bool:
    """v0.69.1: a host that is on a private network by its name or address, in any spelling the system
    resolver reads as an address (`10.7`, `0x7f.0.0.1`, a trailing dot, an IPv4 address inside IPv6); no DNS lookup."""
    host = host.lower().rstrip(".")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        if not re.fullmatch(r"[0-9a-fx.]{1,64}", host) or "." not in host:
            return bool(host) and ("." not in host or host.endswith(LAN_SUFFIXES))
        try:
            ip = ipaddress.ip_address(socket.inet_aton(host))
        except OSError:                 # letters and dots that are a name, e.g. `cafe.de`
            return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_private or ip.is_loopback or ip.is_link_local or (ip.version == 4 and ip in SHARED_NET)


def local_host(url: Any) -> bool:
    """A loopback or private address; over plain http also a LAN name or a shared-range address (`lan_name`)."""
    from . import hooks
    try:
        if hooks.host_class(str(url)) in ("loopback", "private"):
            return True
        o = origin(url)
        return o is not None and o[0] == "http" and lan_name(o[1])
    except Exception:  # noqa: BLE001
        return False


def never_keyed(profile: Any) -> bool:
    """A profile no command sends a key to: not an endpoint, keyless-only, stored `auth: none` or imported-only."""
    from .detectors import endpoint as ep
    from . import drift as dm
    return profile is None or profile.target.kind != "endpoint" or ep.keyless_profile(profile) \
        or dm.auth_none(profile) or dm.imported_only(profile)


def keyed_origins(profiles) -> set:
    """The origins of the profiles that may get a key (a sweep's, a plugin command's)."""
    return {o for p in profiles if not never_keyed(p) and (o := origin(p.target.location)) is not None}


# v0.68.0: inside `scope(profiles)` rule 4 (an unshaped MODELLENS_API_KEY to the one named target)
# holds only when those profiles share one origin
ONE_TARGET: contextvars.ContextVar[bool] = contextvars.ContextVar("mll_keys_one_target", default=True)


SEVERAL_HOSTS = ("these profiles are on several hosts and MODELLENS_API_KEY goes to one host per run unless it is bound "
                 "(`mll keys`): run each host on its own")


# v0.69.1: the `--auth` of a plugin command, for `pick_stored` inside its `scope`
SCOPE_AUTH: contextvars.ContextVar[str] = contextvars.ContextVar("mll_keys_scope_auth", default="auto")


@contextlib.contextmanager
def scope(profiles, auth: str = "auto"):
    """One command over several stored profiles (a plugin's): the sweep's rule. `auth` (v0.69.1) as
    `mll chat --auth`: "anonymous" gives no key; "key" also gives a loopback or private profile's, for this scope only,
    and raises ValueError when a profile that may take a key gets none."""
    if auth not in AUTH_MODES:
        raise ValueError(f"auth is one of {', '.join(AUTH_MODES)}")
    profiles = [p for p in profiles if p is not None]
    if SCOPE_AUTH.get() == "anonymous":      # an inner scope never gives a key an outer one refused
        auth = "anonymous"
    tok = ONE_TARGET.set(ONE_TARGET.get() and len(keyed_origins(profiles)) <= 1)
    tok2 = SCOPE_AUTH.set(auth)
    try:
        if auth == "key":
            eps = [p for p in profiles if p.target.kind == "endpoint"]
            may = [p for p in eps if not never_keyed(p)] or eps[:1]
            if (none := next((p for p in may if pick_stored(p) is None), None)) is not None:
                several = not ONE_TARGET.get() and stored_ok(none) and shape_vendor(os.environ.get(ENV)) is None
                raise ValueError((SEVERAL_HOSTS if several and os.environ.get(ENV) else why_not_stored(none))
                                 + "; nothing was sent")
        yield
    finally:
        SCOPE_AUTH.reset(tok2)
        ONE_TARGET.reset(tok)


def pick_stored(profile: Any, explicit: bool = True, run_bound: tuple | frozenset = (), *,
                auth_key: bool = False) -> Picked | None:
    """`pick` for a stored endpoint profile: never for keyless-only, `auth: none` or imported-only profiles; rule 4 only
    when `stored_ok`. Owner 2026-12-11 (open item 1): a stored profile on a loopback or private host gets an unshaped
    MODELLENS_API_KEY only when its origin is bound (`mll keys bind`) or `--auth key` asks for it (`auth_key`): mll
    cannot tell a local server that wants no key from one that wants it."""
    if never_keyed(profile) or SCOPE_AUTH.get() == "anonymous":
        return None
    auth_key = auth_key or SCOPE_AUTH.get() == "key"
    t = profile.target
    rule4 = explicit and ONE_TARGET.get() and stored_ok(profile) and (auth_key or not local_host(t.location))
    return pick(t.location, explicit=rule4, run_bound=run_bound)


def bindable(o: tuple | None) -> bool:
    """Whether `bind` takes this origin: https, or plain http to this machine."""
    from . import hooks
    return o is not None and (o[0] == "https" or hooks.host_class(origin_text(o) + "/") == "loopback")


def local_hint(profile: Any, auth: str | None = "auto", *, auth_option: bool = True) -> str | None:
    """Re-check m3: a stored profile on a loopback/private host that mll measured with a key gets no unshaped
    MODELLENS_API_KEY unless bound; one note says so (a local server started with an API key answers 401 without it)."""
    env = os.environ.get(ENV)
    if (auth or "auto") != "auto" or not env or shape_vendor(env) is not None or profile is None:
        return None
    try:
        if profile.target.kind != "endpoint" or not local_host(profile.target.location) or not stored_ok(profile):
            return None
        if pick_stored(profile, explicit=True) is not None:
            return None
        o = origin(profile.target.location)
    except Exception:  # noqa: BLE001
        return None
    shown = origin_text(o) if o else "this host"
    if not ONE_TARGET.get() and not bindable(o):      # --auth key cannot help over several hosts
        return (f"note: {shown} is a local host over plain http: MODELLENS_API_KEY is not sent there in a command over "
                "several hosts")
    ways = ([f"bound (`mll keys bind {shown}`)"] if bindable(o) else []) + (
        ["asked for with --auth key"] if auth_option else [])
    if not ways:
        return f"note: {shown} is a local host over plain http: MODELLENS_API_KEY is not sent there"
    return f"note: {shown} is a local host: MODELLENS_API_KEY is not sent there unless " + " or ".join(ways)


def plain_http_note(profile: Any) -> str | None:
    """v0.69.1: said when a key goes unencrypted to another machine."""
    try:
        o = origin(profile.target.location) if profile.target.kind == "endpoint" else None
        if o is None or bindable(o) or o[0] != "http" or pick_stored(profile) is None:
            return None
    except Exception:  # noqa: BLE001 — a note never stops a command
        return None
    return f"note: the key goes to {origin_text(o)} without encryption: anyone on that network can read it"


def withheld_note(profile: Any, auth: str | None = "auto", *, auth_option: bool = True) -> str | None:
    """v0.68.0: one line when a set MODELLENS_API_KEY is not sent to this stored profile although it
    could take a key (a local host, another vendor's key shape, never measured with a key, one of several origins); None
    otherwise. Never a value. Inside a scope with `auth` "key" (v0.69.1): one line when the key goes to another machine
    over plain http."""
    if SCOPE_AUTH.get() == "key":
        return plain_http_note(profile)
    if (auth or "auto") != "auto" or SCOPE_AUTH.get() != "auto" or not os.environ.get(ENV):
        return None
    try:
        if never_keyed(profile) or pick_stored(profile) is not None:
            return None
        return local_hint(profile, auth, auth_option=auth_option) or \
            f"note: MODELLENS_API_KEY is not sent: {why_not(profile.target.location)}"
    except Exception:  # noqa: BLE001 — a note never stops a command
        return None


def why_not(url: Any) -> str:
    """One sentence for `--auth key` without a key (never a value)."""
    o = origin(url)
    shown = origin_text(o) if o else "this target"
    env = os.environ.get(ENV)
    if not bindable(o):
        return f"no key is bound to {shown} (over plain http a key can be bound to this machine only)"
    if env and shape_vendor(env) is not None:
        return (f"no key is bound to {shown}: MODELLENS_API_KEY looks like a {shape_vendor(env)} key and goes only to "
                f"{shape_vendor(env)}'s own hosts (`mll keys bind {shown}` to send it there)")
    return (f"no key is bound to {shown}: set its vendor's variable (`mll keys`), or MODELLENS_API_KEY and "
            f"`mll keys bind {shown}`")


def why_not_stored(profile: Any) -> str:
    """`why_not` for a stored profile: binding a host does not help one no command sends a key to."""
    if never_keyed(profile):
        return ("this profile never gets a key (it was first probed without one, needs none, or comes from an import): "
                "probe its URL with a key first")
    env = os.environ.get(ENV)
    if env and shape_vendor(env) is None and not stored_ok(profile):     # v0.69.1
        return (f"mll has not measured this profile at {origin_text(origin(profile.target.location) or ('?', '?', 0))} "
                "with a key yet: probe its URL first")
    return why_not(profile.target.location)


def status() -> dict:
    """`mll keys --json`: which variables are set and where each may go; never a value."""
    env = os.environ.get(ENV)
    rows = []
    for var, names in VARS:
        rows.append({"var": var, "set": bool((os.environ.get(var) or "").strip()), "endpoints": list(names),
                     "origins": sorted(origin_text(o) for o in var_origins(var))})
    return {"keys_version": VERSION,
            "modellens_api_key": {"var": ENV, "set": bool(env), "shape_vendor": shape_vendor(env),
                                  "bound": bound(),
                                  "shape_origins": sorted(origin_text(o) for o in shape_origins(env)),
                                  "explicit": bool(env) and shape_vendor(env) is None},
            "vars": rows, "file": str(path())}


# ---------------------------------------------------------------- tiers of evidence

TIERS = {0: "anonymous", 1: "chat check", 2: "full probe"}


def tier_of(source: Any) -> str:
    """The ladder tier an evidence item came from: "0 anonymous", "1 chat check", "2 full probe" (keyed, or a local
    server's unkeyed probe), or what it is when no
    request made it (correction, imported, reference, derived)."""
    s = str(source or "")
    if s == "user":
        return "correction"
    if s.startswith(("keyless:chat",)) or s.startswith("keyless:sig:"):
        return "1 chat check"
    if s.startswith("keyless:") or s in ("catalogue:paths:none",) or s.startswith("measure:tls"):
        return "0 anonymous"
    if s.startswith(("aimap:",)):
        return "imported"
    if s.startswith(("refdata:",)):
        return "reference"
    if s.startswith(("derived:",)):
        return "derived"
    return "2 full probe"
