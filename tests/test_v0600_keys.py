# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.60.0: keys from environment variables, each bound to origins; `mll keys`."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import keys
from modellens.secrets import scrub

GENERIC = "sk-v0600-generic-0123456789abcdef"
ANT = "sk-ant-api03-" + "b" * 40
OAI = "sk-proj-" + "c" * 40


@pytest.fixture(autouse=True)
def clean_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    for v in [keys.ENV] + [v for v, _ in keys.VARS]:
        monkeypatch.delenv(v, raising=False)


def test_every_var_names_shipped_endpoints():
    from modellens import endpoints
    names = {e.name for e in endpoints.load(user=False)[0]}
    for var, eps in keys.VARS:
        assert eps and set(eps) <= names, var
        assert keys.var_origins(var), var


def test_vendor_var_only_to_its_own_origins(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", OAI)
    p = keys.pick("https://api.openai.com/v1", explicit=False)
    assert p is not None and p.key == OAI and p.var == "OPENAI_API_KEY" and p.rule == "vendor"
    for url in ("https://api.anthropic.com/v1", "https://openrouter.ai/api/v1", "http://127.0.0.1:9/v1",
                "https://api.openai.com.evil.example/v1", "http://api.openai.com/v1", "https://api.openai.com:8443/v1"):
        assert keys.pick(url, explicit=True) is None, url


def test_env_key_rules(monkeypatch):
    monkeypatch.setenv(keys.ENV, GENERIC)
    assert keys.pick("https://x.example.com/v1", explicit=False) is None           # not bound
    p = keys.pick("https://x.example.com/v1", explicit=True)                       # rule 4: the typed target
    assert p.key == GENERIC and p.rule == "explicit"
    assert keys.pick("https://x.example.com/v1", run_bound={"https://x.example.com:443"}).rule == "run"
    keys.bind("x.example.com")
    assert keys.pick("https://x.example.com/v1/").rule == "bound"
    assert keys.pick("https://y.example.com/v1") is None
    keys.unbind("https://x.example.com:443/anything")
    assert keys.pick("https://x.example.com/v1") is None


def test_shaped_env_key_never_to_a_foreign_typed_host(monkeypatch):
    monkeypatch.setenv(keys.ENV, ANT)
    assert keys.pick("https://x.example.com/v1", explicit=True) is None
    assert keys.pick("https://api.anthropic.com/v1").rule == "shape"
    assert "anthropic" in keys.why_not("https://x.example.com/v1") and ANT not in keys.why_not("https://x.example.com")
    keys.bind("https://x.example.com")                                             # the owner's own decision wins
    assert keys.pick("https://x.example.com/v1").key == ANT


def test_vendor_var_wins_over_env_on_its_origin(monkeypatch):
    monkeypatch.setenv(keys.ENV, GENERIC)
    monkeypatch.setenv("ANTHROPIC_API_KEY", ANT)
    assert keys.pick("https://api.anthropic.com/v1", explicit=True).var == "ANTHROPIC_API_KEY"


def test_bindings_file_origins_only_0600_and_no_symlink(tmp_path, monkeypatch):
    monkeypatch.setenv(keys.ENV, GENERIC)
    keys.bind("https://h.example.com:8443/v1")
    p = keys.path()
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    raw = p.read_bytes()
    assert GENERIC.encode() not in raw and json.loads(raw)["bound"] == ["https://h.example.com:8443"]
    p.unlink()
    os.symlink(tmp_path / "elsewhere.json", p)
    with pytest.raises(ValueError):
        keys.bind("h2.example.com")
    assert keys.bound() == []
    for bad in ("", "a b", "ftp://h", "https://u:p@h", "https://h/?q=1"):
        with pytest.raises(ValueError):
            keys.bind(bad)


def test_ladder_turns_the_env_fallback_off(monkeypatch):
    monkeypatch.setenv(keys.ENV, GENERIC)
    assert keys.env_key() == GENERIC
    with keys.ladder():
        assert keys.env_key() is None
    assert keys.env_key() == GENERIC


def test_scrub_masks_every_set_key_variable(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_" + "d" * 40)
    odd = "Mistral" + "KeyWithoutShape" + "-test-value"     # made up; split so push scanners skip it
    monkeypatch.setenv("MISTRAL_API_KEY", odd)
    out = scrub("a gsk_" + "d" * 40 + " b " + odd + " c")
    assert "dddd" not in out and "Mistral" not in out


def test_mll_keys_lists_and_never_prints_a_value(monkeypatch):
    from modellens.cli import main
    monkeypatch.setenv(keys.ENV, GENERIC)
    monkeypatch.setenv("OPENAI_API_KEY", OAI)
    r = CliRunner().invoke(main, ["--db", str(keys.path(create=True).parent / "db.sqlite"), "keys", "bind", "b.example.com"])
    assert r.exit_code == 0, r.output
    for args in (["keys"], ["keys", "--json"], ["key", "list", "--json"]):
        r = CliRunner().invoke(main, ["--db", str(keys.path(create=True).parent / "db.sqlite"), *args])
        assert r.exit_code == 0, r.output
        assert GENERIC not in r.output and OAI not in r.output
    doc = json.loads(r.output)
    row = next(x for x in doc["vars"] if x["var"] == "OPENAI_API_KEY")
    assert row["set"] is True and row["origins"] == ["https://api.openai.com:443"]
    assert doc["modellens_api_key"]["bound"] == ["https://b.example.com:443"]


@pytest.mark.parametrize("source,tier", [("keyless:GET /models", "0 anonymous"), ("catalogue:paths:none", "0 anonymous"),
                                         ("keyless:chat", "1 chat check"), ("keyless:sig:x", "1 chat check"),
                                         ("endpoint:response.model", "2 full probe"), ("user", "correction"),
                                         ("aimap:scan", "imported")])
def test_tier_of(source, tier):
    assert keys.tier_of(source) == tier


# ----------------------------------------------------------------: no new env read of the key
ENV_READS = {          # file: reads of MODELLENS_API_KEY by name; each is a scrub list, a note or `keys` itself
    "modellens/api.py": 1, "modellens/chat.py": 2, "modellens/chatcheck.py": 3, "modellens/cli.py": 10,
    "modellens/detectors/endpoint.py": 1, "modellens/drift.py": 2, "modellens/hostinfo/rdap.py": 1,
    "modellens/probeall.py": 1, "modellens/service.py": 6, "modellens/special.py": 1,
}


def test_b2_no_new_env_read_of_the_key():
    """A key may reach a request only through `keys.pick`/`keys.env_key`. Every other read of the
    variable is pinned here; a new one fails until it is reviewed (scrub lists and notes only)."""
    import re
    root = Path(__file__).resolve().parent.parent
    pat = re.compile(r'(?:environ\.get\(|environ\[|getenv\()\s*"MODELLENS_API_KEY"')
    found = {}
    for f in sorted((root / "modellens").rglob("*.py")):
        if f.name == "keys.py":
            continue
        n = len(pat.findall(f.read_text(encoding="utf-8")))
        if n:
            found[str(f.relative_to(root))] = n
    assert found == ENV_READS
