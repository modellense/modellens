# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""`mll gui [--port N] [--open]`: the plugin loads through its entry point (api 2); refused in the shell; a port in
use is a one-line error (exit 1); a real start prints the URL and the O3 warning, serves the page, and Ctrl-C (SIGINT)
stops it with exit 130."""
import os
import signal
import socket
import subprocess
import sys

import pytest
from click.testing import CliRunner


def test_plugin_metadata():
    import mll_gui
    assert mll_gui.__version__ == mll_gui.plugin.version and mll_gui.PLUGIN_API == 2
    assert mll_gui.plugin.name == "gui" and mll_gui.plugin.api == 2
    assert [c.name for c in mll_gui.plugin.commands()] == ["gui"]


def test_loaded_and_listed_in_help(tmp_path):
    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "--help"])
    assert r.exit_code == 0
    import mll_gui
    assert f"mll-gui {mll_gui.__version__}" in r.output and "gui" in r.output


def test_gui_help(tmp_path):
    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "gui", "--help"])
    assert r.exit_code == 0 and "--port" in r.output and "--open" in r.output and "--host" not in r.output


def test_refused_in_the_shell(tmp_path):
    from modellens import cli
    tok = cli.IN_SHELL.set(True)
    try:
        r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "x.db"), "gui"])
    finally:
        cli.IN_SHELL.reset(tok)
    assert r.exit_code == 2 and "`gui` is not available inside the shell" in r.output


def test_port_in_use(tmp_path):
    from modellens.cli import main
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    try:
        r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "gui", "--port", str(port)])
    finally:
        s.close()
    assert r.exit_code == 1
    lines = [ln for ln in r.output.splitlines() if ln.strip()]
    assert lines == [f"Error: port {port} on 127.0.0.1 is in use"]


def test_port_range(tmp_path):
    from modellens.cli import main
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "gui", "--port", "70000"])
    assert r.exit_code == 2


def _env(tmp_path):
    env = {k: v for k, v in os.environ.items() if k not in ("MODELLENS_DB", "MODELLENS_API_KEY")}
    env["MODELLENS_HOME"] = str(tmp_path / "home")
    env["MODELLENS_DB"] = str(tmp_path / "cat.db")
    return env


def test_real_start_serves_and_sigint_exits_130(tmp_path):
    import gfix
    p = subprocess.Popen([sys.executable, "-c", "from modellens.cli import main; main()", "gui"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True,
                         env=_env(tmp_path), cwd=str(tmp_path))
    try:
        first = p.stdout.readline().strip()
        warn = [p.stdout.readline().rstrip("\n") for _ in range(5)]
        assert first.startswith("mll gui: http://127.0.0.1:") and first.endswith("/ (Ctrl-C stops it)")
        port = int(first.split("127.0.0.1:")[1].split("/")[0])
        # a heading and one risk per line; no colour on a pipe
        assert warn == ["WARNING: single-user machine only",
                        f"  While it runs, any local process that can reach 127.0.0.1:{port}",
                        "  can use this GUI and the API keys in its environment.",
                        "  While a chat session is open, a process that obtains its id",
                        "  can send prompts with those keys until the session ends."]
        c = gfix.Client(port)
        st, hs, body = c.get("/")
        assert st == 200 and b"/core.js" in body
        st, d = c.jget("/api/start")
        assert st == 200 and d["key_set"] is False and "Dependencies" in d["doctor"]
        p.send_signal(signal.SIGINT)
        out, err = p.communicate(timeout=30)
        assert p.returncode == 130
        assert "Traceback" not in err
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate(timeout=10)


def test_open_calls_webbrowser(monkeypatch, lens):
    from mll_gui import server
    opened = []
    monkeypatch.setattr(server.webbrowser, "open", lambda url: opened.append(url))
    stop = server.Stopper()
    stop.request()                                   # stop at once: run() returns after the start-up lines
    lines = []
    code = server.run(lens, 0, True, out=lines.append, stopper=stop)
    assert code == 130
    assert opened == [lines[0].split(" ")[2]] and opened[0].startswith("http://127.0.0.1:")
