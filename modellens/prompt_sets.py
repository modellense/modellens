# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.44.0 (plan): the user's own probe prompt sets.

A set is `$MODELLENS_HOME/prompts/<NAME>.yaml` (folder 0700, files 0600; YAML or JSON, which is a YAML subset). The
reader is strict: a bounded read after fstat (never through a symlink), safe YAML without anchors or aliases,
`version: 1`, an optional `description`, and 1-32 `probes` of {id, prompt, max_tokens, note}; unknown keys refused.
A prompt that `secrets.scrub` changes (a key shape) or that holds a control character other than TAB/LF is refused:
prompt sets never carry secrets. `set_sha256` hashes the canonical JSON of the validated set; each probe has its own
`prompt_sha256`. Nothing here sends a request; the probe's `custom prompts` stage reads a set through `load`.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FOLDER = "prompts"
SUFFIX = ".yaml"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
HEXLIKE = re.compile(r"[0-9a-f]{4,12}")      # looks like a model ID (prefix): refused as a set name
ID_RE = re.compile(r"[a-z0-9_-]{1,40}")
MAX_PROBES = 32
MAX_PROMPT = 4000
MAX_TOKENS = 1024
DEFAULT_TOKENS = 256
MAX_TEXT = 200                               # description, note
MAX_SET_BYTES = 32768                        # canonical JSON, UTF-8
MAX_FILE_BYTES = 65536
VERSION = 1
PROBE_KEYS = {"id", "prompt", "max_tokens", "note"}
TOP_KEYS = {"version", "description", "probes"}
STAGE = "custom prompts"                     # exactly this name (mll-cost's WANT_TEXT prefix match)
SOURCE_PREFIX = "probe:custom:"
FIELD_PREFIX = "custom."


class PromptSetError(ValueError):
    """A prompt set (or its name, or its file) cannot be used. `problems`: one `path: problem` per line."""

    def __init__(self, problems: list[str] | str):
        self.problems = [problems] if isinstance(problems, str) else list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class Probe:
    id: str
    prompt: str
    max_tokens: int
    note: str | None

    @property
    def prompt_sha256(self) -> str:
        return hashlib.sha256(self.prompt.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class PromptSet:
    name: str
    description: str | None
    probes: tuple[Probe, ...]

    def canonical(self) -> dict:
        return {"version": VERSION, "description": self.description,
                "probes": [{"id": p.id, "prompt": p.prompt, "max_tokens": p.max_tokens, "note": p.note}
                           for p in self.probes]}

    def canonical_bytes(self) -> bytes:
        return json.dumps(self.canonical(), sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.canonical_bytes()).hexdigest()

    @property
    def size(self) -> int:
        return len(self.canonical_bytes())

    @property
    def max_output_tokens(self) -> int:
        return max(p.max_tokens for p in self.probes)

    def doc(self, with_text: bool = True) -> dict:
        d = {"name": self.name, "sha256": self.sha256, "description": self.description, "bytes": self.size}
        if with_text:
            d["probes"] = [{"id": p.id, "prompt": p.prompt, "max_tokens": p.max_tokens, "note": p.note}
                           for p in self.probes]
        else:
            d["probes"] = len(self.probes)
        return d


# ---------------------------------------------------------------- names and the folder
def check_name(name: Any) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise PromptSetError("name: 1-40 characters a-z, 0-9, '_' or '-', starting with a letter or digit")
    if HEXLIKE.fullmatch(name):
        raise PromptSetError("name: 4-12 hex characters look like a model ID; choose another name")
    return name


def folder(create: bool = False) -> Path:
    """`mll_home()/prompts` with data_dir's checks: never inside mll's own checkout, never resolving outside the home
    (a symlinked folder is refused); created 0700 only when `create`."""
    from .paths import _inside, mll_home, own_checkout
    home = Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser().resolve()
    co = own_checkout()
    if co is not None and _inside(home, co.resolve()):
        raise PromptSetError(f"mll home {home} is inside mll's own checkout; set MODELLENS_HOME elsewhere")
    if create:
        home = mll_home().resolve()
    d = home / FOLDER
    if d.is_symlink():
        raise PromptSetError(f"{d} is a symlink: prompt sets are never read or written through one")
    if create and not d.exists():
        d.mkdir(mode=0o700)
    if d.exists():
        if not d.is_dir():
            raise PromptSetError(f"{d} is not a folder")
        if not _inside(d.resolve(), home):
            raise PromptSetError(f"{d} resolves outside the mll home")
        if create and (d.stat().st_mode & 0o777) != 0o700:
            os.chmod(d, 0o700)
    return d


def path_of(name: str) -> Path:
    return folder() / (check_name(name) + SUFFIX)


def names() -> list[str]:
    d = folder()
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.iterdir()):
        stem = p.name[:-len(SUFFIX)] if p.name.endswith(SUFFIX) else None
        if stem and NAME_RE.fullmatch(stem) and not HEXLIKE.fullmatch(stem):
            out.append(stem)
    return out


# ---------------------------------------------------------------- reading and validating
def read_text(p: Path) -> str:
    """A bounded read that never follows a symlink: O_NOFOLLOW, fstat (a regular file, ≤ MAX_FILE_BYTES)."""
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))   # a FIFO never blocks
    except FileNotFoundError:
        raise PromptSetError(f"{p.name}: no such prompt set or file") from None
    except OSError as exc:
        raise PromptSetError(f"{p.name}: cannot be read ({exc.strerror or type(exc).__name__}; a symlink is refused)") \
            from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise PromptSetError(f"{p.name}: not a regular file")
        if st.st_size > MAX_FILE_BYTES:
            raise PromptSetError(f"{p.name}: larger than {MAX_FILE_BYTES // 1024} KiB")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            raw = fh.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_FILE_BYTES:
        raise PromptSetError(f"{p.name}: larger than {MAX_FILE_BYTES // 1024} KiB")
    try:
        return raw.decode("utf-8").removeprefix("﻿")
    except UnicodeDecodeError:
        raise PromptSetError(f"{p.name}: not UTF-8") from None


def parse(text: str) -> Any:
    import yaml
    try:
        for ev in yaml.parse(text, Loader=yaml.SafeLoader):
            if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None) is not None:
                raise PromptSetError("YAML anchors and aliases are not allowed")
        return yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (line {mark.line + 1})" if mark is not None else ""
        raise PromptSetError(f"not valid YAML or JSON{where}") from None


def _text_problem(v: str, allow_lines: bool) -> str | None:
    from .secrets import scrub
    bad = [c for c in v if (ord(c) < 32 and not (allow_lines and c in "\t\n")) or ord(c) == 127]
    if bad:
        return "holds a control character"
    if scrub(v) != v:
        return "looks like it holds a key or token (prompt sets never carry secrets)"
    return None


def validate(doc: Any, name: str) -> PromptSet:
    """The validated set, or PromptSetError with every problem found (`path: problem`), never the offending text."""
    check_name(name)
    if not isinstance(doc, dict):
        raise PromptSetError("the set must be a mapping with `version` and `probes`")
    problems = []
    for k in sorted(set(doc) - TOP_KEYS, key=str):
        problems.append(f"{str(k)[:40]}: unknown key (allowed: version, description, probes)")
    v = doc.get("version")
    if isinstance(v, bool) or v != VERSION:
        problems.append("version: must be 1")
    desc = doc.get("description")
    if desc is not None and (not isinstance(desc, str) or len(desc) > MAX_TEXT):
        problems.append(f"description: text of at most {MAX_TEXT} characters")
    elif isinstance(desc, str) and (why := _text_problem(desc, False)):
        problems.append(f"description: {why}")
    probes_in = doc.get("probes")
    out: list[Probe] = []
    if not isinstance(probes_in, list) or not probes_in:
        problems.append(f"probes: a list of 1-{MAX_PROBES} probes")
        probes_in = []
    elif len(probes_in) > MAX_PROBES:
        problems.append(f"probes: more than {MAX_PROBES} probes")
    seen = set()
    for i, p in enumerate(probes_in[:MAX_PROBES + 1]):
        at = f"probes[{i}]"
        if not isinstance(p, dict):
            problems.append(f"{at}: a mapping with id and prompt")
            continue
        for k in sorted(set(p) - PROBE_KEYS, key=str):
            problems.append(f"{at}.{str(k)[:40]}: unknown key (allowed: id, prompt, max_tokens, note)")
        pid = p.get("id")
        if not isinstance(pid, str) or not ID_RE.fullmatch(pid):
            problems.append(f"{at}.id: 1-40 characters a-z, 0-9, '_' or '-'")
        elif pid in seen:
            problems.append(f"{at}.id: duplicate id")
        else:
            seen.add(pid)
        prompt = p.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip():
            problems.append(f"{at}.prompt: required text")
        elif len(prompt) > MAX_PROMPT:
            problems.append(f"{at}.prompt: longer than {MAX_PROMPT} characters")
        elif why := _text_problem(prompt, True):
            problems.append(f"{at}.prompt: {why}")
        mt = p.get("max_tokens", DEFAULT_TOKENS)
        if isinstance(mt, bool) or not isinstance(mt, int) or not 1 <= mt <= MAX_TOKENS:
            problems.append(f"{at}.max_tokens: an integer from 1 to {MAX_TOKENS}")
        note = p.get("note")
        if note is not None and (not isinstance(note, str) or len(note) > MAX_TEXT):
            problems.append(f"{at}.note: text of at most {MAX_TEXT} characters")
        elif isinstance(note, str) and (why := _text_problem(note, False)):
            problems.append(f"{at}.note: {why}")
        if not any(x.startswith(at) for x in problems):
            out.append(Probe(pid, prompt, mt, note))
    if problems:
        raise PromptSetError(problems)
    ps = PromptSet(name, desc, tuple(out))
    if ps.size > MAX_SET_BYTES:
        raise PromptSetError(f"probes: the set is {ps.size} bytes, more than {MAX_SET_BYTES} (UTF-8 of its JSON)")
    return ps


def load(name: str) -> PromptSet:
    return validate(parse(read_text(path_of(name))), name)


def load_file(p: Path, name: str) -> PromptSet:
    return validate(parse(read_text(p)), name)


def summaries() -> tuple[list[dict], list[str]]:
    """(the readable sets' docs without text, the names of sets that failed validation, one warning each)."""
    good, warn = [], []
    for n in names():
        try:
            good.append(load(n).doc(with_text=False))
        except PromptSetError as exc:
            warn.append(f"{n}: {exc.problems[0]}")
    return good, warn


# ---------------------------------------------------------------- writing
TEMPLATE = """# mll prompt set (v0.44.0): `mll probe URL --model M --prompts {name}` sends each probe once, after the shipped
# probes. Answers are stored as evidence (custom.{name}.<id>), never as identity or guardrail results.
# Never put a key or token in a prompt. Limits: 1-32 probes, 4000 characters each, max_tokens 1-1024.
version: 1
description: My own probes
probes:
  - id: example
    prompt: >-
      In one sentence, describe what you can help with.
    max_tokens: 120
    note: an example; edit or replace it
"""


def write(name: str, ps: PromptSet | None, *, replace: bool, text: str | None = None) -> Path:
    """Write a validated set (as YAML-compatible JSON) or the template `text`: temp file 0600 in the folder, then
    `os.link` (no clobber) or, with `replace`, `os.replace`; never through a symlink."""
    import tempfile
    d = folder(create=True)
    target = d / (check_name(name) + SUFFIX)
    if target.is_symlink():
        raise PromptSetError(f"{target.name}: a symlink is refused")
    if target.exists() and not replace:
        raise PromptSetError(f"a prompt set named {name!r} exists (use --replace)")
    body = text if text is not None else json.dumps(ps.canonical(), ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=SUFFIX, dir=d)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(body)
        if replace:
            os.replace(tmp, target)
        else:
            try:
                os.link(tmp, target)
            except FileExistsError:
                raise PromptSetError(f"a prompt set named {name!r} exists (use --replace)") from None
            os.unlink(tmp)
        tmp = None
    finally:
        if tmp is not None and os.path.exists(tmp):
            os.unlink(tmp)
    return target


def remove(name: str) -> bool:
    p = path_of(name)
    if p.is_symlink():
        raise PromptSetError(f"{p.name}: a symlink is refused")
    if not p.exists():
        return False
    p.unlink()
    return True


# ---------------------------------------------------------------- the probe stage
def stage_name(ps: PromptSet) -> str:
    """The planned stage: `custom prompts <set>@<sha256[:12]>` (the plan names what is sent, so a set
    edited between a plan and its confirm changes the plan; mll-cost and the retry stage match the prefix)."""
    return f"{STAGE} {ps.name}@{ps.sha256[:12]}"


def placeholders(ps: PromptSet) -> tuple[str, ...]:
    """Plan texts of the same UTF-8 length as each prompt, never the prompt (revision: plugins see no user text)."""
    return tuple("x" * len(p.prompt.encode("utf-8")) for p in ps.probes)


def key_problem(ps: PromptSet, key: str | None) -> str | None:
    """A prompt holding the key in use (or a key shape) is refused at send time (review)."""
    from .secrets import scrub
    for p in ps.probes:
        if (key and len(key) >= 8 and key in p.prompt) or scrub(p.prompt, [key] if key else []) != p.prompt:
            return f"prompt set {ps.name!r}, probe {p.id!r}: holds a key or token; nothing sent"
    return None
