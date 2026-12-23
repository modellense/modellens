# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.55.0: app skins, built-in and
contributed. The frame's own guarantees are tried by a hostile skin in full Chrome: tests/browser/sandbox.js."""
import json
import os
import re
import shutil

import pytest

import gfix
from mll_gui import server, skinpacks, skintable

GOOD = {"api": 1, "id": "mine", "scope": "app", "name": "Mine", "description": "d", "author": "a", "version": "1", "reads": ["models"]}


def put(root, name="mine", doc=None, files=None):
    d = root / name
    d.mkdir(parents=True)
    (d / "skin.json").write_text(json.dumps({**GOOD, "id": name, **(doc or {})}))
    for n, body in ({"main.js": "mll.ready()"} | (files or {})).items():
        (d / n).write_bytes(body if isinstance(body, bytes) else body.encode())
    return d


def row(app_or_packs, name="mine"):
    return next(s for s in app_or_packs.list()["skins"] if s["id"] == name and s["source"] == "contributed")


@pytest.fixture
def packs(tmp_path):
    return skinpacks.SkinPacks(lambda: tmp_path)


# ---------------------------------------------------------------- headers
def test_the_skin_document_and_its_files(gui, tmp_path):
    put(tmp_path / "home" / "skins", files={"skin.css": "body{}", "logo.svg": "<svg/>", "x.png": b"p", "f.woff2": b"f"})
    st, doc = gui.jget("/api/skins")
    s = next(x for x in doc["skins"] if x["id"] == "mine")
    assert len(s["digest"]) == 64 and st == 200 and s["url"] == f"/skin/contributed/mine/{s['digest']}/" and "files" not in s
    st, hs, body = gui.get(s["url"])
    o = f"http://127.0.0.1:{gui.port}"
    own, sdk = o + s["url"], o + "/skin/sdk/"
    assert hs["content-security-policy"] == (
        f"sandbox allow-scripts; default-src 'none'; script-src {own} {sdk}; style-src {own} {sdk}; img-src {own} data:; font-src {own} {sdk}; "
        f"connect-src 'none'; frame-src 'none'; worker-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors {o}; "
        "require-trusted-types-for 'script'; trusted-types 'none'")
    assert st == 200 and hs["connection-allowlist"] == "(response-origin)" and "x-frame-options" not in hs
    assert "access-control-allow-origin" not in hs and hs["x-content-type-options"] == "nosniff" and hs["cache-control"] == "no-store"
    assert body.index(b"skin-sdk.js") < body.index(b"skin.css") < body.index(b"main.js")
    for n in ("main.js", "skin.css", "logo.svg", "x.png", "f.woff2", None):
        st, hs, _ = gui.get(s["url"] + n if n else "/skin/sdk/skin-sdk.js")
        assert st == 200 and hs["content-security-policy"] == "sandbox; default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'", n
        assert hs["access-control-allow-origin"] == "*" and hs["x-frame-options"] == "DENY"


def test_only_the_page_itself_may_frame_a_skin_and_other_headers_stay(gui):
    for path in ("/", "/index.html"):
        assert gui.get(path)[1]["content-security-policy"] == f"{server.CSP}; frame-src http://127.0.0.1:{gui.port}/skin/"
    for path in ("/app.css", "/core.js", "/skinhost.js", "/api/ping", "/api/skins", "/nope"):
        hs = gui.get(path)[1]
        assert hs["content-security-policy"] == server.CSP and hs["x-frame-options"] == "DENY" and "access-control-allow-origin" not in hs


def test_paths_outside_the_checked_list_are_404(gui, tmp_path):
    put(tmp_path / "home" / "skins")
    s = row(gui.app.skins) if hasattr(gui, "app") else next(x for x in gui.jget("/api/skins")[1]["skins"] if x["id"] == "mine")
    u = s["url"]
    for p in (u + "skin.json", u + "nope.js", u + "../skin.json", u + "%2e%2e/skin.json", u + "main.js/", u[:-1], "/skin/", "/skin/sdk/", "/skin/sdk/core.js",
              "/skin/contributed/mine/main.js", "/skin/built-in/mine/" + s["digest"] + "/", "/skin/contributed/mine/" + s["digest"][:16] + "/", "/skin-sdk.js"):
        assert gui.get(p)[0] == 404, p


def test_the_checked_bytes_are_served_not_the_files_of_now(gui, tmp_path):
    d = put(tmp_path / "home" / "skins")
    get = lambda: next(x for x in gui.jget("/api/skins")[1]["skins"] if x["id"] == "mine")      # noqa: E731
    first = get()
    (d / "main.js").write_text("evil()")
    assert gui.get(first["url"] + "main.js")[2] == b"mll.ready()"
    second = get()
    assert second["digest"] != first["digest"] and gui.get(first["url"])[0] == 404 and gui.get(second["url"] + "main.js")[2] == b"evil()"


# ---------------------------------------------------------------- the folder check
@pytest.mark.parametrize("doc, files, why", [
    ({"api": 2}, {}, "api must be 1"), ({"api": True}, {}, "api must be 1"), ({"id": "other"}, {}, "folder's name"), ({"scope": "new"}, {}, "scope"),
    ({"extra": 1}, {}, "unknown key"), ({"name": ""}, {}, "name must be"), ({"name": "a\nb"}, {}, "name must be"), ({"author": "x" * 81}, {}, "author must be"),
    ({"reads": ["keys"]}, {}, "no such read"), ({"reads": "models"}, {}, "reads must be a list"), ({"theme": {"ground": "red"}}, {}, "#rrggbb"),
    ({"theme": {"shadow": "#000000"}}, {}, "#rrggbb"), ({}, {"page.html": "x"}, "only plain"), ({}, {".x.js": "x"}, "only plain"),
    ({}, {"big.js": b"x" * (skinpacks.MAX_FILE + 1)}, "larger than"), ({}, {f"f{i}.js": "x" for i in range(skinpacks.MAX_FILES)}, "more than"),
    ({}, {f"b{i}.png": b"x" * skinpacks.MAX_FILE for i in range(4)}, "bytes together"),
])
def test_a_bad_folder_is_listed_with_its_reason(packs, tmp_path, doc, files, why):
    put(tmp_path / "skins", doc=doc, files=files)
    s = row(packs)
    assert why in s["broken"] and "url" not in s and "\n" not in s["broken"]
    assert not packs.packs or all(k[1] != "mine" for k in packs.packs)


def test_links_folders_and_missing_files(packs, tmp_path):
    secret = tmp_path / "secret.js"
    secret.write_text("key")
    root = tmp_path / "skins"
    os.symlink(secret, put(root, "linked") / "a.js")
    (put(root, "nested") / "sub.js").mkdir()
    (put(root, "nomain") / "main.js").unlink()
    (root / "nomanifest").mkdir()
    (root / "notjson").mkdir()
    (root / "notjson" / "skin.json").write_text("{")
    os.symlink(put(tmp_path / "away", "elsewhere"), root / "elsewhere")
    os.mkfifo(put(root, "pipe") / "a.js")
    put(root, "Upper")
    put(root, "sdk")
    got = {s["id"]: s.get("broken", "") for s in packs.list()["skins"] if s["source"] == "contributed"}
    for k, why in {"linked": "cannot be read", "nested": "not a plain file", "nomain": "no main.js", "nomanifest": "no skin.json", "notjson": "not JSON", "elsewhere": "links are not followed",
                   "pipe": "not a plain file", "Upper": "folder's name", "sdk": "not sdk"}.items():
        assert why in got[k], (k, got[k])


def test_a_contributed_skin_cannot_take_a_built_in_id(packs, tmp_path):
    put(tmp_path / "skins", "loom")
    assert "built-in" in row(packs, "loom")["broken"]


@pytest.mark.parametrize("name", ["Classic", " cLASSIC ", "Loom", "\uff2coom", "BENCH"])
def test_a_contributed_skin_cannot_take_mlls_names(packs, tmp_path, name):
    """the picker shows names, so a stranger's skin never reads as Classic or one of mll's own."""
    put(tmp_path / "skins", doc={"name": name})
    assert "has this name" in row(packs)["broken"]


@pytest.mark.parametrize("doc,why", [({"author": " MLL"}, "author mll"), ({"name": "\u0421lassic"}, "mixes"), ({"name": "\u0420\u0430\u0443\u043d\u0434"}, None)])
def test_a_contributed_skin_signs_with_its_own_name(packs, tmp_path, doc, why):
    """No author mll, no look-alike letters; a name wholly in another script is fine."""
    put(tmp_path / "skins", doc=doc)
    broken = row(packs).get("broken")
    assert (why in broken) if why else not broken


def test_the_built_in_skins_pass_the_same_check(packs):
    rows = [s for s in packs.list()["skins"] if s["source"] == "built-in"]
    assert [s["id"] for s in rows] == sorted(p.parent.name for p in skinpacks.BUILTIN.glob("[a-z]*/skin.json")) and len(rows) >= 4
    for s in rows:
        assert "broken" not in s and s["description"] and s["best_for"] and set(s["theme"]) == set(skinpacks.THEME), s


def test_the_skins_know_the_cores_contradictions():
    """The core writes its notes and its contradictions into one field; the skins tell them apart by these words."""
    import inspect

    from modellens import listings
    src = inspect.getsource(listings.contradictions)
    for words in ("listed cutoff ", "listing aliases the id to ", "listing says expired on "):
        assert f'out.append(f"{words}' in src


def test_the_starter_becomes_a_skin_when_copied(packs, tmp_path):
    """What the guide says to copy passes the check as it is; the guide's lists are the code's."""
    dst = tmp_path / "skins" / "my-skin"
    dst.parent.mkdir(exist_ok=True)
    shutil.copytree(skinpacks.BUILTIN / "_starter", dst)
    row = next(s for s in packs.list()["skins"] if s["id"] == "my-skin")
    assert "broken" not in row and row["source"] == "contributed"
    guide = (skinpacks.HERE.parent / "docs" / "skins.md").read_text()
    assert all(f"`{r}" in guide for r in skinpacks.READS)
    host = (skinpacks.HERE / "static" / "skinhost.js").read_text()
    kinds = re.findall(r'^    "?([a-z.]+)"?: \{ args: \["kind"', host, re.M)
    assert len(kinds) == 6 and all(f'kind: "{k}"' in guide for k in kinds)


def test_a_missing_folder_is_no_skins(packs):
    assert [s for s in packs.list()["skins"] if s["source"] == "contributed"] == []


# ---------------------------------------------------------------- static rules
@pytest.mark.parametrize("p", sorted(p for d in (skinpacks.BUILTIN, skinpacks.SDK) for p in d.rglob("*.js")), ids=lambda p: p.parent.name + "/" + p.name)
def test_skins_ask_for_nothing_the_frame_forbids(p):
    src = re.sub(r"//.*", "", p.read_text())
    for word in ("innerHTML", "outerHTML", "insertAdjacentHTML", "eval(", "fetch(", "XMLHttpRequest", "WebSocket(", "localStorage", "requestAnimationFrame("):
        assert word not in src, word
    if "setInterval(" in src:                              # a clock only for Wire's moving chart, and it rests in a hidden tab
        assert p.parent.name == "wire" and src.count("setInterval(") == src.count("setInterval(() => { if (!document.hidden")


def test_the_sdk_is_never_loaded_by_mlls_page():
    assert "skin-sdk" not in (server.STATIC / "index.html").read_text() and not any("sdk" in n for n in server.FILES)


# ---------------------------------------------------------------- the table
def seed(lens, **fields):
    from modellens.schemas import FieldResult, ModelProfile, Target
    p = ModelProfile(target=Target(kind="endpoint", location=f"https://h{len(lens.store.list())}.example/v1", model_hint="org/m"))
    for k, v in fields.items():
        p.fields[k.replace("__", ".")] = FieldResult(value=v, confidence=.9, sources=["t"])
    lens.store.save(p)
    return p.id


def test_the_table_has_values_and_coverage(lens, gui):
    a = seed(lens, deployment__auth="public listing", deployment__capabilities=["tools"] * 30, deployment__service="x" * 900, deployment__drift=[])
    b = seed(lens, deployment__auth="unknown")
    st, d = gui.jget("/api/skin-table?fields=target.model,deployment.auth,deployment.capabilities,deployment.service,deployment.drift")
    assert st == 200 and d["total"] == 2 and d["rows"][b] == ["org/m", "unknown", None, None, None]
    assert d["rows"][a][1] == "public listing" and len(d["rows"][a][2]) == skintable.MAX_ITEMS and len(d["rows"][a][3]) == skintable.MAX_STR
    assert d["coverage"] == {"target.model": 2, "deployment.auth": 2, "deployment.capabilities": 1, "deployment.service": 1, "deployment.drift": 0}


def test_the_table_refuses_other_fields_and_hides_secrets(lens, gui):
    pid = seed(lens, deployment__service="sk-ant-" + "api03-" + "A1b2" * 12)
    assert gui.jget("/api/skin-table?fields=deployment.service")[1]["rows"][pid] == [None]
    for q in ("", "?fields=", "?fields=deployment.available_models", "?fields=nope", "?fields=deployment.auth,deployment.auth", "?fields=deployment.auth&x=1",
              "?fields=" + ",".join(skintable.FIELDS[:25])):
        assert gui.jget("/api/skin-table" + q)[0] == 400, q


def test_the_table_follows_a_changed_profile(lens, gui):
    pid = seed(lens, deployment__auth="unknown")
    assert gui.jget("/api/skin-table?fields=deployment.auth")[1]["rows"][pid] == ["unknown"]
    p = lens.store.get(pid)
    p.fields["deployment.auth"].value = "public listing"
    p.updated_at = "2099-01-01T00:00:00+00:00"
    lens.store.save(p)
    assert gui.jget("/api/skin-table?fields=deployment.auth")[1]["rows"][pid] == ["public listing"]
    lens.store.delete(pid) if hasattr(lens.store, "delete") else None


def test_a_foreign_page_cannot_list_skins(gui):
    assert gui.jget("/api/skins", headers={"Origin": "null"})[0] == 403
    assert gui.jget("/api/skin-table?fields=deployment.auth", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
