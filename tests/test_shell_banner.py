# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.24.1: the shell banner appears only in the interactive shell on a real terminal (a pty, not a mock)."""
import fcntl
import os
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path

import re

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "assets" / "brand"
GREETING = b"ModelLens shell: `help` lists commands"
WIDE_ROW = b"identify AI models from weights or live chat APIs"
STANDARD_ROW = b"M o d e L L e n s"
NARROW_ROW = b"(o)\\ ModeLLens"
SGR = re.compile(rb"\x1b\[[0-9;]*m")   # colour codes (prompt_toolkit's own mode switches are not ours)


def _clean_env(tmp_path, extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("MODELLENS_DB", "COLUMNS", "LINES", "NO_COLOR", "COLORTERM", "MODELLENS_NO_SHELL",
                        "MODELLENS_NO_BANNER")}
    env.update({"MODELLENS_PLUGINS": "none", "MODELLENS_HOME": str(tmp_path / "home"),
                "MODELLENS_DB": str(tmp_path / "t.db"), "TERM": "xterm-256color", "PROMPT_TOOLKIT_NO_CPR": "1",
                "MODELLENS_HISTORY": str(tmp_path / "hist")})
    env.update(extra)
    return env


def run_pty(tmp_path, cols, extra=None, argv=("-m", "modellens.cli")):
    """Start mll on a pty sized cols x 24; read until the greeting, then send Ctrl-D; return what came out before
    the greeting (the part that is ours, before prompt_toolkit draws anything)."""
    import pty
    env = _clean_env(tmp_path, extra or {})
    pid, fd = pty.fork()
    if pid == 0:
        try:
            fcntl.ioctl(0, termios.TIOCSWINSZ, struct.pack("HHHH", 24, cols, 0, 0))
            os.chdir(tmp_path)
            os.execve(sys.executable, [sys.executable, *argv], env)
        finally:
            os._exit(127)
    buf, sent = b"", False
    deadline = time.time() + 30
    while time.time() < deadline:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
        if not sent and GREETING in buf:
            os.write(fd, b"\x04")
            sent = True
    os.waitpid(pid, 0)
    os.close(fd)
    assert GREETING in buf, buf[-400:]
    return buf.split(GREETING)[0]


@pytest.mark.parametrize("cols,row", [(120, WIDE_ROW), (94, WIDE_ROW), (93, STANDARD_ROW), (80, STANDARD_ROW),
                                      (60, STANDARD_ROW), (59, NARROW_ROW), (50, NARROW_ROW)])
def test_banner_tier_on_a_pty(tmp_path, cols, row):
    head = run_pty(tmp_path, cols, {"NO_COLOR": "1"})
    assert row in head
    assert SGR.search(head) is None
    # the pty turns \n into \r\n; the plain banner is exactly the asset file
    tier = {WIDE_ROW: "wide", STANDARD_ROW: "standard", NARROW_ROW: "narrow"}[row]
    want = (ASSETS / f"mll-banner-{tier}.txt").read_bytes().replace(b"\n", b"\r\n")
    assert want in head


def test_banner_coloured_on_a_tty(tmp_path):
    head = run_pty(tmp_path, 120)
    assert b"\x1b[38;5;215m" in head
    head = run_pty(tmp_path, 120, {"COLORTERM": "truecolor"})
    assert b"\x1b[38;2;242;165;65m" in head


def test_opt_out(tmp_path):
    head = run_pty(tmp_path, 120, {"MODELLENS_NO_BANNER": "1"})
    assert WIDE_ROW not in head and b"ModeLLens" not in head and SGR.search(head) is None


@pytest.mark.parametrize("off", [{"MODELLENS_NO_SHELL": "1"}, {"TERM": "dumb"}])
def test_no_banner_without_the_shell(tmp_path, off):
    import pty
    env = _clean_env(tmp_path, off)
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.chdir(tmp_path)
            os.execve(sys.executable, [sys.executable, "-m", "modellens.cli"], env)
        finally:
            os._exit(127)
    buf = b""
    while True:
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    os.waitpid(pid, 0)
    os.close(fd)
    assert b"Usage:" in buf and b"ModeLLens" not in buf and b"identify AI models" not in buf


def _run(tmp_path, args, stdin=b""):
    return subprocess.run([sys.executable, "-m", "modellens.cli", *args], input=stdin, capture_output=True,
                          env=_clean_env(tmp_path, {}), cwd=tmp_path, timeout=60)


@pytest.mark.parametrize("case", ["resource", "piped", "list"])
def test_no_banner_when_not_interactive(tmp_path, case):
    if case == "resource":
        f = tmp_path / "x.mll"
        f.write_text("help\n")
        r = _run(tmp_path, ["shell", "-r", str(f)])
    elif case == "piped":
        r = _run(tmp_path, [], stdin=b"help\n")
    else:
        r = _run(tmp_path, ["list"])
    both = r.stdout + r.stderr
    assert b"ModeLLens" not in both and b"identify AI models" not in both and b"\x1b" not in both


# ---------------------------------------------------------------- work review R1/R2 (in-process)
def test_r1_closed_stderr_does_not_stop_the_shell(monkeypatch):
    from modellens import shell as sh
    monkeypatch.setattr(sys, "stderr", None)          # `mll 2>&-`: Python sets sys.stderr to None
    monkeypatch.delenv("MODELLENS_NO_BANNER", raising=False)
    sh.print_banner(None)                             # no AttributeError
    sh.print_banner(sys.stderr)


def test_r2_banner_goes_to_the_shells_own_err_stream(monkeypatch, tmp_path):
    import io
    from modellens import shell as sh
    from modellens.service import ModelLens
    monkeypatch.delenv("MODELLENS_NO_BANNER", raising=False)
    monkeypatch.setenv("MODELLENS_HISTORY", "")
    monkeypatch.setattr(sh, "shell_wanted", lambda: True)
    monkeypatch.setattr(sh.shutil if hasattr(sh, "shutil") else __import__("shutil"), "get_terminal_size",
                        lambda fallback=(80, 24): os.terminal_size((80, 24)))
    lens = ModelLens(str(tmp_path / "t.db"), str(tmp_path / "out"))
    out, err = io.StringIO(), io.StringIO()
    s = sh.Shell(lens, out=out, err=err)
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    s.loop(backend="input")
    lens.close()
    text = err.getvalue()
    standard = (ASSETS / "mll-banner-standard.txt").read_text()
    assert text.startswith(standard)                  # the banner first, plain (a StringIO is not a terminal)
    assert "ModelLens shell: `help` lists commands" in text
    assert "M o d e L L e n s" not in out.getvalue()
