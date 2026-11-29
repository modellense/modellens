# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Local file arguments typed into the workbench (plan mll-gui 0.2.0 §3.6, revision M8). One check for every
`type: path` spec param and for edit-search/directions files: text without NUL/CR/LF; absolute after `expanduser`;
the given path itself is not a symlink (`lstat`; parent components may be links, e.g. macOS `/var` → `/private/var`);
its `realpath` exists and is a regular, readable file (a folder only where the spec says `folder`); at most
`max_bytes` when given (64 MiB for prompt and candidate files). The realpath is what is passed on, and what the page
shows when it refuses one.

0.7.0 (plan N1): `outside` refuses a realpath inside that folder (scan never reads mll's own home)."""
from __future__ import annotations

import os
import stat

FILE_MAX = 64 * 1024 * 1024


class PathRefused(ValueError):
    pass


def check(value, *, folder_ok: bool = False, max_bytes: int | None = None, name: str = "path",
          outside: str | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PathRefused(f"{name}: a path is needed")
    if any(ch in value for ch in "\x00\r\n"):
        raise PathRefused(f"{name}: NUL, CR and LF are not allowed")
    p = os.path.expanduser(value)
    if not os.path.isabs(p):
        raise PathRefused(f"{name}: must be an absolute path")
    try:
        st = os.lstat(p)
    except OSError:
        raise PathRefused(f"{name}: does not exist") from None
    if stat.S_ISLNK(st.st_mode):
        raise PathRefused(f"{name}: is a symlink; give the file itself ({os.path.realpath(p)})")
    real = os.path.realpath(p)
    try:
        rs = os.stat(real)
    except OSError:
        raise PathRefused(f"{name}: does not exist") from None
    if stat.S_ISDIR(rs.st_mode):
        if not folder_ok:
            raise PathRefused(f"{name}: is a folder; a file is needed")
    elif not stat.S_ISREG(rs.st_mode):
        raise PathRefused(f"{name}: is not a regular file")
    if not os.access(real, os.R_OK):
        raise PathRefused(f"{name}: is not readable")
    if outside:
        home = os.path.realpath(outside)
        if real == home or real.startswith(home.rstrip(os.sep) + os.sep):
            raise PathRefused(f"{name}: is inside mll's home folder; give a model file or folder")
    if max_bytes is not None and stat.S_ISREG(rs.st_mode) and rs.st_size > max_bytes:
        raise PathRefused(f"{name}: larger than {max_bytes} bytes")
    return real
