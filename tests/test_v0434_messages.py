# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.4 AT3-AT6 core parts (plan, review M2, minors 2/3/6, re-check a/b): host and
port refusals with their own sentence, `version: true` is not a version, request nouns, probe's plan line names the
retry stage, and shell histories hold no URL query or fragment. Offline: FakeAPI only."""
from __future__ import annotations

import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, endpoints, listing_paths as lp, service_probes as sp, shell, watchlist
from modellens.detectors import endpoint as ep
from modellens.service import parse_targets
from modellens.testing import FakeAPI

KEY = "sk-test-v0434-0123456789abcdefghij"
M = "gpt-4o-2024-08-06"
BAD_V6 = "http://[::1:8080/v1"
PORT0 = "http://127.0.0.1:0/v1"
OK_ZONE = "http://[fe80::1%25en0]:8080/v1"
OK_MAPPED = "http://[::ffff:127.0.0.1]:8080/v1"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    monkeypatch.delenv("MODELLENS_HISTORY", raising=False)
    return h


def cli_run(tmp_path, monkeypatch, args, api=None):
    api = api or FakeAPI(served=M)
    monkeypatch.setattr(ep, "requests_transport", api)
    return CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args]), api


# ================================================================ AT3 (B3): host and port

@pytest.mark.parametrize("url, what", [(BAD_V6, "bad IPv6 address"), ("http://[::1/v1", "bad IPv6 address"),
                                       ("http://[1.2.3.4]/v1", "bad IPv6 address"),
                                       (PORT0, "port must be 1–65535"), ("http://h.example:99999/v1",
                                                                         "port must be 1–65535")])
def test_at3_helper_parts_and_own_sentence(url, what):
    assert ep.url_credential_problem(url) == what
    with pytest.raises(ep.CredentialURLError) as ei:
        ep.check_url(url)
    msg = str(ei.value)
    assert msg == f"the URL's host or port is not valid ({what})"
    assert "MODELLENS_API_KEY" not in msg and "credential" not in msg and "127.0.0.1" not in msg


def test_at3_credential_part_wins_over_host_port():
    assert ep.url_credential_problem("http://u@[::1:8/v1") == "user info"
    assert "MODELLENS_API_KEY" in ep.url_problem_text("user info")


@pytest.mark.parametrize("ok", [OK_ZONE, OK_MAPPED, "http://[::1]:8080/v1", "https://h.example:65535/v1", "[::1"])
def test_at3_accepted(ok):
    assert ep.url_credential_problem(ok) is None


@pytest.mark.parametrize("url, word", [(BAD_V6, "bad IPv6 address"), (PORT0, "port must be 1–65535")])
def test_at3_positional_and_targets_exit_2_before_any_request(tmp_path, monkeypatch, home, url, word):
    r, api = cli_run(tmp_path, monkeypatch, ["probe", url, "--model", M])
    assert r.exit_code == 2 and word in r.output and "MODELLENS_API_KEY" not in r.output, r.output
    assert api.log == []
    f = tmp_path / "t.txt"
    f.write_text(f"http://127.0.0.1:1/v1 {M}\n{url} {M}\n")
    r, api = cli_run(tmp_path, monkeypatch, ["probe", "--targets", str(f)])
    assert r.exit_code == 2 and "line 2" in r.output and word in r.output, r.output
    assert "credential" not in r.output and api.log == []
    with pytest.raises(ep.CredentialURLError, match="line 1: the URL's host or port"):
        parse_targets(f"{url} m\n".encode(), 256, 65536)


def test_at3_accepted_urls_reach_the_endpoint(tmp_path, monkeypatch, home):
    for i, url in enumerate((OK_ZONE, OK_MAPPED)):
        r, api = cli_run(tmp_path, monkeypatch, ["probe", url, "--model", M, "--no-guardrails"])
        assert r.exit_code == 0, r.output
        assert api.log


# ================================================================ AT4 (B4): a bool is not a version

def test_at4_overlay_version_true_is_one_warning_shipped_only(home):
    shipped = [p.path for p in sp.load().listing_paths]
    (home / "listing_paths.yaml").write_text("version: true\nlisting_paths:\n  - {id: mine, path: /catalog}\n")
    paths, warns = lp.load()
    assert [p.path for p in paths] == shipped and len(warns) == 1 and "overlay ignored" in warns[0]


def test_at4_shipped_readers_refuse_a_bool_version():
    doc = yaml.safe_load(sp.FILE.read_text())
    doc["version"] = True
    with pytest.raises(sp.SignatureFileError):
        sp.validate(doc)
    with pytest.raises(endpoints.EndpointFileError):
        endpoints.validate({"version": True, "endpoints": []}, "test")
    with pytest.raises(Exception):
        watchlist.validate({"version": True}, "test")


# ================================================================ AT5 (B5, B6): nouns and the retry stage

def test_at5_one_request_singular():
    assert ep.keyless_plan_text(1) == "probe: at least 1 HTTP request (keyless 1)"
    assert ep.keyless_plan_text(3).startswith("probe: at least 3 HTTP requests ")


def test_at5_probe_plan_line_names_retry_after_in_every_builder(tmp_path, monkeypatch, home):
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: True, raising=False)
    r, _ = cli_run(tmp_path, monkeypatch, ["probe", "http://127.0.0.1:1/v1", "--model", M])
    first = r.stderr.splitlines()[0]
    assert ", retry after 0-4;" in first and first.index("guardrails 9") < first.index("retry after")
    assert not any("] retry after" in ln for ln in r.stderr.splitlines())          # no step line of its own
    f = tmp_path / "t.txt"
    f.write_text(f"http://127.0.0.1:1/v1 {M}\n")
    r, _ = cli_run(tmp_path, monkeypatch, ["probe", "--targets", str(f)])
    assert any("retry after 0-4" in ln for ln in r.stderr.splitlines()), r.stderr
    # media stays last, after the retry stage (as probe_stages plans it)
    exp = ep.probe_expected(sp.load(), "openai", True, 0, 1, False, ("image-in",))
    assert list(exp)[-2:] == [ep.RETRY_STAGE, "media"]


# ================================================================ AT6 (B7): shell history

class Out:
    def __init__(self):
        self.text = ""

    def write(self, s):
        self.text += s

    def flush(self):
        pass


def _shell(tmp_path, home):
    from modellens.service import ModelLens
    lens = ModelLens(tmp_path / "sh.sqlite", tmp_path / "out")
    sh = shell.Shell(lens, out=Out(), err=Out())
    return sh, lens


@pytest.mark.parametrize("line, kept", [
    ("probe https://h.example/v1?api-key=SECRET#frag --model m", "probe https://h.example/v1?…#… --model m"),
    ("probe 'https://h.example/v1?x=SECRET' --model m", "probe 'https://h.example/v1?…' --model m"),
    ("probe openrouter?x /p#q", "probe openrouter?x /p#q"),
    # a quoted URL whose query holds a space is cut at its closing quote, not the space
    ('probe "https://h.example/v1?api_key=a SECRET" --model m', 'probe "https://h.example/v1?…" --model m'),
])
def test_at6_history_file_written_stripped(tmp_path, home, line, kept):
    sh, lens = _shell(tmp_path, home)
    try:
        sh.record(line)
        text = (home / "history").read_text()
        assert "SECRET" not in text and "frag" not in text
        assert f"+{kept}\n" in text
        assert sh.history_lines[-1] == kept
    finally:
        lens.close()


@pytest.mark.parametrize("line", ["probe https://h.example/v1?x=1 --api-key sk-abcdefghijklmnopqrstuvwx",
                                  "probe 'https://h.example/v1?x=SECRET --model m"])
def test_at6_other_secret_or_unbalanced_quote_still_dropped_and_shown_stripped(tmp_path, home, line):
    sh, lens = _shell(tmp_path, home)
    try:
        sh.record(line)
        path = home / "history"
        assert not path.exists() or "h.example" not in path.read_text()
        assert "SECRET" not in sh.history_lines[-1] and "x=1" not in sh.history_lines[-1]
    finally:
        lens.close()


def test_at6_bang_line_shown_stripped(tmp_path, home):
    sh, lens = _shell(tmp_path, home)
    try:
        sh.record("!curl https://h.example/v1?k=SECRET#f")
        assert sh.history_lines[-1] == "!curl https://h.example/v1?…#…"
    finally:
        lens.close()
