# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.19.0 (contract v0.44.0): the Prompt sets view's server side.

Reads go through `mll prompts list --json` / `mll prompts show NAME --json` (captures, outside the run slot); a prompt
that `scrub` (with the key in use) would change is never sent back to the page. Writes go only through the CLI in the run
slot: Save checks the posted set against the core's limits (mirrored here; the CLI checks again), writes it as JSON (a
YAML subset) to a 0600 file in the runner's private docdir and runs `mll prompts import NAME FILE [--replace]`; the file
is deleted when the job ends. A replacing save and Remove need the set's name typed again. Validation errors come back
per field (`path`, `problem`), from these checks or from the CLI's `Error: <path>: <problem>` lines; never a value."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading

from modellens.plugin_api import scrub

from . import docfile, introspect
from .flows import Refusal
from .jobs import Busy, clean_text

# the core's limits (modellens/prompt_sets.py, contract v0.44.0)
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
HEX_ONLY = re.compile(r"^[0-9a-f]{4,12}$")
ID_RE = re.compile(r"^[a-z0-9_-]{1,40}$")
MAX_PROBES = 32
MAX_PROMPT = 4000
MAX_TOKENS = (1, 1024)
DEFAULT_MAX_TOKENS = 256
MAX_NOTE = 200
MAX_SET_BYTES = 32768
ERROR_LINE = re.compile(r"^Error: ([A-Za-z0-9_.\[\]-]{1,80}): (.{1,300})$")
NEEDS_CORE = "prompt sets need modellens 0.44.0 (`mll prompts`)"
PROBE_KEYS = {"id", "prompt", "max_tokens", "note"}
DOC_KEYS = {"version", "description", "probes"}


def name_problem(name) -> str | None:
    if not isinstance(name, str) or not NAME_RE.match(name):
        return "a set name is 1-40 of a-z, 0-9, _ and -, starting with a letter or digit"
    if HEX_ONLY.match(name):
        return "a set name of 4-12 hex characters only would read as a model ID"
    return None


def canonical(doc: dict) -> dict:
    """The set as the core stores it: {"version": 1, "description": …, "probes": [{id, prompt, max_tokens, note}]}."""
    return {"version": 1, "description": doc.get("description"),
            "probes": [{"id": p["id"], "prompt": p["prompt"], "max_tokens": p["max_tokens"], "note": p.get("note")}
                       for p in doc["probes"]]}


def canonical_bytes(doc: dict) -> int:
    return len(json.dumps(canonical(doc), ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _text(v, path: str, problems: list, *, cap: int, required: bool = False):
    """A note/description/prompt: None (or "" when optional) = absent; never echoes the value."""
    if v is None or (v == "" and not required):
        if required:
            problems.append({"path": path, "problem": "empty"})
        return None
    if not isinstance(v, str):
        problems.append({"path": path, "problem": "must be text"})
        return None
    try:
        v.encode("utf-8")
    except UnicodeEncodeError:
        problems.append({"path": path, "problem": "not valid UTF-8 text (a lone surrogate)"})
        return None
    if "\x00" in v:
        problems.append({"path": path, "problem": "holds a NUL character"})
        return None
    if required and not v.strip():
        problems.append({"path": path, "problem": "empty"})
        return None
    if len(v) > cap:
        problems.append({"path": path, "problem": f"longer than {cap} characters"})
        return None
    return v


def check_doc(doc, keys) -> tuple[dict | None, list]:
    """(the cleaned set, per-field problems). Mirrors the contract's limits; a prompt `scrub` would change is refused."""
    problems: list = []
    if not isinstance(doc, dict):
        return None, [{"path": "doc", "problem": "must be an object"}]
    for k in sorted(str(x) for x in doc if x not in DOC_KEYS):
        problems.append({"path": k[:40], "problem": "unknown field"})
    if doc.get("version", 1) != 1 or isinstance(doc.get("version", 1), bool):
        problems.append({"path": "version", "problem": "must be 1"})
    desc = _text(doc.get("description"), "description", problems, cap=MAX_NOTE)
    probes = doc.get("probes")
    if not isinstance(probes, list) or not probes:
        problems.append({"path": "probes", "problem": "at least one probe"})
        return None, problems
    if len(probes) > MAX_PROBES:
        problems.append({"path": "probes", "problem": f"more than {MAX_PROBES} probes"})
        return None, problems
    out, seen = [], set()
    for i, p in enumerate(probes):
        at = f"probes[{i}]"
        if not isinstance(p, dict):
            problems.append({"path": at, "problem": "must be an object"})
            continue
        for k in sorted(str(x) for x in p if x not in PROBE_KEYS):
            problems.append({"path": f"{at}.{k[:40]}", "problem": "unknown field"})
        pid = p.get("id")
        if not isinstance(pid, str) or not ID_RE.match(pid):
            problems.append({"path": f"{at}.id", "problem": "1-40 of a-z, 0-9, _ and -"})
        elif pid in seen:
            problems.append({"path": f"{at}.id", "problem": "used twice in this set"})
        else:
            seen.add(pid)
        prompt = _text(p.get("prompt"), f"{at}.prompt", problems, cap=MAX_PROMPT, required=True)
        if prompt is not None and scrub(prompt, list(keys)) != prompt:
            problems.append({"path": f"{at}.prompt", "problem": "looks like a secret (a key shape); not saved"})
        mt = p.get("max_tokens")
        if mt is None or mt == "":
            mt = DEFAULT_MAX_TOKENS
        elif isinstance(mt, str) and re.fullmatch(r"[0-9]{1,5}", mt.strip()):
            mt = int(mt.strip())
        if not isinstance(mt, int) or isinstance(mt, bool) or not MAX_TOKENS[0] <= mt <= MAX_TOKENS[1]:
            problems.append({"path": f"{at}.max_tokens", "problem": f"a whole number {MAX_TOKENS[0]}-{MAX_TOKENS[1]}"})
        note = _text(p.get("note"), f"{at}.note", problems, cap=MAX_NOTE)
        out.append({"id": pid, "prompt": prompt, "max_tokens": mt, "note": note})
    if problems:
        return None, problems
    return {"description": desc, "probes": out}, []


def field_errors(lines) -> list:
    """The CLI's `Error: <path>: <problem>` lines (already scrubbed and escaped by the job), as per-field problems."""
    out = []
    for ln in lines:
        if ln.get("s") != "err":
            continue
        m = ERROR_LINE.match(str(ln.get("t", "")).strip())
        if m:
            out.append({"path": m[1], "problem": m[2]})
    return out


class PromptFlows:
    def __init__(self, runner, tree: list):
        self.runner, self.tree = runner, tree
        self.files: set[str] = set()
        self._lock = threading.Lock()

    # ---- shared
    def _need(self, *sub: str) -> None:
        if introspect.find(self.tree, ["prompts", *sub]) is None:
            raise Refusal(503, NEEDS_CORE)

    def _keys(self) -> list:
        return self.runner.keys

    def _clean(self, v, cap: int = 400):
        if not isinstance(v, str):
            return None
        return clean_text(v, self._keys())[:cap]

    def _read(self, args: list, what: str):
        """The command's JSON document, parsed raw (a prompt `scrub` would change must be seen to be withheld); every
        string the page gets passes `_clean` or the prompt rule in `show`."""
        cap = self.runner.capture(args)
        try:
            doc = json.loads(cap.out) if cap.code == 0 else None
        except ValueError:
            doc = None
        if not isinstance(doc, dict):
            why = "timed out" if cap.code is None else f"exit {cap.code}"
            raise Refusal(404 if cap.code == 1 else 422, f"{what} could not be read ({why})",
                          stderr=clean_text(cap.err, self._keys()))
        return doc

    # ---- reads (captures)
    def list(self) -> dict:
        self._need("list")
        doc = self._read(["prompts", "list", "--json"], "the prompt sets")
        rows = []
        for r in doc.get("prompt_sets") or []:
            if not isinstance(r, dict) or name_problem(r.get("name")):
                continue
            rows.append({"name": r["name"], "sha256": self._clean(r.get("sha256"), 64),
                         "probes": r.get("probes") if isinstance(r.get("probes"), int) else None,
                         "description": self._clean(r.get("description"), MAX_NOTE),
                         "bytes": r.get("bytes") if isinstance(r.get("bytes"), int) else None})
        warns = [self._clean(w) for w in doc.get("warnings") or [] if isinstance(w, str)]
        return {"prompt_sets": rows, "warnings": warns, "max_set_bytes": MAX_SET_BYTES}

    def show(self, name) -> dict:
        self._need("show")
        why = name_problem(name)
        if why:
            raise Refusal(400, f"name: {why}")
        doc = self._read(["prompts", "show", "--json", "--", name], f"prompt set {name}")
        keys = self._keys()
        probes, masked = [], 0
        for p in doc.get("probes") or []:
            if not isinstance(p, dict):
                continue
            prompt = p.get("prompt") if isinstance(p.get("prompt"), str) else ""
            hidden = scrub(prompt, keys) != prompt
            masked += hidden
            probes.append({"id": self._clean(p.get("id"), 40), "prompt": None if hidden else prompt, "masked": hidden,
                           "max_tokens": p.get("max_tokens") if isinstance(p.get("max_tokens"), int) else None,
                           "note": self._clean(p.get("note"), MAX_NOTE)})
        return {"name": name, "sha256": self._clean(doc.get("sha256"), 64),
                "description": self._clean(doc.get("description"), MAX_NOTE),
                "bytes": doc.get("bytes") if isinstance(doc.get("bytes"), int) else None, "probes": probes,
                "masked": masked, "max_set_bytes": MAX_SET_BYTES}

    # ---- writes (the run slot)
    @staticmethod
    def _typed(body: dict, name: str, what: str) -> None:
        typed = body.get("typed")
        if not isinstance(typed, str) or typed.strip() != name:
            raise Refusal(400, f"{what}: type the set's name ({name}) to confirm")

    def _write(self, data: bytes) -> str:
        path = os.path.join(self.runner.docdir(), f"prompts-{secrets.token_hex(16)}.json")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with self._lock:
            self.files.add(path)
        try:
            try:
                view = memoryview(data)
                while view:
                    n = os.write(fd, view)
                    if n <= 0:
                        raise OSError("the set file could not be written (no progress)")
                    view = view[n:]
                os.fsync(fd)
            finally:
                os.close(fd)
        except BaseException:
            self._remove(path)
            raise
        return path

    def _remove(self, path: str) -> None:
        docfile.remove(path)
        with self._lock:
            self.files.discard(path)

    def save(self, body: dict) -> dict:
        extra = sorted(str(k)[:40] for k in body if k not in ("name", "doc", "replace", "typed"))
        if extra:
            raise Refusal(400, f"unexpected field(s): {', '.join(extra)}")
        self._need("import")
        name = body.get("name")
        why = name_problem(name)
        if why:
            raise Refusal(400, f"name: {why}", fields=[{"path": "name", "problem": why}])
        replace = body.get("replace", False)
        if not isinstance(replace, bool):
            raise Refusal(400, "replace: expected true or false")
        if replace:
            self._typed(body, name, "replacing a set")
        doc, problems = check_doc(body.get("doc"), self._keys())
        if problems:
            raise Refusal(400, f"the set has {len(problems)} problem(s); nothing was saved", fields=problems)
        data = json.dumps(canonical(doc), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_SET_BYTES:
            raise Refusal(413, f"the set is {len(data)} bytes; at most {MAX_SET_BYTES} (32 KiB)",
                          fields=[{"path": "probes", "problem": f"the set is larger than {MAX_SET_BYTES} bytes"}])
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        path = self._write(data)

        def done(job):
            self._remove(path)
            with job.cond:
                lines = list(job.lines)
            errs = field_errors(lines)
            if errs:
                job.extra["fields"] = errs
        args = ["prompts", "import", *(["--replace"] if replace else []), "--", name, path]
        try:
            job = self.runner.start(args, ["prompts", "import"], "run", before_done=done)
        except Busy as exc:
            self._remove(path)
            raise Refusal(409, str(exc)) from None
        except BaseException:
            self._remove(path)
            raise
        return {"job": job.id, "cmdline": job.cmdline, "bytes": len(data)}

    def remove(self, body: dict) -> dict:
        extra = sorted(str(k)[:40] for k in body if k not in ("name", "typed"))
        if extra:
            raise Refusal(400, f"unexpected field(s): {', '.join(extra)}")
        self._need("remove")
        name = body.get("name")
        why = name_problem(name)
        if why:
            raise Refusal(400, f"name: {why}")
        self._typed(body, name, "removing a set")
        try:
            job = self.runner.start(["prompts", "remove", "--yes", "--", name], ["prompts", "remove"], "run")
        except Busy as exc:
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}

    def close(self) -> None:
        with self._lock:
            left = list(self.files)
        for p in left:
            self._remove(p)
