# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Documents from subprocesses (plan mll-gui 0.2.0, revision M1, m10). A command run for its JSON document writes stdout
to a private file (0600, O_EXCL, in a GUI-owned 0700 temp dir removed at exit), copied by a reader thread that counts
bytes: above DOC_MAX the copy stops, the process group is stopped and the document is refused (the file deleted).
Nothing is held in memory while the command runs. After exit the file is read once, scrubbed as a whole string with
the keys, parsed, and deleted."""
from __future__ import annotations

import atexit
import json
import os
import secrets
import shutil
import tempfile

from modellens.plugin_api import scrub

DOC_MAX = 64 * 1024 * 1024
CHUNK = 1 << 16


def private_dir() -> str:
    d = tempfile.mkdtemp(prefix="mll-gui-")          # mode 0700
    atexit.register(shutil.rmtree, d, True)
    return d


def open_private(directory: str) -> tuple[str, int]:
    path = os.path.join(directory, f"doc-{secrets.token_hex(8)}.json")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    return path, fd


def copy_capped(pipe, fd: int, cap: int, on_over) -> tuple[int, bool]:
    """Copy `pipe` to `fd` until EOF; above `cap` bytes stop writing, call `on_over()` once and drain the rest."""
    n, over = 0, False
    try:
        while True:
            chunk = pipe.read(CHUNK)
            if not chunk:
                break
            if over:
                continue
            if n + len(chunk) > cap:
                over = True
                on_over()
                continue
            os.write(fd, chunk)
            n += len(chunk)
    finally:
        os.close(fd)
    return n, over


def read_doc(path: str, keys) -> tuple[object | None, str | None, int]:
    """(parsed document, error, size). The file is deleted whatever happens."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError as exc:
        return None, f"the document could not be read ({exc.strerror})", 0
    finally:
        remove(path)
    text = scrub(raw.decode("utf-8", "replace"), list(keys))
    try:
        return json.loads(text), None, len(raw)
    except ValueError:
        return None, "the document could not be read (not JSON)", len(raw)


def remove(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass
