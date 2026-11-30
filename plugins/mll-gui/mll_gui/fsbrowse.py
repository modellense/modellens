# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""The folder browser behind `GET /api/fs` (reviews M2, M3, m2-m4, m8). It lists the
direct entries of one folder so the page can fill a local model path for `mll scan`; nothing else.

- In process, no subprocess, never under the catalogue lock. The listing runs in a worker thread joined after
  `DEADLINE` (a stalled mount answers "did not answer"); one listing at a time, and the slot stays held until a worker
  that timed out really ends (a second request meanwhile = 429), so a stall never piles up threads.
- At most `SCAN_MAX` entries are read and `SHOW_MAX` shown (folders first, then names); kinds come from `DirEntry`
  without following links; only the files shown are stat'ed; no file is opened, nothing is hashed.
- Refused with one wording that never says whether a path exists (`REFUSED`): a relative path, `~`, NUL/CR/LF, anything
  that is not an existing readable folder, and anything inside mll's home by file identity (`paths.inside`).
- A link is listed as `link`; it carries the resolved path only when that passes every check (a folder this browser
  lists, or a file `paths.check` accepts for scan), so a chosen path never fails later for a reason known here.
- Names that `scrub` (with the key in use) or `escape_control` would change, or that are not valid UTF-8, are shown
  masked and cannot be chosen; mll's home and the open DB with its sidecars are listed greyed (identity, not names)."""
from __future__ import annotations

import os
import stat
import threading

from modellens.plugin_api import endpoint, scrub

from . import paths

DEADLINE = 3.0
SCAN_MAX = 20_000
SHOW_MAX = 2000
PATH_MAX = 4096
REFUSED = "not a folder this browser lists"
TIMEOUT = "the folder did not answer in 3 s (a stalled or slow mount?): type the path instead"
BUSY = "a listing is still running: try again in a moment"
SIDECARS = ("", "-wal", "-shm", "-journal")


class FsRefused(Exception):
    def __init__(self, status: int, error: str, **extra):
        super().__init__(error)
        self.status, self.error, self.extra = status, error, extra


def _clean_name(name: str, keys) -> tuple[str, bool]:
    """(the text shown, choosable)."""
    try:
        name.encode("utf-8")
        ok = True
    except UnicodeEncodeError:
        name = name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
        ok = False
    shown = endpoint.escape_control(scrub(name, list(keys)))
    return shown, ok and shown == name


class FsBrowser:
    def __init__(self, home, db_path, keys=lambda: []):
        self.home = home                      # callable → mll's home folder
        self.db_path = db_path                # the open catalogue (its sidecars are greyed too)
        self.keys = keys
        self.slot = threading.Lock()          # held by the worker until it ends (n1)
        self.scandir = os.scandir             # tests put a slow one here
        self.deadline = DEADLINE

    # ---- the request
    def _target(self, value) -> str:
        if value is None:
            return os.path.expanduser("~")
        if not isinstance(value, str) or not value or len(value) > PATH_MAX or value.startswith("~") \
                or any(ch in value for ch in "\x00\r\n") or not os.path.isabs(value):
            raise FsRefused(400, REFUSED)
        return value

    def list(self, value, hidden: bool = False) -> dict:
        target = self._target(value)
        if not self.slot.acquire(blocking=False):
            raise FsRefused(429, BUSY)
        box: dict = {}

        def work():
            try:
                box["reply"] = self._list(target, hidden)
            except FsRefused as exc:
                box["refused"] = exc
            except Exception:  # noqa: BLE001 — any OS surprise is the one refusal, never a trace
                box["refused"] = FsRefused(400, REFUSED)
            finally:
                self.slot.release()

        t = threading.Thread(target=work, name="mll-gui-fs", daemon=True)
        try:
            t.start()
        except Exception:
            self.slot.release()
            raise
        t.join(self.deadline)
        if t.is_alive():
            raise FsRefused(504, TIMEOUT)
        if "refused" in box:
            raise box["refused"]
        return box["reply"]

    # ---- the worker
    def _greyed(self) -> list[str]:
        db = str(self.db_path or "")
        return [db + s for s in SIDECARS if db]

    def _listable(self, real: str) -> bool:
        try:
            st = os.stat(real)
        except OSError:
            return False
        return stat.S_ISDIR(st.st_mode) and os.access(real, os.R_OK | os.X_OK) and not paths.inside(real, self.home())

    def _list(self, target: str, hidden: bool) -> dict:
        real = os.path.realpath(target)
        keys = list(self.keys())
        if not self._listable(real) or _clean_name(real, keys)[0] != real:
            raise FsRefused(400, REFUSED)
        home_id = paths.identity(self.home())
        greyed = self._greyed()
        rows, scanned, cut = [], 0, False
        with self.scandir(real) as it:
            for e in it:
                scanned += 1
                if scanned > SCAN_MAX:
                    cut = True
                    break
                if e.name.startswith(".") and not hidden:
                    continue
                try:
                    if e.is_symlink():
                        kind = "link"
                    elif e.is_dir(follow_symlinks=False):
                        kind = "folder"
                    elif e.is_file(follow_symlinks=False):
                        kind = "file"
                    else:
                        kind = "other"
                except OSError:
                    kind = "other"
                rows.append((0 if kind == "folder" else 1, e.name.lower(), e.name, kind, e))
        rows.sort(key=lambda r: r[:3])
        shown = rows[:SHOW_MAX]
        entries = [self._entry(real, r[2], r[3], r[4], keys, home_id, greyed) for r in shown]
        parent = os.path.dirname(real)
        # 0.18.1 (row C1): a folder that holds mll's home is never offered as "Use this folder" (scan would walk into it)
        holds_home = paths.inside(self.home(), real)
        return {"path": real, "parent": parent if parent != real and self._listable(parent) else None,
                "choosable": not holds_home, "note": "contains mll's own home folder" if holds_home else None,
                "entries": entries, "shown": len(entries), "more": len(rows) - len(entries), "cut": cut,
                "scanned": min(scanned, SCAN_MAX), "hidden": bool(hidden)}

    def _entry(self, folder, name, kind, e, keys, home_id, greyed) -> dict:
        shown, ok = _clean_name(name, keys)
        full = os.path.join(folder, name)
        out = {"name": shown, "kind": kind, "size": None, "path": None, "enter": False, "choose": False, "note": None}
        if not ok:
            out["note"] = "name masked: type the path"
            return out
        if kind == "file":
            try:
                st = e.stat(follow_symlinks=False)
                out["size"] = st.st_size
            except OSError:
                return out
            if paths.same_file(full, greyed):
                out["note"] = "the open catalogue"
                return out
            if os.access(full, os.R_OK):
                out.update(path=full, choose=True)
            else:
                out["note"] = "not readable"
        elif kind == "folder":
            try:
                me = (e.stat(follow_symlinks=False).st_dev, e.inode())
            except OSError:
                return out
            if home_id is not None and me == home_id:
                out["note"] = "mll's home folder"
                return out
            if os.access(full, os.R_OK | os.X_OK):
                out.update(path=full, enter=True, choose=True)
            else:
                out["note"] = "not readable"
        elif kind == "link":                  # m2: resolved first; the result must pass every check
            real = os.path.realpath(full)
            if _clean_name(real, keys)[0] != real:
                out["note"] = "link target masked"
            elif self._listable(real):
                out.update(path=real, enter=True, choose=True, note="link to a folder")
            else:
                try:
                    paths.check(real, folder_ok=False, outside=str(self.home()), name="path")
                except paths.PathRefused:
                    out["note"] = "link target not usable"
                else:
                    if paths.same_file(real, greyed):
                        out["note"] = "the open catalogue"
                    else:
                        out.update(path=real, choose=True, note="link to a file")
        return out
