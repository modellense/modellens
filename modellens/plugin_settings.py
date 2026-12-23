# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.67.0: settings a plugin declares as data, and the values the user chose for them.

A plugin (api 2) has `settings -> list[plugin_api.Setting]`; the web page (mll-gui) draws them in its Settings panel under
the plugin's own entry, and the plugin reads them with `plugin_api.plugin_settings("<its name>")` inside a command or `setup`.
Values live in `$MODELLENS_HOME/plugin-settings.json` (0600), only where they differ from the default. Not for keys or other
secrets: a text that looks like one is refused."""
from __future__ import annotations

import contextlib
import json
import math
import os
import re
import threading
from dataclasses import dataclass
from typing import Any

FILE, VERSION = "plugin-settings.json", 1
MAX_BYTES, MAX_SETTINGS, MAX_CHOICES, MAX_TEXT = 256 * 1024, 40, 40, 200
KINDS = ("switch", "choice", "number", "text")
KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,39}")
_LOCK = threading.Lock()


class SettingError(ValueError):
    """A setting or value that is refused, with the reason in words."""


@dataclass(frozen=True)
class Setting:
    """One setting. `kind`: switch (bool), choice (one of `choices`: strings or (value, label) pairs), number (int or float
    between `min` and `max` when given; whole numbers only when `default` is an int) or text (one line)."""
    key: str
    label: str
    kind: str
    default: Any
    help: str = ""
    choices: tuple = ()
    min: float | None = None
    max: float | None = None

    def pairs(self) -> list[tuple[str, str]]:
        return [(c, c) if isinstance(c, str) else (c[0], c[1]) for c in self.choices]


def _is_line(v: Any, cap: int, empty: bool = False) -> bool:
    return isinstance(v, str) and len(v) <= cap and v.isprintable() and (empty or bool(v.strip()))


def _is_number(v: Any) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:                # an int too large for a float
        return False


def check(s: Setting, value: Any) -> Any:
    """`value` as this setting keeps it, or SettingError."""
    if s.kind == "switch":
        if not isinstance(value, bool):
            raise SettingError(f"{s.key} must be true or false")
        return value
    if s.kind == "choice":
        if not isinstance(value, str) or value not in [v for v, _ in s.pairs()]:
            raise SettingError(f"{s.key} must be one of: {', '.join(v for v, _ in s.pairs())}")
        return value
    if s.kind == "number":
        if not _is_number(value):
            raise SettingError(f"{s.key} must be a number")
        if isinstance(s.default, int):
            if value != int(value):
                raise SettingError(f"{s.key} must be a whole number")
            value = int(value)
        if (s.min is not None and value < s.min) or (s.max is not None and value > s.max):
            lo, hi = s.min, s.max
            raise SettingError(f"{s.key} must be " + (f"{lo} to {hi}" if None not in (lo, hi) else
                                                      f"at least {lo}" if lo is not None else f"at most {hi}"))
        return value
    if not _is_line(value, MAX_TEXT, empty=True):
        raise SettingError(f"{s.key} must be one line of at most {MAX_TEXT} characters")
    from .secrets import scrub
    if scrub(value) != value:
        raise SettingError(f"{s.key} looks like a key or another secret: settings are not a place for those")
    return value


def problem(s: Any) -> str | None:
    """Why a declared setting is not usable, or None."""
    if not isinstance(s, Setting):
        return "not a plugin_api.Setting"
    if not isinstance(s.key, str) or not KEY_RE.fullmatch(s.key):
        return f"invalid key {s.key!r} (lowercase letters, digits, '_', at most 40 characters)"
    if not _is_line(s.label, 80):
        return f"{s.key}: the label must be one line of 1-80 characters"
    if not _is_line(s.help, 400, empty=True):
        return f"{s.key}: the help must be one line of at most 400 characters"
    if s.kind not in KINDS:
        return f"{s.key}: kind must be one of {', '.join(KINDS)}"
    if s.kind == "choice":
        if not isinstance(s.choices, (list, tuple)) or not 1 <= len(s.choices) <= MAX_CHOICES:
            return f"{s.key}: 1 to {MAX_CHOICES} choices"
        for c in s.choices:
            pair = (c, c) if isinstance(c, str) else c
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(_is_line(x, 80) for x in pair):
                return f"{s.key}: each choice is a string or a (value, label) pair of short strings"
        if len({v for v, _ in s.pairs()}) != len(s.choices):
            return f"{s.key}: a choice is there twice"
    for b in (s.min, s.max):
        if b is not None and (s.kind != "number" or not _is_number(b)):
            return f"{s.key}: min and max are numbers, for kind number only"
    try:
        check(s, s.default)
    except SettingError as exc:
        return f"the default does not fit: {exc}"
    return None


def validated(obj: Any) -> tuple[list[Setting], str | None]:
    """(the plugin's settings, None), or ([], the reason the plugin is refused)."""
    try:
        got = obj.settings()
    except Exception as exc:  # noqa: BLE001 — a broken plugin never breaks the core
        return [], f"settings() failed: {type(exc).__name__}: {exc}"
    if not isinstance(got, (list, tuple)):
        return [], "settings() must return a list of plugin_api.Setting"
    if len(got) > MAX_SETTINGS:
        return [], f"settings(): at most {MAX_SETTINGS} settings"
    seen: set[str] = set()
    for s in got:
        why = problem(s)
        if why is None and s.key in seen:
            why = f"key {s.key} is there twice"
        if why:
            return [], f"settings(): {why}"
        seen.add(s.key)
    return list(got), None


# ---------------------------------------------------------------- the file

def path(create: bool = False):
    """Reading never creates mll's home."""
    from pathlib import Path

    from .paths import mll_home
    if create:
        return mll_home() / FILE
    return Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser() / FILE


def _load() -> tuple[dict, str | None]:
    """({plugin: {key: value}}, None); a missing file is empty; ({}, why) when it cannot be used."""
    p = path()
    try:
        if p.is_symlink():
            return {}, "it is a symbolic link"
        if not p.exists():
            return {}, None
        if not p.is_file():
            return {}, "it is not a file"
        with open(p, "rb") as fh:
            raw = fh.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return {}, f"it is larger than {MAX_BYTES // 1024} KiB"
        doc = json.loads(raw.decode("utf-8"))
    except OSError as exc:
        return {}, exc.strerror or "it cannot be read"
    except (ValueError, RecursionError):
        return {}, "it is not readable JSON"
    rows = doc.get("plugins") if isinstance(doc, dict) else None
    if not isinstance(rows, dict) or doc.get("version") != VERSION or not all(isinstance(v, dict) for v in rows.values()):
        return {}, "it does not have the expected layout"
    return rows, None


def _write(rows: dict) -> None:
    p = path(create=True)
    text = json.dumps({"version": VERSION, "plugins": rows}, indent=2, sort_keys=True) + "\n"
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise SettingError(f"the settings file would be larger than {MAX_BYTES // 1024} KiB")
    tmp = p.with_name(f".{FILE}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _locked():
    """One writer at a time, in this process and among others (two open GUIs)."""
    import fcntl
    with _LOCK:
        lock = path(create=True).with_name(f".{FILE}.lock")
        fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)


# ---------------------------------------------------------------- values

def _value(s: Setting, row: Any) -> tuple[Any, bool]:
    """(the value in effect, whether the user chose it); a kept value that no longer fits reads as the default."""
    if isinstance(row, dict) and s.key in row:
        with contextlib.suppress(SettingError):
            return check(s, row[s.key]), True
    return s.default, False


def values(name: str) -> dict:
    """{key: value} of a loaded plugin's settings; {} for one that is not loaded (or not accepted yet: discovery is never
    started from here). Trouble with the file reads as the defaults."""
    from . import plugins
    decl = plugins.settings_of(name)
    if not decl:
        return {}
    row = _load()[0].get(name)
    return {s.key: _value(s, row)[0] for s in decl}


def document() -> dict:
    """Every loaded plugin with settings, for a page: {"plugins": [{name, label, version, settings: [...]}], "problem"}.
    `problem` = None, or {path, reason} when the file cannot be used: the values shown are then the defaults and nothing
    can be saved until the file is repaired or removed."""
    from . import plugins
    rows, why = _load()
    out = []
    for p in plugins.active():
        decl = plugins.settings_of(p.name)
        if not decl:
            continue
        items = []
        for s in decl:
            v, chosen = _value(s, rows.get(p.name))
            items.append({"key": s.key, "label": s.label, "kind": s.kind, "help": s.help, "default": s.default, "value": v,
                          "changed": chosen, "choices": [{"value": a, "label": b} for a, b in s.pairs()] if s.kind == "choice" else [],
                          "min": s.min, "max": s.max, "whole": s.kind == "number" and isinstance(s.default, int)})
        out.append({"name": p.name, "label": plugins.plugin_label(p.name), "version": str(getattr(p, "version", "")), "settings": items})
    return {"plugins": out, "problem": {"path": str(path()), "reason": why} if why else None}


def _declared(name: Any, key: Any) -> Setting:
    from . import plugins
    s = next((s for s in (plugins.settings_of(name) if isinstance(name, str) else []) if s.key == key), None)
    if s is None:
        raise SettingError("no loaded plugin has this setting")
    return s


def _change(name: str, key: str, value: Any, reset: bool) -> Any:
    s = _declared(name, key)
    v = s.default if reset else check(s, value)
    with _locked():
        rows, why = _load()
        if why:
            raise SettingError(f"nothing was saved: {path()} cannot be used ({why}); repair or remove it")
        row = dict(rows.get(name) or {})
        row.pop(key, None)
        if v != s.default:
            row[key] = v
        rows = {k: r for k, r in rows.items() if k != name}
        if row:
            rows[name] = row
        _write(rows)
    return v


def set_value(name: str, key: str, value: Any) -> Any:
    return _change(name, key, value, False)


def reset(name: str, key: str) -> Any:
    return _change(name, key, None, True)
