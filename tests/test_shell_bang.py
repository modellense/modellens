# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.14.0 part B: `!<command>` in the interactive shell (plan v0.14.0 §B, tests 6-14, revisions R2, R4-R9, R16, R17).
Harmless commands only: echo, true/false, date, pwd, sleep, tr, head, yes, kill of the child's own shell."""
import io
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import plugins, shell as sh
from modellens.cli import main
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def s(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HISTORY", str(tmp_path / "hist" / "history"))
    monkeypatch.setenv("SHELL", "/bin/sh")                     # review R8: never the developer's zsh start files
    lens = ModelLens(tmp_path / "t.db", tmp_path / "out")
    shell = sh.Shell(lens, group=main, out=io.StringIO(), err=io.StringIO())
    yield shell
    lens.close()


def run(shell, line):
    for st in (shell.out, shell.err):
        st.seek(0), st.truncate()
    code = shell.execute(line)
    return code, shell.out.getvalue(), shell.err.getvalue()


# ---------------------------------------------------------------- 6: running, exit status, parsing
def test_0140_6_echo_and_statuses(s):
    assert run(s, "!echo hi") == (0, "hi\n", "")
    code, o, e = run(s, "!false")
    assert code == 1 and "exit status 1" in e
    assert run(s, "!exit 3")[0] == 3
    code, o, e = run(s, "!kill -TERM $$")
    assert code == 143 and "terminated by signal SIGTERM" in e
    assert run(s, "  !echo spaced")[1] == "spaced\n"


@pytest.mark.parametrize("line", ["!", "!   "])
def test_0140_6_bare_bang_prints_usage(s, line):
    code, o, e = run(s, line)
    assert code == 2 and "usage: !<command>" in e


def test_0140_6_line_goes_to_the_os_shell_unchanged(s):
    assert run(s, "!echo \"it's\"")[1] == "it's\n"
    assert run(s, "!echo a | tr a b")[1] == "b\n"
    assert run(s, "!echo 'a  b'   # comment")[1] == "a  b\n"
    code, o, e = run(s, '!echo "x')                     # the OS shell's own error, the mll shell stays
    assert code != 0 and not s.done
    assert run(s, "!yes | head -1")[1] == "y\n"           # R17: a pipeline whose writer is killed returns


def test_0140_6_streams_arrive_on_out_and_err(s):
    code, o, e = run(s, "!echo out; echo err 1>&2; printf 'ünï\\n'")
    assert "out" in o and "ünï" in o and "err" in e


def test_0140_R9_unrunnable_line_is_127(s):
    code, o, e = run(s, "!echo a\x00b")
    assert code == 127 and e.strip()


# ---------------------------------------------------------------- 7: nothing persists
def test_0140_7_cd_and_export_do_not_persist(s):
    cwd, env = os.getcwd(), dict(os.environ)
    run(s, "!cd /")
    assert run(s, "!pwd")[1].strip() == os.path.realpath(cwd) or run(s, "!pwd")[1].strip() == cwd
    run(s, "!export X_0140=1")
    assert run(s, "!echo ${X_0140:-unset}")[1] == "unset\n"
    assert os.getcwd() == cwd and dict(os.environ) == env


# ---------------------------------------------------------------- 8: which shell
@pytest.mark.parametrize("value", [None, "sh", "/nonexistent/sh", "", str(ROOT)])
def test_0140_8_fallback_to_bin_sh(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("SHELL", raising=False)
    else:
        monkeypatch.setenv("SHELL", value)
    assert sh.os_shell() == "/bin/sh"


def test_0140_8_shell_from_environment(monkeypatch):
    monkeypatch.setenv("SHELL", "/bin/sh")
    assert sh.os_shell() == "/bin/sh"


# ---------------------------------------------------------------- 9: resource files
def test_0140_9_resource_file_stops_at_a_failing_bang(s, tmp_path):
    f = tmp_path / "r.mll"
    f.write_text("!echo a\n!false\n!echo b\n")
    assert s.run_file(str(f)) == 1
    assert "a\n" in s.out.getvalue() and "b\n" not in s.out.getvalue()


def test_0140_9_bang_lines_are_not_pre_parsed(s, tmp_path):
    f = tmp_path / "r.mll"
    f.write_text('!echo first\n!echo "x\nlist\n')
    code = s.run_file(str(f))
    assert code != 0 and "first" in s.out.getvalue() and "nothing was run" not in s.err.getvalue()


def test_0140_9_cli_resource_file_keeps_order_when_inherited(tmp_path):
    f = tmp_path / "r.mll"
    f.write_text("!echo AAA\nlist\n!echo BBB\n")
    env = {**os.environ, "SHELL": "/bin/sh", "MODELLENS_HISTORY": "", "MODELLENS_DB": str(tmp_path / "x.db")}
    env.pop("MODELLENS_API_KEY", None)
    r = subprocess.run([sys.executable, "-m", "modellens.cli", "--db", str(tmp_path / "x.db"), "shell", "-r", str(f)],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.index("AAA") < r.stdout.index("BBB")


# ---------------------------------------------------------------- 10: history (R2, R16)
def test_0140_10_bang_lines_never_reach_the_history_file(s):
    lines = ['!curl -H "x-api-key: sk-abcdefghijklmnopqrstuv" https://x', "!export MODELLENS_API_KEY=sk-abcdefghijklmnopq",
             "!curl -u alice:hunter2 https://x", "!date", "list"]
    for ln in lines:
        s.record(ln)
    text = Path(os.environ["MODELLENS_HISTORY"]).read_text()
    assert "list" in text and "!" not in text and "hunter2" not in text and "sk-" not in text
    code, o, _ = run(s, "history")
    assert "sk-abc" not in o and "!date" in o
    red = [ln for ln in o.splitlines() if "x-api-key" in ln][0]
    assert red.split(None, 1)[1].startswith("!curl") and "***" in red      # R16: the ! stays outside quotes


# ---------------------------------------------------------------- 11: completion, plugins, verbs, help
def test_0140_11_completion_after_bang_gives_paths(s, tmp_path, monkeypatch):
    got = [x for x, _ in sh.completions(s, "!ls /us")]
    assert any(x.startswith("/usr") for x in got)
    (tmp_path / "script_0140.sh").write_text("true\n")
    monkeypatch.chdir(tmp_path)
    assert any("script_0140.sh" in x for x, _ in sh.completions(s, "!./scr"))
    assert any(x.startswith("!") for x, _ in sh.completions(s, "!"))   # the verb itself completes


def test_0140_11_plugin_bang_command_refused(monkeypatch):
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.bang")
    plugins._STATE["key"] = None
    found = plugins.discover(use_entry_points=False)
    from modellens.cli import FriendlyGroup
    g = FriendlyGroup(name="mll", commands=dict(main.commands))
    plugins.install_cli(g, found)
    assert "!run" not in g.commands
    assert any(i.get("status") == "refused" and "!" in i.get("reason", "") for i in plugins.report())
    assert "!" in plugins.RESERVED_NAMES and "!" in sh.VERBS


def test_0140_11_help_bang(s):
    code, o, e = run(s, "help !")
    assert code == 0 and "$SHELL -c" in o and "MODELLENS_API_KEY" in o and "do not persist" in o
    assert "! <command>" in run(s, "help")[1]


# ---------------------------------------------------------------- 12: Ctrl-C
def test_0140_12_sigint_to_mll_never_kills_the_shell_or_marks_jobs(s, monkeypatch):
    monkeypatch.setattr(s, "_after_interrupt", lambda: (_ for _ in ()).throw(AssertionError("_after_interrupt")))

    def fire():
        time.sleep(0.4)
        os.kill(os.getpid(), signal.SIGINT)
    threading.Thread(target=fire, daemon=True).start()
    code, o, e = run(s, "!sleep 1; echo done")
    assert code == 0 and "done" in o and not s.done        # only mll got this SIGINT: the child finished


def test_0140_12_handler_only_sets_flags():
    import inspect
    src = inspect.getsource(sh.Shell._bang)
    body = src[src.index("def on_sigint"):src.index("signal.signal(signal.SIGINT, on_sigint)")]
    body = "\n".join(ln.split("#", 1)[0] for ln in body.splitlines())          # code, not comments
    for forbidden in ("store", "_lock", "click.", "print(", ".write(", "_after_interrupt"):
        assert forbidden not in body, forbidden


@pytest.mark.quiet
@pytest.mark.skipif(os.name != "posix", reason="pty")
def test_0140_12_ctrl_c_in_a_real_terminal_interrupts_the_child_only(tmp_path):
    import pty
    import select
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
    env.update({"SHELL": "/bin/sh", "HOME": str(tmp_path), "MODELLENS_HISTORY": str(tmp_path / "h"),
                "MODELLENS_DB": str(tmp_path / "x.db"), "MODELLENS_OUTPUT": str(tmp_path / "out"), "TERM": "dumb"})
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(tmp_path)
        os.execve(sys.executable, [sys.executable, "-m", "modellens.cli", "shell"], env)
    buf = b""

    def read_until(token, seconds):
        nonlocal buf
        end = time.time() + seconds
        while time.time() < end and token not in buf:
            r, _, _ = select.select([fd], [], [], 0.1)
            if r:
                try:
                    buf += os.read(fd, 65536)
                except OSError:
                    break
        return token in buf
    try:
        assert read_until(b"mll", 30)
        os.write(fd, b"!sleep 30\r")
        time.sleep(1.5)
        t0 = time.time()
        os.write(fd, b"\x03")
        assert read_until(b"SIGINT", 5) or read_until(b"exit status 130", 1), buf[-500:]
        assert time.time() - t0 < 3
        os.write(fd, b"version\r")
        assert read_until(b"modellens", 10), buf[-500:]
        os.write(fd, b"exit\r")
        end = time.time() + 10
        while time.time() < end:
            p, status = os.waitpid(pid, os.WNOHANG)
            if p:
                assert os.waitstatus_to_exitcode(status) == 0
                break
            read_until(b"\x00", 0.2)
        else:
            raise AssertionError("shell did not exit")
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
        os.close(fd)


# ---------------------------------------------------------------- 13: not outside the shell
def test_0140_13_not_a_one_shot_command_or_route(tmp_path):
    r = CliRunner().invoke(main, ["--db", str(tmp_path / "x.db"), "!ls"])
    assert r.exit_code == 2
    from modellens import api
    app = api.create_app(ModelLens(tmp_path / "y.db", tmp_path / "o"))
    assert not any("!" in getattr(rt, "path", "") for rt in app.routes)


# ---------------------------------------------------------------- work review fixes (F6, F10, F11, F13)
@pytest.mark.quiet
def test_0140_F6_background_child_holding_pipes_costs_at_most_a_second(s):
    t0 = time.time()
    code, o, e = run(s, "!sleep 3 & echo started")
    assert code == 0 and "started" in o and time.time() - t0 < 1.8


def test_0140_F10_utf8_split_across_reads(s):
    code, o, e = run(s, "!printf '\\303'; sleep 0.2; printf '\\251\\n'")
    assert o == "\u00e9\n"


def test_0140_F10_non_main_thread_runs_without_a_handler(s):
    box = {}
    th = threading.Thread(target=lambda: box.update(code=s.execute("!echo t")))
    th.start(), th.join(10)
    assert box["code"] == 0 and "t\n" in s.out.getvalue()


def test_0140_F11_history_help_mentions_bang(s):
    assert "`!` lines are never saved" in run(s, "help history")[1]


def test_0140_F13_removed_cwd_still_runs(s, tmp_path, monkeypatch):
    d = tmp_path / "gone"
    d.mkdir()
    monkeypatch.chdir(d)
    d.rmdir()
    assert run(s, "!echo still")[1] == "still\n"
