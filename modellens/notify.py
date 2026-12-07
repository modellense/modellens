# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.53.0 (of both reviews): delivery targets for recorded alerts,
named in `$MODELLENS_HOME/notify.yaml`, and their own sender.

The file is read strictly: never through a symlink (O_NOFOLLOW + fstat), a regular file of at most 16 KiB, mode 0600 or
stricter and owned by the user, safe YAML without anchors, `version: 1`, at most 8 targets. Every refusal names the field,
never its value. Two kinds:

- `command`: `argv` (a list; `argv[0]` an absolute path to a regular file owned by the user or root and not group/world
  writable, checked at load and again before each run); no shell; the alert document on stdin; environment `PATH`,
  `HOME`, `LANG`, `TZ` only; stdout/stderr discarded; its own session, the process group killed after COMMAND_TIMEOUT
  or on Ctrl-C/SIGTERM; exit 0 = sent.
- `webhook`: `url` https (plain http only to the literals 127.0.0.1 and ::1), no user info, query or fragment; the path
  may carry a token and is never printed (host only everywhere); optional `header` (Authorization, X-Api-Key or
  X-Webhook-Token) whose value is read from `header_env` at send time. One POST of the document, `application/json`, no
  redirect followed, WEBHOOK_TIMEOUT, no retry; a requests Session with `trust_env = False` (no netrc, no proxy
  variables; the CA bundle of REQUESTS_CA_BUNDLE/CURL_CA_BUNDLE is still honoured), never `ChatClient`, never
  `hooks.after`: no progress line, no ledger row, no plugin sees it. Errors are fixed kinds, never exception text."""
from __future__ import annotations

import os
import re
import signal
import stat
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

MAX_FILE_BYTES = 16 * 1024
MAX_TARGETS = 8
MAX_NOTIFY = 4
COMMAND_TIMEOUT = 10.0
WEBHOOK_TIMEOUT = 10.0
NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
HEX_RE = re.compile(r"[0-9a-f]{4,}")
ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
HEADERS = ("Authorization", "X-Api-Key", "X-Webhook-Token")
LOOPBACK_HTTP = ("127.0.0.1", "::1")
ENV_ALLOW = ("PATH", "HOME", "LANG", "TZ")
KINDS = ("command", "webhook")
KEYS = {"command": {"kind", "argv"}, "webhook": {"kind", "url", "header", "header_env"}}
FIELDS = ("counts", "rows (id, name, host, result, severity, signals, changes)", "command", "schedule", "exit",
          "result", "text")
ERROR_KINDS = ("refused", "timeout", "redirect", "tls", "too large", "header", "interrupted")


class NotifyFileError(ValueError):
    pass


@dataclass(frozen=True)
class Target:
    name: str
    kind: str
    argv: list = field(default_factory=list)
    url: str | None = None
    header: str | None = None
    header_env: str | None = None


def path() -> Path:
    """`$MODELLENS_HOME/notify.yaml` (the folder is never created by reading)."""
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / "notify.yaml"


def _read(p: Path) -> str | None:
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except FileNotFoundError:
        return None
    except OSError:
        raise NotifyFileError("notify.yaml: cannot be read (a symlink is refused)") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise NotifyFileError("notify.yaml: not a regular file")
        if st.st_uid != os.getuid():
            raise NotifyFileError("notify.yaml: not owned by you")
        if st.st_mode & 0o077:
            raise NotifyFileError("notify.yaml: mode must be 0600 or stricter (it holds webhook URLs)")
        if st.st_size > MAX_FILE_BYTES:
            raise NotifyFileError("notify.yaml: larger than 16 KiB")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_FILE_BYTES:
        raise NotifyFileError("notify.yaml: larger than 16 KiB")
    try:
        return raw.decode("utf-8").removeprefix("﻿")
    except UnicodeDecodeError:
        raise NotifyFileError("notify.yaml: not UTF-8") from None


def _parse(text: str):
    import yaml
    try:
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None) is not None:
                raise NotifyFileError("notify.yaml: YAML anchors and aliases are not allowed")
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        raise NotifyFileError("notify.yaml: not valid YAML" + (f" (line {mark.line + 1})" if mark else "")) from None


def _secret_envs() -> set[str]:
    """Environment names holding a plugin's or a source's credential (r1 B1): never a webhook header's source."""
    out: set[str] = set()
    try:
        from .refdata import sources
        for s in sources.all_sources():
            if getattr(s, "credential", None):
                out.add(str(s.credential[1]))
    except Exception:  # noqa: BLE001 — a broken source list never opens a header to its variable
        pass
    return out


def program_problem(prog) -> str | None:
    """Why `argv[0]` cannot run, or None: an absolute path to a regular file owned by the user or root, not group/world
    writable."""
    if not isinstance(prog, str) or not prog or not os.path.isabs(prog) or "\x00" in prog:
        return "must start with an absolute path"
    try:
        st = os.stat(prog)
    except OSError:
        return "program not found"
    if not stat.S_ISREG(st.st_mode):
        return "program is not a regular file"
    if st.st_uid not in (os.getuid(), 0):
        return "program must be owned by you or root"
    if st.st_mode & 0o022:
        return "program must not be group or world writable"
    return None


def url_problem(url) -> str | None:
    from .detectors.endpoint import url_credential_problem
    if not isinstance(url, str) or "://" not in url or any(ord(c) < 33 or ord(c) == 127 for c in url):
        return "must be an https URL"
    if url_credential_problem(url):
        return "must be https (http only to 127.0.0.1 or ::1), with no user info, query or fragment"
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if not host:
        return "has no host"
    if u.scheme.lower() == "https":
        return None
    if u.scheme.lower() == "http" and host in LOOPBACK_HTTP:
        return None
    return "must be https (http only to 127.0.0.1 or ::1), with no user info, query or fragment"


def _target(name, raw, where: str) -> Target:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise NotifyFileError(f"{where}: a target name is lowercase letters, digits, _ and -, up to 32, starting with "
                              "a letter")
    w = f"{where}.{name}"
    if HEX_RE.fullmatch(name):
        raise NotifyFileError(f"{w}: the name looks like a model ID prefix; choose another")
    if not isinstance(raw, dict):
        raise NotifyFileError(f"{w}: must be a mapping")
    kind = raw.get("kind")
    if kind not in KINDS:
        raise NotifyFileError(f"{w}.kind: must be command or webhook")
    extra = sorted(str(k) for k in raw if k not in KEYS[kind])
    if extra:
        raise NotifyFileError(f"{w}.{extra[0][:40]}: unknown key for kind {kind}")
    if kind == "command":
        argv = raw.get("argv")
        if not isinstance(argv, list) or not 1 <= len(argv) <= 32 or not all(isinstance(a, str) and "\x00" not in a
                                                                            and len(a) <= 4096 for a in argv):
            raise NotifyFileError(f"{w}.argv: must be a list of 1-32 strings")
        why = program_problem(argv[0])
        if why:
            raise NotifyFileError(f"{w}.argv: {why}")
        return Target(name, kind, argv=list(argv))
    url = raw.get("url")
    why = url_problem(url)
    if why:
        raise NotifyFileError(f"{w}.url: {why}")
    header, env = raw.get("header"), raw.get("header_env")
    if header is not None and header not in HEADERS:
        raise NotifyFileError(f"{w}.header: must be one of {', '.join(HEADERS)}")
    if (header is None) != (env is None):
        raise NotifyFileError(f"{w}.header_env: header and header_env go together")
    if env is not None:
        if not isinstance(env, str) or not ENV_RE.fullmatch(env):
            raise NotifyFileError(f"{w}.header_env: must be an environment variable name")
        if env.upper().startswith("MODELLENS_") or env in _secret_envs():
            raise NotifyFileError(f"{w}.header_env: must not name a ModelLens or plugin secret variable")
    return Target(name, kind, url=url, header=header, header_env=env)


def load() -> dict[str, Target]:
    """Every target of notify.yaml by name ({} without the file); NotifyFileError naming the field."""
    text = _read(path())
    if text is None:
        return {}
    doc = _parse(text)
    if not isinstance(doc, dict):
        raise NotifyFileError("notify.yaml: must be a mapping with version and targets")
    extra = sorted(str(k) for k in doc if k not in ("version", "targets"))
    if extra:
        raise NotifyFileError(f"notify.yaml: {extra[0][:40]}: unknown key")
    if doc.get("version") != 1:
        raise NotifyFileError("notify.yaml: version must be 1")
    targets = doc.get("targets")
    if targets is None:
        targets = {}
    if not isinstance(targets, dict):
        raise NotifyFileError("notify.yaml: targets must be a mapping of names")
    if len(targets) > MAX_TARGETS:
        raise NotifyFileError(f"notify.yaml: targets: at most {MAX_TARGETS}")
    return {name: _target(name, raw, "targets") for name, raw in targets.items()}


def resolve(names) -> list[Target]:
    """The named targets in order (deduplicated); NotifyFileError for a bad file, KeyError(name) for an unknown one."""
    names = list(dict.fromkeys(names or ()))
    if not names:
        return []
    if len(names) > MAX_NOTIFY:
        raise NotifyFileError(f"--notify: at most {MAX_NOTIFY} targets")
    known = load()
    out = []
    for n in names:
        if n not in known:
            raise KeyError(n)
        out.append(known[n])
    return out


# ---------------------------------------------------------------- what the plan and listings show (host only)

def shown(t: Target) -> str:
    """The webhook's scheme://host:port (never the path), or the program's basename."""
    if t.kind == "command":
        return os.path.basename(t.argv[0])
    u = urlsplit(t.url)
    host = u.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    port = u.port or {"https": 443, "http": 80}.get(u.scheme.lower())
    return f"{u.scheme.lower()}://{host}:{port}"


def credentials(t: Target) -> str:
    return f"header from ${t.header_env}" if t.header_env else "none"


def plan_entry(t: Target) -> dict:
    return {"kind": t.kind, "name": t.name, "to": shown(t), "credentials": credentials(t),
            "requests": ("1 POST ≤ 64 KiB if an alert is recorded" if t.kind == "webhook"
                         else "its stdin (≤ 64 KiB) if an alert is recorded"),
            "fields": list(FIELDS)}


def plan_line(entry: dict) -> str:
    from .detectors.endpoint import escape_control as esc
    where = "(host only)" if entry["kind"] == "webhook" else "(program)"
    return (f'notify: {entry["kind"]} "{esc(entry["name"])}" → {esc(entry["to"])} {where}, {entry["requests"]}; '
            f"credentials: {esc(entry['credentials'])}; the endpoint key never")


def plan_object(targets: list[Target], notify_on: str, required: bool) -> dict:
    return {"notify_on": notify_on, "alerts": "catalogue", "required": bool(required),
            "targets": [plan_entry(t) for t in targets]}


def plan_lines(obj: dict) -> list[str]:
    out = []
    if obj.get("notify_on"):
        out.append(f"alerts: recorded in the catalogue at --notify-on {obj['notify_on']}")
    out += [plan_line(e) for e in obj.get("targets") or []]
    return out


def header_values(targets: list[Target]) -> list[str]:
    """Each webhook header's current value (for scrubbing the document; never stored)."""
    return [v for t in targets if t.header_env and (v := os.environ.get(t.header_env))]


# ---------------------------------------------------------------- delivery

def _outcome(t: Target, sent: bool, error_kind: str | None) -> dict:
    return {"target": t.name, "kind": t.kind, "sent": sent, "error_kind": error_kind}


def deliver(t: Target, data: bytes, *, key: str | None, state: dict | None = None) -> dict:
    """One delivery of the document's bytes; `{target, kind, sent, error_kind}`. Refused in a local-only scope
    (LocalOnlyBreach) and under plan-only (PlanOnlyBreach): nothing is sent."""
    from . import hooks
    hooks.check_local("deliver a notification")
    if hooks.plan_only():
        raise hooks.PlanOnlyBreach("plan only: refused to deliver a notification")
    if len(data) > 64 * 1024:
        return _outcome(t, False, "too large")
    if t.kind == "command":
        return _outcome(t, *run_command(t, data, state))
    return _outcome(t, *send_webhook(t, data, key))


def _header_value(t: Target, key: str | None) -> str | None:
    value = os.environ.get(t.header_env or "")
    if not value or any(ord(c) < 32 or ord(c) == 127 for c in value):
        return None
    if key and len(key) >= 8 and key in value:
        return None
    return value


def send_webhook(t: Target, data: bytes, key: str | None) -> tuple[bool, str | None]:
    import requests
    if url_problem(t.url):
        return False, "refused"
    headers = {"Content-Type": "application/json", "User-Agent": "ModelLens-notify", "Accept": "*/*"}
    if t.header:
        value = _header_value(t, key)
        if value is None:
            return False, "header"
        headers[t.header] = value
    verify = os.environ.get("REQUESTS_CA_BUNDLE") or os.environ.get("CURL_CA_BUNDLE") or True
    s = requests.Session()
    s.trust_env = False                        # m5: no netrc, no proxy variables
    try:
        r = s.post(t.url, data=data, headers=headers, timeout=WEBHOOK_TIMEOUT, allow_redirects=False, stream=True,
                   verify=verify)
        status = r.status_code
        r.close()
    except requests.exceptions.SSLError:
        return False, "tls"
    except requests.exceptions.Timeout:
        return False, "timeout"
    except (requests.exceptions.RequestException, OSError, ValueError):
        return False, "refused"
    finally:
        s.close()
    if 300 <= status < 400:
        return False, "redirect"
    if not 200 <= status < 300:
        return False, f"http {int(status)}"
    return True, None


def _kill_group(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


def run_command(t: Target, data: bytes, state: dict | None = None) -> tuple[bool, str | None]:
    if program_problem(t.argv[0] if t.argv else None):
        return False, "refused"
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    try:
        p = subprocess.Popen(list(t.argv), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, env=env, start_new_session=True, close_fds=True, cwd="/")
    except OSError:
        return False, "refused"
    if state is not None:
        state["child_pgid"] = p.pid
    try:
        try:
            p.communicate(data, timeout=COMMAND_TIMEOUT)
        except subprocess.TimeoutExpired:
            _kill_group(p.pid)
            p.wait()
            return False, "timeout"
        except BaseException:
            _kill_group(p.pid)
            p.wait()
            raise
    finally:
        if state is not None:
            state.pop("child_pgid", None)
    if p.returncode == 0:
        return True, None
    if state is not None and state.get("signal"):     # cut short by Ctrl-C/SIGTERM, not the program
        return False, "interrupted"
    return False, f"exit {p.returncode}"

