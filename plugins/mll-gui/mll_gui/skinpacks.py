# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.55.0: the app skins on disk, checked, and what their frame is served.

A skin is one flat folder with a `skin.json`. The shipped ones are package data (`mll_gui/skins/<id>/`), contributed ones are in
`$MODELLENS_HOME/skins/<id>/`; both pass the same check. A contributed skin is someone else's JavaScript: it is only ever served
for a sandboxed frame, with the headers below, and only the bytes that were checked (kept in memory under their digest, which is
part of the address: a file changed after the check is never served). Nothing here runs a skin or downloads one."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import stat
import threading
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILTIN = HERE / "skins"
SDK = HERE / "skinsdk"
API = 1
SOURCES = ("built-in", "contributed")
ID_RE = re.compile(r"[a-z][a-z0-9-]{1,30}")
FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}(?:\.[A-Za-z0-9_-]{1,32}){0,3}\.(js|css|png|svg|woff2)")
TYPES = {"js": "text/javascript; charset=utf-8", "css": "text/css; charset=utf-8", "png": "image/png", "svg": "image/svg+xml",
         "woff2": "font/woff2"}
MAX_SKINS, MAX_FILES, MAX_FILE, MAX_TOTAL, MAX_MANIFEST = 64, 40, 2 * 1024 * 1024, 8 * 1024 * 1024, 16 * 1024
READS = ("models", "table", "model", "evidence", "history", "evals", "jobs", "gates", "modifiers", "triage", "stats",
         "proxy.status", "proxy.sessions", "proxy.report", "proxy.requests")
TEXTS = {"name": 40, "description": 200, "author": 60, "version": 20}
THEME = ("ground", "panel", "ink", "muted", "accent", "line")
COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
MANIFEST = "skin.json"
KEYS = {"api", "id", "scope", "best_for", "reads", "theme", *TEXTS}
FONTS = ("SpaceGrotesk-Regular.woff2", "SpaceGrotesk-Bold.woff2", "JetBrainsMono-Regular.woff2", "JetBrainsMono-SemiBold.woff2")
SDK_FILES = {"skin-sdk.js": (SDK / "skin-sdk.js", TYPES["js"]), "skin-base.css": (SDK / "skin-base.css", TYPES["css"]),
             **{n: (HERE / "static" / n, TYPES["woff2"]) for n in FONTS}}
# every /skin/ answer but the skin document: a file opened as a page (an SVG with a script) is a dead page of no origin;
# readable from the frame's opaque origin (fonts, modules): nothing private is served there
FILE_HEADERS = {"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
                "Access-Control-Allow-Origin": "*"}


class SkinBad(ValueError):
    """Why a folder is not a usable skin (one line for the settings panel)."""


def _text(v, name: str, cap: int) -> str:
    if not isinstance(v, str) or not v.strip() or len(v) > cap or any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in v):
        raise SkinBad(f"skin.json: {name} must be one line of 1 to {cap} characters")
    return v.strip()


def _names(v, name: str, cap: int, n: int, known=None) -> list:
    if not isinstance(v, list) or len(v) > n:
        raise SkinBad(f"skin.json: {name} must be a list of at most {n}")
    out = [_text(x, name, cap) for x in v]
    bad = [x for x in out if known is not None and x not in known]
    if bad:
        raise SkinBad(f"skin.json: {name}: no such read {bad[0]!r}")
    return list(dict.fromkeys(out))


def manifest(raw: bytes, folder: str) -> dict:
    try:
        d = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise SkinBad("skin.json is not JSON") from None
    if not isinstance(d, dict):
        raise SkinBad("skin.json must be an object")
    extra = sorted(str(k)[:40] for k in set(d) - KEYS)
    if extra:
        raise SkinBad(f"skin.json: unknown key {extra[0]!r}")
    if d.get("api") != API or isinstance(d.get("api"), bool):
        raise SkinBad(f"skin.json: api must be {API} (this mll-gui knows no other)")
    if d.get("scope", "app") != "app":
        raise SkinBad("skin.json: scope must be \"app\"")
    if d.get("id") != folder:
        raise SkinBad("skin.json: id must be the folder's name")
    out = {k: _text(d.get(k), k, cap) for k, cap in TEXTS.items()}
    theme = d.get("theme", {})
    if not isinstance(theme, dict) or set(theme) - set(THEME) or \
            not all(isinstance(v, str) and COLOUR.fullmatch(v) for v in theme.values()):
        raise SkinBad(f"skin.json: theme holds #rrggbb colours for {', '.join(THEME)}")
    return {"id": folder, "scope": "app", **out, "best_for": _names(d.get("best_for", []), "best_for", 60, 6),
            "reads": _names(d.get("reads", []), "reads", 40, len(READS), READS), "theme": theme}


def _read(folder_fd: int, name: str, cap: int) -> bytes:
    """One regular file of the folder, never through a symlink, at most `cap` bytes."""
    try:
        fd = os.open(name, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0), dir_fd=folder_fd)
    except OSError:
        raise SkinBad(f"{name}: cannot be read (a link?)") from None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise SkinBad(f"{name}: not a plain file")
    with os.fdopen(fd, "rb") as f:
        data = f.read(cap + 1)
    if len(data) > cap:
        raise SkinBad(f"{name}: larger than {cap} bytes")
    return data


def load(folder: Path) -> dict:
    """The checked skin: its manifest, digest and files (bytes). SkinBad says why not."""
    if not ID_RE.fullmatch(folder.name) or folder.name == "sdk":
        raise SkinBad("the folder's name must be 2 to 31 of a-z, 0-9 and -, starting with a letter (and not sdk)")
    try:
        fd = os.open(folder, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise SkinBad("not a plain folder (links are not followed)") from None
    try:
        names = sorted(os.listdir(fd))
        if len(names) > MAX_FILES + 1:
            raise SkinBad(f"more than {MAX_FILES} files")
        if MANIFEST not in names:
            raise SkinBad("no skin.json")
        raw = _read(fd, MANIFEST, MAX_MANIFEST)
        doc = manifest(raw, folder.name)
        files, total, h = {}, 0, hashlib.sha256(raw)
        for n in names:
            if n == MANIFEST:
                continue
            if not FILE_RE.fullmatch(n):
                raise SkinBad(f"{n[:60]!r}: only plain .js, .css, .png, .svg and .woff2 files, no folders or dot files")
            data = _read(fd, n, MAX_FILE)
            total += len(data)
            if total > MAX_TOTAL:
                raise SkinBad(f"larger than {MAX_TOTAL} bytes together")
            h.update(b"\0" + n.encode() + b"\0" + hashlib.sha256(data).digest())
            files[n] = data
    finally:
        os.close(fd)
    if "main.js" not in files:
        raise SkinBad("no main.js")
    return {**doc, "digest": h.hexdigest(), "files": files}


def stranger(doc: dict) -> None:
    """A contributed skin signs with its own name, and its name mixes no look-alike letters."""
    if unicodedata.normalize("NFKC", doc["author"]).casefold().strip() in ("mll", "modellens"):
        raise SkinBad("only mll's own skins have the author mll")
    for text in (doc["name"], doc["author"]):
        scripts = {unicodedata.name(c, "?").split()[0] for c in text if c.isalpha()}
        if "LATIN" in scripts and scripts & {"CYRILLIC", "GREEK"}:
            raise SkinBad("a name mixes Latin with Cyrillic or Greek letters")


class SkinPacks:
    def __init__(self, home, builtin: Path = BUILTIN):
        self.home, self.builtin = home, builtin              # home(): $MODELLENS_HOME, asked on every list
        self.lock = threading.Lock()
        self.packs: dict = {}                                # (source, id, digest) -> checked skin
        self.last: list = []

    def _folders(self, source: str) -> list:
        root = self.builtin if source == "built-in" else Path(self.home()) / "skins"
        try:
            names = sorted(e.name for e in os.scandir(root) if e.is_dir(follow_symlinks=True))
        except OSError:
            return []
        return [root / n for n in names if not n.startswith((".", "_"))]     # _starter: the contributors' example

    def list(self) -> dict:
        """Every skin found, checked now; a bad one with its reason. What was checked is what is served."""
        rows, packs, seen, names = [], {}, set(), [["classic"]]
        for source in SOURCES:
            folders = self._folders(source)
            for folder in folders[:MAX_SKINS]:
                row = {"id": folder.name[:64], "source": source}
                try:
                    s = load(folder)
                    if s["id"] in seen:
                        raise SkinBad("a built-in skin has this id")
                    if source != SOURCES[0]:
                        stranger(s)
                    called = unicodedata.normalize("NFKC", s["name"]).casefold().split()
                    if called in names:                      # nobody's skin reads as mll's own
                        raise SkinBad("another skin, or mll's Classic, has this name")
                except SkinBad as exc:
                    rows.append({**row, "name": row["id"], "broken": str(exc)})
                    continue
                seen.add(s["id"])
                names.append(called)
                packs[(source, s["id"], s["digest"])] = s
                rows.append({**row, **{k: v for k, v in s.items() if k != "files"},
                             "url": f"/skin/{source}/{s['id']}/{s['digest']}/"})
        with self.lock:
            self.packs = packs
        return {"skins": rows, "folder": str(Path(self.home()) / "skins")}

    def find(self, source: str, sid: str, digest: str) -> dict | None:
        with self.lock:
            return self.packs.get((source, sid, digest))


def document(pack: dict, base: str) -> bytes:
    """The frame's page: written here, never by the skin. The SDK runs first, then the skin."""
    css = "".join(f'<link rel="stylesheet" href="{html.escape(base + n)}">\n' for n in sorted(pack["files"]) if n.endswith(".css"))
    return (f'<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">\n<title>{html.escape(pack["name"])}</title>\n'
            f'<script src="/skin/sdk/skin-sdk.js"></script>\n<link rel="stylesheet" href="/skin/sdk/skin-base.css">\n{css}'
            f'<script type="module" crossorigin="anonymous" src="{html.escape(base)}main.js"></script>\n</head>\n'
            f'<body><div id="skin"></div></body>\n</html>\n').encode()


def document_headers(origin: str, base: str) -> dict:
    """No origin, no network, no inner frames, no text turned into markup. `Connection-Allowlist` (Chromium 152+) also stops
    what a CSP does not: prerender, a link opened in a new tab, WebRTC."""
    own, sdk = origin + base, origin + "/skin/sdk/"
    csp = (f"sandbox allow-scripts; default-src 'none'; script-src {own} {sdk}; style-src {own} {sdk}; img-src {own} data:; "
           f"font-src {own} {sdk}; connect-src 'none'; frame-src 'none'; worker-src 'none'; form-action 'none'; base-uri 'none'; "
           f"frame-ancestors {origin}; require-trusted-types-for 'script'; trusted-types 'none'")
    return {"Content-Security-Policy": csp, "Connection-Allowlist": "(response-origin)", "X-DNS-Prefetch-Control": "off"}


def answer(packs: SkinPacks, path: str, origin: str):
    """(body, content type, headers to set, headers to leave out) for a GET under /skin/, or None (404)."""
    seg = path.split("/")[2:]                            # "/skin/<source>/<id>/<digest>/<file or nothing>"
    if len(seg) == 2 and seg[0] == "sdk" and seg[1] in SDK_FILES:
        p, ctype = SDK_FILES[seg[1]]
        return p.read_bytes(), ctype, FILE_HEADERS, ()
    if len(seg) != 4 or seg[0] not in SOURCES:
        return None
    pack = packs.find(seg[0], seg[1], seg[2])
    if pack is None:
        return None
    base = f"/skin/{seg[0]}/{seg[1]}/{seg[2]}/"
    if seg[3] == "":
        return document(pack, base), "text/html; charset=utf-8", document_headers(origin, base), ("X-Frame-Options",)
    data = pack["files"].get(seg[3])
    return None if data is None else (data, TYPES[seg[3].rsplit(".", 1)[1]], FILE_HEADERS, ())
