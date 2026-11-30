# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Local file arguments typed into the workbench. One check for every
`type: path` spec param and for edit-search/directions files: text without NUL/CR/LF; absolute after `expanduser`;
the given path itself is not a symlink (`lstat`; parent components may be links, e.g. macOS `/var` → `/private/var`);
its `realpath` exists and is a regular, readable file (a folder only where the spec says `folder`); at most
`max_bytes` when given (64 MiB for prompt and candidate files). The realpath is what is passed on, and what the page
shows when it refuses one.

0.7.0: `outside` refuses a realpath inside that folder (scan never reads mll's own home).
0.17.0 (review M2): `inside` decides that by file identity (`st_dev`/`st_ino` of the path and
each ancestor), never by comparing strings: APFS is case-insensitive, so `/USERS/…/MODELLENS` names the same folder.
`/api/fs` (fsbrowse.py) uses the same helper; `same_file` greys the open DB and its sidecars there."""
from __future__ import annotations

import os
import stat

FILE_MAX = 64 * 1024 * 1024


class PathRefused(ValueError):
    pass


def identity(path) -> tuple[int, int] | None:
    """(st_dev, st_ino) of `path` (links followed), or None when it cannot be read."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def inside(path, folder) -> bool:
    """True when `path` is `folder` or anything below it, by file identity: `path` and each of its ancestors (after
    realpath) are compared with `folder`'s (st_dev, st_ino). A folder that cannot be read contains nothing."""
    home = identity(folder)
    if home is None:
        return False
    p = os.path.realpath(path)
    while True:
        if identity(p) == home:
            return True
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent


def same_file(path, others) -> bool:
    """True when `path` (links not followed for the path itself) is one of `others` by file identity."""
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    me = (st.st_dev, st.st_ino)
    return any(identity(o) == me for o in others)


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
        if inside(real, outside):          # 0.17.0 (review M2): by identity, not by string prefix
            raise PathRefused(f"{name}: is inside mll's home folder; give a model file or folder")
    if max_bytes is not None and stat.S_ISREG(rs.st_mode) and rs.st_size > max_bytes:
        raise PathRefused(f"{name}: larger than {max_bytes} bytes")
    return real
