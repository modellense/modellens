# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.36.0 (plan; backlog 215): New analysis → Import scan, the GUI's
`mll import aimap`, as removal does it: dry run → one-time token → confirm.

- Dry run (`POST /api/import/dry-run {paths}`): 1-8 paths, each through `paths.check` (absolute, not a symlink itself, a
  regular readable file of at most 64 MiB, outside mll's home by file identity) and never the same file twice. A refusal
  names the field and a fixed reason (`paths[N]: a symbolic link`), never the path or what it resolves to. Runs
  `import aimap --dry-run --json -- FILES` in the run slot (busy → 409); when it ends, a token bound to the paths, each
  file's (st_dev, st_ino, st_size, st_mtime_ns) taken before the run and again after it, and the reported `sha256`.
- Confirm (`POST /api/import/confirm {token}`): the token only (unknown, used or expired → 403); every path re-checked
  (another file, size or mtime, or now a symlink → 409 "The files changed since the dry run. …", the token dropped,
  nothing run); then `import aimap --json --expect-sha256=<sha256> -- FILES`, whose exit 2 (the core's own re-check on
  the bytes it parsed) shows the same sentence."""
from __future__ import annotations

import os
import re
import stat

from modellens.plugin_api import mll_home

from . import introspect, paths
from .flows import Refusal, Tokens
from .jobs import Busy, clean_text

MAX_FILES = 8
FILE_MAX = paths.FILE_MAX                    # 64 MiB, the core's own per-file limit
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CHANGED = "The files changed since the dry run. Run the dry run again."
TOKEN_REFUSED = "token unknown, used or expired: run the dry run again"
NEEDS_CORE = "Import scan needs modellens 0.56.0 (`mll import aimap --expect-sha256`)"
PATH = ["import", "aimap"]
PROFILES_SHOWN = 1000
# paths.check's messages (after "<name>: ") → the fixed reason the page gets; anything else is "refused"
REASONS = (("a path is needed", "a path is needed"), ("NUL", "NUL, CR and LF are not allowed"),
           ("must be an absolute path", "not absolute"), ("does not exist", "does not exist"),
           ("is a symlink", "a symbolic link"), ("is a folder", "not a regular file"),
           ("is not a regular file", "not a regular file"), ("is not readable", "not readable"),
           ("is inside mll's home", "inside mll's home"), ("larger than", "larger than 64 MiB"))


def reason_of(message: str, name: str) -> str:
    rest = str(message)[len(name) + 2:] if str(message).startswith(name + ": ") else ""
    for start, reason in REASONS:
        if rest.startswith(start):
            return reason
    return "refused"


def identity(real: str) -> tuple | None:
    try:
        st = os.stat(real)
    except (OSError, ValueError):
        return None
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def unchanged(typed: str, real: str, ident: tuple) -> bool:
    """The typed path is still not a symlink, still resolves to `real`, and `real` is the same file, size and mtime."""
    try:
        if stat.S_ISLNK(os.lstat(typed).st_mode):
            return False
    except (OSError, ValueError):
        return False
    return os.path.realpath(typed) == real and identity(real) == ident


class ImportFlows:
    def __init__(self, runner, tree: list, home=mll_home):
        self.runner, self.tree, self.home = runner, tree, home
        self.tokens = Tokens()

    @staticmethod
    def _only(body: dict, allowed: set) -> None:
        extra = sorted(str(k)[:40] for k in body if k not in allowed)
        if extra:
            raise Refusal(400, f"unexpected field(s): {', '.join(extra)}")

    def _need(self) -> None:
        cmd = introspect.find(self.tree, PATH)
        if cmd is None or not any("--expect-sha256" in p.get("opts", []) for p in cmd.get("params", [])):
            raise Refusal(503, NEEDS_CORE)

    def _check(self, values) -> list[tuple[str, str]]:
        """[(typed path, realpath)]; every refusal is `paths[N]: <fixed reason>`."""
        if not isinstance(values, list) or not values:
            raise Refusal(400, f"paths: 1-{MAX_FILES} absolute file paths")
        if len(values) > MAX_FILES:
            raise Refusal(400, f"paths: at most {MAX_FILES} files")
        home = str(self.home())
        out, seen = [], {}
        for i, v in enumerate(values):
            name = f"paths[{i}]"
            if not isinstance(v, str) or not v.strip():
                raise Refusal(400, f"{name}: a path is needed")
            try:
                real = paths.check(v, max_bytes=FILE_MAX, name=name, outside=home)
            except paths.PathRefused as exc:
                raise Refusal(400, f"{name}: {reason_of(str(exc), name)}") from None
            ident = paths.identity(real)
            if ident is None:
                raise Refusal(400, f"{name}: does not exist")
            if ident in seen:
                raise Refusal(400, f"{name}: the same file as paths[{seen[ident]}]")
            seen[ident] = i
            out.append((os.path.expanduser(v), real))
        return out

    def _summary(self, doc: dict) -> dict:
        keys = self.runner.keys

        def txt(v, cap=300):
            return clean_text(v, keys)[:cap] if isinstance(v, str) else None

        def num(v):
            return v if isinstance(v, int) and not isinstance(v, bool) and v >= 0 else 0
        counts = doc.get("counts") if isinstance(doc.get("counts"), dict) else {}
        skipped = doc.get("skipped") if isinstance(doc.get("skipped"), dict) else {}
        files = [{"name": txt(f.get("name"), 200), "records": num(f.get("records")),
                  "llm_records": num(f.get("llm_records"))}
                 for f in (doc.get("files") or []) if isinstance(f, dict)][:MAX_FILES]
        rows = [r for r in (doc.get("profiles") or []) if isinstance(r, dict)]
        profiles = [{"status": txt(r.get("status"), 20), "id": txt(r.get("id"), 12), "location": txt(r.get("location")),
                     "model": txt(r.get("model"))} for r in rows[:PROFILES_SHOWN]]
        return {"dry_run": doc.get("dry_run") is True,         # browser check: the page captions dry run vs import
                "counts": {k: num(counts.get(k)) for k in ("new", "updated", "unchanged")},
                "skipped": {txt(str(k), 120): num(v) for k, v in list(skipped.items())[:50]},
                "records": num(doc.get("records")), "files": files, "profiles": profiles, "profiles_total": len(rows)}

    def dry_run(self, body: dict) -> dict:
        self._only(body, {"paths"})
        self._need()
        checked = self._check(body.get("paths"))
        before = [identity(real) for _, real in checked]
        if any(i is None for i in before):
            raise Refusal(400, "paths: a file could not be read")
        reals = [real for _, real in checked]

        def done(job):
            doc = job.result
            if job.returncode != 0 or not isinstance(doc, dict):
                job.extra["error"] = job.failure(job.end_text("the dry run") + "; no token")
                return
            if doc.get("dry_run") is not True or not HEX64.match(str(doc.get("sha256") or "")):
                job.extra["error"] = "the dry run's document has no files digest; no token"
                return
            job.extra["summary"] = self._summary(doc)
            if any(not unchanged(t, r, i) for (t, r), i in zip(checked, before)):
                job.extra["error"] = CHANGED
                return
            job.extra["token"] = self.tokens.issue({"kind": "import", "files": checked, "ident": before,
                                                    "sha256": doc["sha256"]})
        args = [*PATH, "--dry-run", "--json", "--", *reals]
        try:
            job = self.runner.start(args, PATH, "run", doc=True, before_done=done)
        except Busy as exc:
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline, "files": len(reals)}

    def confirm(self, body: dict) -> dict:
        self._only(body, {"token"})
        tok = body.get("token")
        entry = self.tokens.peek(tok)
        if entry is None or entry.get("kind") != "import":
            raise Refusal(403, TOKEN_REFUSED)
        if any(not unchanged(t, r, i) for (t, r), i in zip(entry["files"], entry["ident"])):
            self.tokens.take(tok)
            raise Refusal(409, CHANGED)
        if self.runner.busy():
            raise Refusal(409, "a job is running (stop it or wait for it)")
        if self.tokens.take(tok) is None:
            raise Refusal(403, TOKEN_REFUSED)

        def done(job):
            if job.returncode == 2:
                job.extra["error"] = CHANGED
                return
            doc = job.result
            if job.returncode != 0 or not isinstance(doc, dict):
                job.extra["error"] = job.failure(job.end_text("the import"))
                return
            job.extra["summary"] = self._summary(doc)
        args = [*PATH, "--json", f"--expect-sha256={entry['sha256']}", "--", *[r for _, r in entry["files"]]]
        try:
            job = self.runner.start(args, PATH, "run", doc=True, before_done=done)
        except Busy as exc:                     # as removal: a busy slot keeps the token
            self.tokens.restore(tok, entry)
            raise Refusal(409, str(exc)) from None
        return {"job": job.id, "cmdline": job.cmdline}
