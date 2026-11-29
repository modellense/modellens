# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Path checks shared by the API and plugins."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Callable


def root_guard(roots) -> "Callable[[str], None]":
    """A path check: raises PermissionError for files outside the given roots."""
    resolved = [Path(r).expanduser().resolve() for r in roots]

    def guard(path: str) -> None:
        p = Path(path).expanduser().resolve()
        if not any(p == r or r in p.parents for r in resolved):
            raise PermissionError(f"path outside MODELLENS_SCAN_ROOTS: {p}")
    return guard


def mll_home() -> Path:
    """mll's own folder (v0.16.0): `MODELLENS_HOME`, else `~/.modellens`; created with mode 0700."""
    p = Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser()
    p.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p


class PluginDataError(Exception):
    """v0.19.0: a plugin's data folder cannot be used (bad name, inside mll's own checkout, or leaving mll_home())."""


_DATA_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


def own_checkout() -> Path | None:
    """The source checkout the running `modellens` package comes from, or None for an installed wheel (plan v0.19.0
    M7): the package's parent folder when its pyproject.toml names `modellens` (a `.git` folder or a worktree's `.git`
    file is not needed: an unpacked source tree counts too)."""
    root = Path(__file__).resolve().parent.parent
    try:
        text = (root / "pyproject.toml").read_text(encoding="utf-8")
    except OSError:
        return None
    return root if re.search(r'(?m)^name\s*=\s*"modellens"\s*$', text) else None


def _inside(p: Path, root: Path) -> bool:
    return p == root or root in p.parents


def data_dir(name: str, *, create: bool = True) -> Path:
    """v0.19.0 (plan §1.1, revision M7): `mll_home()/plugins/<name>/`, created 0700 (tightened when looser). Refused
    (PluginDataError) when the resolved home is inside mll's own checkout, or when `plugins` or the folder resolves
    outside the home (a symlink leaving it; checked before anything is created, work review F3). A home that is a
    symlink, or that lives in some other git repository (a dotfiles `~/.git`), is fine. `create=False` (work review
    F8): the same checks on what exists, nothing created, the path returned whether or not it exists."""
    if not isinstance(name, str) or not _DATA_NAME.fullmatch(name):
        raise PluginDataError(f"invalid plugin data name {name!r}")
    home = Path(os.environ.get("MODELLENS_HOME") or "~/.modellens").expanduser().resolve()   # checked before creating
    co = own_checkout()
    if co is not None and _inside(home, co.resolve()):
        raise PluginDataError(f"mll home {home} is inside mll's own checkout {co}; set MODELLENS_HOME elsewhere")
    if create:
        home = mll_home().resolve()
    plugins_dir = home / "plugins"
    d = plugins_dir / name
    for part in (plugins_dir, d):
        if (part.is_symlink() or part.exists()) and not _inside(part.resolve(), home):
            raise PluginDataError(f"plugin data folder {part} resolves outside the mll home ({part.resolve()})")
    if not create:
        return d
    if not plugins_dir.exists():
        plugins_dir.mkdir(mode=0o700)
    if not (d.is_symlink() or d.exists()):
        d.mkdir(mode=0o700)
    if not d.is_dir():
        raise PluginDataError(f"plugin data folder {d} is not a directory")
    d = d.resolve()
    if not _inside(d, home):
        raise PluginDataError(f"plugin data folder {d} resolves outside the mll home")
    if (d.stat().st_mode & 0o777) != 0o700:
        os.chmod(d, 0o700)
    return d
