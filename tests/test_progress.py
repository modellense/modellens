# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.15.0: progress output for API commands.
Tests read result.stdout / result.stderr, never result.output (m8)."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, progress as pg
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens
from modellens.testing import FakeAPI

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "golden" / "progress-v0.14.0.json"
URL = "http://127.0.0.1:1/v1"
KEY = "sk-testkey-0123456789abcdefgh"


def norm(text: str) -> str:
    return re.sub(r"\[[0-9a-f]{12}\]", "[ID]", text)


def run_cli(tmp_path, monkeypatch, api, args, tty=False, env=None):
    monkeypatch.setattr(ep, "requests_transport", api)
    monkeypatch.setattr(cli, "_stderr_is_terminal", lambda: tty, raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    if args and args[0] == "probe" and "--intensity" not in args:   # v0.60.0: the 0.14.0 goldens are intensity 0
        args = [*args, "--intensity", "0"]
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), *args], env=env or {})
    return r


def recorded_sequences(tmp_path):
    """What 0.14.0 sends for a probe (guardrails and tokenizer on). The golden's last 9 requests were refine --guardrails
    (0.40.0: refine sends nothing; the probe's part is compared)."""
    api = FakeAPI(served="gpt-4o-2024-08-06")
    lens = ModelLens(tmp_path / "rec.sqlite", tmp_path / "out")
    lens.probe(URL, "gpt-4o-2024-08-06", transport=api)
    lens.close()
    return [[m, u, b] for m, u, b in api.log]


# ---------------------------------------------------------------- 1, m7: nothing changes when not asked for

# ---------------------------------------------------------------- 2: on a terminal

def test_0150_m9_term_dumb_is_not_a_terminal(monkeypatch):
    monkeypatch.setenv("TERM", "dumb")

    class TTY:
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stderr", TTY())
    assert cli._stderr_is_terminal() is False
    monkeypatch.setenv("TERM", "xterm")
    assert cli._stderr_is_terminal() is True


# ---------------------------------------------------------------- 3, M1: -v request lines, no secrets

def test_0150_M1_no_secret_in_request_lines(tmp_path, monkeypatch):
    base = "http://user:pw0123456789@127.0.0.1:1/sk-pathsecret0123456789ab/v1?api-key=QUERYSECRET0123456789"
    api = FakeAPI(served="gpt-4o-2024-08-06")
    r = run_cli(tmp_path, monkeypatch, api, ["probe", base, "--model", "gpt-4o-2024-08-06", "-v", "--no-guardrails"],
                env={"MODELLENS_API_KEY": KEY})
    assert r.exit_code == 2, r.stderr      # v0.43.3: such a URL is refused before any request
    assert api.log == []
    for secret in ("pw0123456789", "pathsecret", "QUERYSECRET", KEY, "authorization", "Bearer"):
        assert secret not in r.stderr and secret not in r.output, secret
    # the original check on `-v` request lines, with a secret left where 0.43.3 still allows one (the path)
    clean = "http://127.0.0.1:1/sk-pathsecret0123456789ab/v1"
    api2 = FakeAPI(served="gpt-4o-2024-08-06")
    r2 = run_cli(tmp_path, monkeypatch, api2, ["probe", clean, "--model", "gpt-4o-2024-08-06", "-v", "--no-guardrails"],
                 env={"MODELLENS_API_KEY": KEY})
    assert r2.exit_code == 0, r2.stderr
    assert api2.log
    reqs = [ln for ln in r2.stderr.splitlines() if re.match(r"  (GET|POST) ", ln)]
    assert reqs
    for ln in reqs:
        for secret in ("pathsecret", KEY, "authorization", "Bearer"):
            assert secret not in ln, (secret, ln)


def test_0150_M1_key_shaped_after_id_is_scrubbed_and_escaped(capsys):
    pages = [["sk-ant-abcdefghijklmnopqrstuvwx"], ["m\x1b[2Jx" + "y" * 300], ["last"]]
    state = {"i": 0}

    def api(method, url, headers, body):
        i = state["i"]
        state["i"] += 1
        return 200, {}, {"data": [{"id": x} for x in pages[i]], "has_more": i < 2, "last_id": pages[i][-1]}
    prog = pg.Progress(level="verbose")
    ep.ChatClient("http://127.0.0.1:1", "m", "anthropic", None, api, progress=prog).list_models()
    err = capsys.readouterr().err
    assert state["i"] == 3 and prog.requests == 3
    assert "abcdefghijklmnop" not in err and "***" in err and "\x1b" not in err
    assert all(len(ln) <= 160 for ln in err.splitlines())


# ---------------------------------------------------------------- 4: -q

def test_0150_4_quiet_and_exclusive(tmp_path, monkeypatch):
    r = run_cli(tmp_path, monkeypatch, FakeAPI(served="gpt-4o-2024-08-06"), ["probe", URL, "-q"], tty=True)
    assert r.exit_code == 0 and r.stderr == ""
    r = run_cli(tmp_path, monkeypatch, FakeAPI(served="gpt-4o-2024-08-06"), ["probe", URL, "-q", "-v"])
    assert r.exit_code == 2 and "--verbose" in r.stderr and "--quiet" in r.stderr


# ---------------------------------------------------------------- 5, M2: counts

def _sibling(name):
    import importlib.util
    import sys
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "tests" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _temp_api(style, reject=None):
    return _sibling("test_sampling_control").TempAPI(style=style, reject=reject, served="claude-haiku-5-5")


# ---------------------------------------------------------------- 6: refine

def test_0150_6_refine_of_an_endpoint_prints_no_progress(tmp_path, monkeypatch):
    """Owner (2026-11-29): refine only corrects, locally: no request, so no progress lines on a terminal either."""
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p, _ = lens.probe(URL, "gpt-4o-2024-08-06", transport=FakeAPI(served="gpt-4o-2024-08-06"), guardrails=False)
    lens.close()
    api = FakeAPI(served="gpt-4o-2024-08-06")
    r = run_cli(tmp_path, monkeypatch, api, ["refine", p.id, "--set", "identity.version=9"], tty=True)
    assert r.exit_code == 0 and r.stderr == "", r.stderr
    assert api.log == []


def test_0150_6_refine_of_a_file_profile_prints_nothing(tmp_path, monkeypatch):
    from modellens.testing import make_model
    d, _ = make_model(tmp_path / "m", name="tiny")
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = lens.scan(str(d))[0]
    lens.close()
    r = run_cli(tmp_path, monkeypatch, FakeAPI(), ["refine", p.id], tty=True)
    assert r.exit_code == 0 and r.stderr == ""


# ---------------------------------------------------------------- 7: library callers

def test_0150_7_library_and_rest_print_nothing(tmp_path, capsys):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    lens.probe(URL, "gpt-4o-2024-08-06", transport=FakeAPI(served="gpt-4o-2024-08-06"))
    lens.close()
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""


# ---------------------------------------------------------------- 8, m5, m6: errors

def test_0150_8_transport_error_is_reported_and_raised(tmp_path, monkeypatch):
    calls = {"n": 0}

    def api(method, url, headers, body):
        calls["n"] += 1
        if calls["n"] == 4:
            raise ConnectionError("reset")
        return FakeAPI(served="gpt-4o-2024-08-06")(method, url, headers, body)
    r = run_cli(tmp_path, monkeypatch, api, ["probe", URL, "--model", "gpt-4o-2024-08-06", "-v"])
    assert r.exit_code != 0
    assert "ConnectionError" in r.stderr and "probe: stopped after 4 HTTP requests" in r.stderr


def test_0150_m5_broken_stream_turns_progress_off():
    class Broken:
        def write(self, s):
            raise BrokenPipeError

        def flush(self):
            raise BrokenPipeError
    prog = pg.Progress(Broken(), level="verbose")
    prog.stage("x")
    prog.request("GET", "/models", 200, 1.0)
    assert prog.level == "quiet" and prog.requests == 1


def test_0150_m6_keyboard_interrupt_passes_through(capsys):
    def api(method, url, headers, body):
        raise KeyboardInterrupt
    prog = pg.Progress(level="verbose")
    with pytest.raises(KeyboardInterrupt):
        ep.ChatClient(URL, "m", "openai", None, api, progress=prog).chat("hi")


@pytest.mark.parametrize("usage", [{"prompt_tokens": True}, {"prompt_tokens": 1.5}, {"prompt_tokens": -3},
                                   {"prompt_tokens": "\x1b[31m9"}, {"prompt_tokens": 10 ** 30}])
def test_0150_m10_adversarial_usage_is_not_printed(capsys, usage):
    def api(method, url, headers, body):
        return 200, {}, {"choices": [{"message": {"content": "x"}}], "usage": usage}
    ep.ChatClient(URL, "m", "openai", None, api, progress=pg.Progress(level="verbose")).chat("hi")
    err = capsys.readouterr().err
    assert "in=" not in err and "\x1b" not in err and "True" not in err


# ---------------------------------------------------------------- 9, 10: shell and help

def test_0150_9_shell_runs_the_same_lines(tmp_path, monkeypatch):
    import io
    from modellens import shell as sh
    monkeypatch.setattr(ep, "requests_transport", FakeAPI(served="gpt-4o-2024-08-06"))
    monkeypatch.setenv("MODELLENS_HISTORY", "")
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    s = sh.Shell(lens, out=io.StringIO(), err=io.StringIO())
    assert s.execute(f"probe {URL} --model gpt-4o-2024-08-06 --no-guardrails -v") == 0
    assert "  GET /models 200" in s.err.getvalue()
    names = [x for x, _ in sh.completions(s, "probe x --v")]
    assert any(n.startswith("--verbose") for n in names)
    lens.close()


# ---------------------------------------------------------------- fixes (F1-F6, F8)

def test_0150_F2_no_stderr_at_all_is_quiet(monkeypatch):
    monkeypatch.setattr("sys.stderr", None)
    prog = pg.Progress(None, level="verbose")
    prog.plan("x")
    prog.request("GET", "/models", 200, 1.0)
    assert prog.level == "quiet" and prog.requests == 1


def test_0150_F3_no_stopped_line_without_requests(tmp_path, monkeypatch):
    r = run_cli(tmp_path, monkeypatch, FakeAPI(), ["refine", "nope"], tty=True)
    assert r.exit_code != 0 and "stopped after" not in r.stderr


def test_0150_F8_stopped_line_at_the_normal_level(tmp_path, monkeypatch):
    def api(method, url, headers, body):
        if method == "GET":
            return 200, {}, {"data": [{"id": "m"}]}
        return 500, {}, {"error": {"message": "down"}}
    r = run_cli(tmp_path, monkeypatch, api, ["probe", URL, "--model", "m"], tty=True)
    assert r.exit_code != 0 and "probe: stopped after 2 HTTP requests" in r.stderr


def test_0150_F6_anthropic_in_counts_cache_tokens(capsys):
    def api(method, url, headers, body):
        return 200, {}, {"content": [{"type": "text", "text": "x"}], "stop_reason": "end_turn",
                         "usage": {"input_tokens": 5, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 2,
                                   "output_tokens": 1}}
    ep.ChatClient("http://127.0.0.1:1", "m", "anthropic", None, api, progress=pg.Progress(level="verbose")).chat("hi")
    assert "in=37 out=1" in capsys.readouterr().err


def test_0150_F8_version_flag_is_not_verbose():
    r = CliRunner().invoke(cli.main, ["-V"])
    assert r.exit_code == 0 and "modellens" in r.stdout
