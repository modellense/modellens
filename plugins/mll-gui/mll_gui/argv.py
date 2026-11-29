# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Form values → argv (plan §4.4 "option injection", revision M3, n6). Built only from the known params of the
command; options as one item (`--opt=value`, or `-oVALUE` for a short-only option) so a value can never be read as an
option; positionals last, after `--`; NUL/CR/LF, over-long values and too many values refused; choices and numbers
checked here, everything else left to the CLI."""
from __future__ import annotations

import json
import math
import re
import shlex
import sys
from dataclasses import dataclass, field

from . import introspect

MAX_VALUE = 4096
MAX_VALUES = 64
PREFIX = [sys.executable, "-c", "from modellens.cli import main; main(prog_name='mll')"]   # n6, F6: `Usage: mll …`
# F3: a parameter value naming a secret (`key=value` or a JSON object's key) never goes on a command line
SECRET_KEY = re.compile(r"(?i)(?:^|[._-])(?:api[_-]?key|token|secret|password|passwd|passphrase)$|_key$")
KEY_VALUE = re.compile(r"\s*([A-Za-z0-9_.-]+)\s*=")


class ArgvError(ValueError):
    status = 400


@dataclass
class Built:
    path: list
    opts: list = field(default_factory=list)
    positionals: list = field(default_factory=list)
    model_ids: list = field(default_factory=list)      # the MODEL_ID values, after prefix resolution

    def args(self, extra=()) -> list[str]:
        """The arguments after `mll`: path, options, the flow's flags, then `--` and the positionals."""
        out = [*self.path, *self.opts, *extra]
        if self.positionals:
            out += ["--", *self.positionals]
        return out


def full(args: list[str]) -> list[str]:
    return [*PREFIX, *args]


def cmdline(args: list[str]) -> str:
    """The exact command line, for copying (URL user info masked: it is a credential)."""
    from .jobs import mask_userinfo
    return mask_userinfo("mll " + shlex.join(args))


def _text(name: str, v) -> str:
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        raise ArgvError(f"{name}: expected text")
    s = str(v)
    if any(ch in s for ch in "\x00\r\n"):
        raise ArgvError(f"{name}: NUL, CR and LF are not allowed")
    if len(s) > MAX_VALUE:
        raise ArgvError(f"{name}: longer than {MAX_VALUE} characters")
    return s


def _number(p: dict, v) -> str:
    name = p["name"]
    if isinstance(v, bool):
        raise ArgvError(f"{name}: expected a number")
    s = _text(name, v).strip()
    try:
        if p["kind"] == "int":
            if isinstance(v, float) and not v.is_integer():
                raise ValueError
            n = int(s) if not isinstance(v, float) else int(v)
        else:
            n = float(s)
            if not math.isfinite(n):
                raise ValueError
    except ValueError:
        raise ArgvError(f"{name}: expected {'an integer' if p['kind'] == 'int' else 'a number'}") from None
    if p.get("min") is not None and n < p["min"] or p.get("max") is not None and n > p["max"]:
        raise ArgvError(f"{name}: out of range ({p.get('min')}..{p.get('max')})")
    return str(n) if p["kind"] == "int" else s          # a float as typed (checked above)


def secret_named(value: str) -> str | None:
    """The secret-looking key a parameter value names, or None: `api_key=…` or a JSON object with such a key."""
    m = KEY_VALUE.match(value)
    if m and SECRET_KEY.search(m[1]):
        return m[1]
    if value.lstrip().startswith("{"):
        try:
            doc = json.loads(value)
        except ValueError:
            return None
        stack = [doc]
        while stack:
            d = stack.pop()
            if isinstance(d, dict):
                for k, v in d.items():
                    if SECRET_KEY.search(str(k)):
                        return str(k)
                    stack.append(v)
            elif isinstance(d, list):
                stack.extend(d)
    return None


def _long(p: dict) -> str:
    """F10: the longest primary long opt (the on form; command_tree keeps the off form in secondary_opts)."""
    longs = [o for o in p["opts"] if o.startswith("--")]
    if longs:
        return max(longs, key=len)
    return next(o for o in p["opts"] if o.startswith("-"))


def _opt(p: dict, value: str) -> str:
    longs = [o for o in p["opts"] if o.startswith("--")]
    if longs:
        return f"{max(longs, key=len)}={value}"
    short = next(o for o in p["opts"] if o.startswith("-"))
    return f"{short}{value}"


def _blank(v) -> bool:
    return v is None or v == "" or v is False or v == []


def build(cmd: dict, values, *, resolve_id=None, owned_ok: bool = False) -> Built:
    """`values`: {param name: value}. Flags take booleans; repeatable params lists of text; numbers numbers or text.
    `resolve_id(value, metavar)` replaces a hand-typed ID prefix by the full ID (revision M4). `owned_ok`: the flows
    themselves may set the flow-owned flags."""
    if not isinstance(values, dict):
        raise ArgvError("values must be an object")
    params = {p["name"]: p for p in cmd["params"] if not p.get("hidden")}
    for name in values:
        if name not in params:
            raise ArgvError(f"unknown parameter for `{' '.join(cmd['path'])}`: {str(name)[:40]}")
        if not owned_ok and introspect.is_flow_owned(cmd, params[name]) and not _blank(values[name]):
            raise ArgvError(f"{name} is set by the GUI's flow, not by a form value")
        if params[name].get("secret"):
            raise ArgvError(f"{name} takes a secret: use the terminal")
    b = Built(path=list(cmd["path"]))
    count = 0
    for p in cmd["params"]:
        if p["name"] not in values:
            continue
        v = values[p["name"]]
        if _blank(v):
            continue
        if p["kind"] == "flag":
            if v is not True:
                raise ArgvError(f"{p['name']}: expected true or false")
            if p["param"] == "option":
                b.opts.append(_long(p))
            count += 1
            continue
        items = v if isinstance(v, list) else [v]
        if p["kind"] != "multiple" and isinstance(v, list):
            raise ArgvError(f"{p['name']}: expected one value")
        out = []
        for item in items:
            if _blank(item):
                continue
            count += 1
            if count > MAX_VALUES:
                raise ArgvError(f"more than {MAX_VALUES} values")
            if p["kind"] in ("int", "float"):
                s = _number(p, item)
            else:
                s = _text(p["name"], item)
                if p["param"] == "option" and secret_named(s):
                    raise ArgvError(f"{p['name']}: a value names a secret ({secret_named(s)[:40]}): use the terminal")
                if p.get("choices") is not None and s not in p["choices"]:
                    raise ArgvError(f"{p['name']}: not one of {', '.join(p['choices'])}")
                if introspect.is_model_id(p.get("metavar")):
                    if resolve_id is not None:
                        s = resolve_id(s, p.get("metavar"))
                    b.model_ids.append(s)
            out.append(s)
        if p["param"] == "argument":
            b.positionals += out
        else:
            b.opts += [_opt(p, s) for s in out]
    if count > MAX_VALUES:
        raise ArgvError(f"more than {MAX_VALUES} values")
    return b
