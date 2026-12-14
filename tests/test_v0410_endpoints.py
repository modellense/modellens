# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.41.0: 113 known endpoints from the owner's list; `docs` optional."""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, endpoints

ROOT = Path(__file__).resolve().parents[1]
OWNER_LIST = ROOT / "tests" / "fixtures" / "endpoints-2026-11-29.txt"
SECOND_LEVEL = {"co", "com", "net", "org", "ac", "io", "ai"}      # a label before these is the registrable one
NOT_QUALIFIERS = {"api", "www"}
VERSION_SEG = re.compile(r"^v\d+$")
FIRST_NEW = "abacus"                       # the first owner entry: everything from here on is the addition
LATER = ["berget", "pollinations", "llm7"]  # after v0.41.1 and v0.43.0: after the list
CLIENT_DEFAULTS = 79           # after v0.60.0: client-library default base URLs, after LATER


def owner_urls() -> list[str]:
    return [ln.strip() for ln in OWNER_LIST.read_text().splitlines() if ln.strip()]


def _clean(s: str) -> str:
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9-]", "-", s.lower())).strip("-")


def _base_label(host: str) -> tuple[str, list[str]]:
    """(registrable label, the subdomain labels before it, left to right)."""
    labels = [x for x in host.lower().split(".") if x]
    i = len(labels) - 2
    if len(labels) >= 3 and labels[i] in SECOND_LEVEL:
        i -= 1
    return labels[i], labels[:i]


def _tokens(url: str) -> list[str]:
    u = urlsplit(url)
    _, subs = _base_label(u.hostname or "")
    segs = [s for s in u.path.split("/") if s]
    return [_clean(t) for t in [*subs, *segs] if t.lower() not in NOT_QUALIFIERS and not VERSION_SEG.match(t.lower())]


def derive(urls: list[str], shipped: set[str]) -> list[tuple[str, str]]:
    """(name, base URL) for every owner URL, deterministic: the host's registrable label; on a clash with a shipped name
    or another new entry, qualified by the first subdomain/path token the clashing entries do not all share."""
    bases = [_clean(_base_label(urlsplit(u).hostname or "")[0]) for u in urls]
    out = []
    for i, (u, b) in enumerate(zip(urls, bases)):
        group = [j for j, x in enumerate(bases) if x == b]
        if len(group) == 1 and b not in shipped:
            out.append((b, u))
            continue
        others = [set(_tokens(urls[j])) for j in group if j != i]
        distinct = [t for t in _tokens(u) if not others or not all(t in o for o in others)]
        if not distinct and b not in shipped:
            out.append((b, u))
        else:
            out.append((f"{b}-{distinct[0]}", u))
    return out


def shipped_entries():
    return endpoints.read_file(endpoints.FILE)


def split_shipped():
    eps = shipped_entries()
    first = next(i for i, e in enumerate(eps) if e.name == FIRST_NEW)
    end = len(eps) - CLIENT_DEFAULTS
    assert [e.name for e in eps[end - len(LATER):end]] == LATER and eps[end].name == "byteplus-ark"
    return eps[:first], eps[first:end - len(LATER)]


def test_the_shipped_file_validates_and_holds_113_new_entries_in_order():
    old, new = split_shipped()
    urls = owner_urls()
    assert len(urls) == 122
    old_urls = {e.base_url.rstrip("/") for e in old}
    kept = [u for u in urls if u.rstrip("/") not in old_urls]
    assert len(urls) - len(kept) == 9 and len(new) == 113
    assert [e.base_url for e in new] == kept
    for e in new:
        assert (e.api_style, e.auth, e.docs, e.region, e.local, e.kind) == ("openai", "bearer", None, None, False,
                                                                             "storefront")


def test_names_are_regenerated_from_the_list():
    old, new = split_shipped()
    old_urls = {e.base_url.rstrip("/") for e in old}
    kept = [u for u in owner_urls() if u.rstrip("/") not in old_urls]
    assert [(e.name, e.base_url) for e in new] == derive(kept, {e.name for e in old})
    names = {e.name: e.base_url for e in new}
    assert names["cortecs"] == "https://api.cortecs.ai/v1"
    assert names["munito"].startswith("https://api.munito.ai") and names["munito-eu"].startswith("https://api.eu.")
    assert names["opencode"].endswith("/inference/openai/v1") and names["opencode-go"].endswith("/go/openai/v1")
    assert names["cerebras-public"] == "https://api.cerebras.ai/public/v1"
    assert names["novita-openai"] == "https://api.novita.ai/openai"


def test_no_duplicate_names_or_base_urls_and_no_hex_names():
    eps = shipped_entries()
    assert len({e.name for e in eps}) == len(eps)
    assert len({e.base_url.rstrip("/") for e in eps}) == len(eps)
    assert not any(endpoints.HEX_RE.fullmatch(e.name) for e in eps)
    assert len(endpoints.FILE.read_bytes()) <= endpoints.MAX_FILE


def test_header_says_where_the_entries_come_from():
    head = endpoints.FILE.read_text()[:3000]
    assert "owner's list of 2026-11-29" in head and "not verified" in head


def test_docs_optional_and_still_checked_when_present(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(home))
    (home / "endpoints.yaml").write_text(yaml.safe_dump({"version": 1, "endpoints": [
        {"name": "mine", "base_url": "https://llm.example.net/v1", "api_style": "openai", "auth": "bearer"}]}))
    eps, warns = endpoints.load()
    mine = next(e for e in eps if e.name == "mine")
    assert mine.docs is None and mine.origin == "user" and warns == []
    for bad in ("http://example.net/docs", "not a url", 5):
        doc = {"version": 1, "endpoints": [{"name": "mine", "base_url": "https://x.example/v1", "api_style": "openai",
                                            "auth": "bearer", "docs": bad}]}
        with pytest.raises(endpoints.EndpointFileError):
            endpoints.validate(doc, "t")
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "endpoints", "--json"])
    rows = {x["name"]: x for x in json.loads(r.stdout)}
    assert rows["mine"]["docs"] is None and rows["cortecs"]["docs"] is None
    out = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "endpoints"]).stdout
    # v0.42.0 (fix round m1): the MEASURED cell (`-`: never looked up) follows the 0.41.1 line
    assert re.search(r"^cortecs\s+openai\s+bearer\s+https://api\.cortecs\.ai/v1  -$", out, re.M)


def test_plan_only_credential_origin_for_a_new_name(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-endpoints-0123456789abcdef")

    def no_send(*a, **k):
        raise AssertionError("a request was sent")
    from modellens.detectors import endpoint as ep
    monkeypatch.setattr(ep, "requests_transport", no_send)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "probe", "cortecs", "--model", "m",
                                      "--plan-only", "--json"])
    assert r.exit_code == 0, r.output
    creds = json.loads(r.stdout)["targets"][0]["credentials"]
    assert creds == {"sent": True, "scheme": "https", "host": "api.cortecs.ai", "port": 443, "path_prefix": "/v1",
                     "header": "authorization: bearer"}


def test_berget_added_after_the_list():
    e = next(x for x in shipped_entries() if x.name == "berget")
    assert (e.name, e.base_url, e.api_style, e.auth, e.docs, e.kind) == (
        "berget", "https://api.berget.ai/v1", "openai", "bearer", None, "storefront")
    assert e.base_url not in owner_urls()
