# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.36.0: `mll chat`  against the chat-echo stub."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import chat as cm
from modellens import cli, hooks
from modellens.detectors import endpoint as ep
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parent.parent
MODEL = "qwen2.5-0.5b-instruct"


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    """The chat-echo stub in process; records every request (method, url, headers, body)."""

    def __init__(self, mode="chat-echo", base="http://testserver"):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode, max_requests=1000))
        self.log: list[tuple] = []
        self.base = base

    def __call__(self, method, url, headers, body, **kw):
        self.log.append((method, url, dict(headers or {}), body))
        assert url.startswith(self.base), url
        r = self.c.request(method, url[len(self.base):], json=body)
        return r.status_code, dict(r.headers), r.json()

    def chats(self):
        return [x for x in self.log if x[0] == "POST"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    return tmp_path


def probed(tmp, style="openai", mode="chat-echo", sampling="temperature accepted"):
    stub = Stub(mode)
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    p, _ = lens.probe("http://testserver" + ("/v1" if style == "openai" else ""), MODEL, style, guardrails=False, transport=stub)
    if sampling != "temperature accepted":
        from modellens.refine import rebuild
        from modellens.schemas import Evidence
        p.evidence = [e for e in p.evidence if e.field != "deployment.sampling_control"] + (
            [Evidence(field="deployment.sampling_control", value=sampling, confidence=0.9,
                      source="endpoint:sampling_check")] if sampling else [])
        lens.store.save(rebuild(p))
    lens.close()
    return p.id


def run(tmp, args, monkeypatch, stub=None, input=None, env_extra=None):
    if stub is not None:
        monkeypatch.setattr(ep, "requests_transport", stub)
    r = CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], input=input,
                           env=env_extra, catch_exceptions=False)
    return r


def chat_files(tmp):
    d = tmp / "home" / "chat"
    return sorted(d.iterdir()) if d.exists() else []


def lines(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines()]


# ---------------------------------------------------------------- AT1
@pytest.mark.parametrize("style", ["openai", "anthropic"])
def test_at1_one_shot(env, monkeypatch, style):
    pid = probed(env, style)
    db_before = (env / "db.sqlite").read_bytes()
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "hi"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == "echo 1: hi"
    assert len(stub.log) == 1
    files = chat_files(env)
    assert len(files) == 1 and files[0].name.startswith("history_") and files[0].name.endswith(f"_{pid}.log")
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(files[0].parent.stat().st_mode) == 0o700
    got = lines(files[0])
    assert [e["role"] for e in got] == ["user", "assistant"] and got[1]["text"] == "echo 1: hi"
    assert got[0]["session"] == got[1]["session"] and got[0]["model_id"] == pid
    assert (env / "db.sqlite").read_bytes() == db_before


def test_at1_json_document_and_prefix(env, monkeypatch):
    pid = probed(env)
    r = run(env, ["chat", pid[:6], "-m", "hello", "--json"], monkeypatch, Stub())
    doc = json.loads(r.stdout)
    assert set(doc) == {"model_id", "session", "reply", "finish_reason", "requests"}
    assert doc["reply"] == "echo 1: hello" and doc["requests"] == 1 and doc["model_id"] == pid
    assert cm.SESSION_RE.fullmatch(doc["session"])


def test_at1_stdin_and_message_file(env, monkeypatch):
    pid = probed(env)
    assert run(env, ["chat", pid, "--no-log"], monkeypatch, Stub(), input="not a tty").stdout.strip() == \
        "echo 1: not a tty"
    r = run(env, ["chat", pid, "--stdin", "--no-log"], monkeypatch, Stub(), input="piped")
    assert r.stdout.strip() == "echo 1: piped"
    f = env / "msg.txt"
    f.write_text("from a file")
    r = run(env, ["chat", pid, "--message-file", str(f), "--no-log"], monkeypatch, Stub())
    assert r.stdout.strip() == "echo 1: from a file"
    f.write_bytes(b"a\x00b")
    assert run(env, ["chat", pid, "--message-file", str(f)], monkeypatch, Stub()).exit_code == 2
    f.write_bytes(b"x" * (cm.MESSAGE_FILE_MAX + 1))
    assert run(env, ["chat", pid, "--message-file", str(f)], monkeypatch, Stub()).exit_code == 2
    assert run(env, ["chat", pid, "-m", "a", "--stdin"], monkeypatch, Stub()).exit_code == 2


def test_at1_reply_is_scrubbed_and_escaped_on_the_terminal(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-test-0123456789abcdefghij")
    r = run(env, ["chat", pid, "-m", "x sk-test-0123456789abcdefghij \x1b[2J\nsecond"], monkeypatch, Stub())
    assert "sk-test-0123456789abcdefghij" not in r.stdout and "\\x1b" in r.stdout and "\x1b" not in r.stdout
    assert "\nsecond" in r.stdout
    raw = chat_files(env)[0].read_text()
    assert "sk-test-0123456789abcdefghij" in raw        # D2: the log is raw full text


# ---------------------------------------------------------------- AT2 (loop logic in process)
def test_at2_loop_three_turns_reset(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    r = run(env, ["chat", pid], monkeypatch, stub, input="one\ntwo\nthree\n/reset\nfour\n/exit\n")
    assert r.exit_code == 0, r.output
    assert "echo 3: three" in r.stdout and "echo 1: four" in r.stdout
    third = stub.chats()[2][3]
    assert len(third["messages"]) == 5
    got = lines(chat_files(env)[0])
    sessions = list(dict.fromkeys(e["session"] for e in got))
    assert len(sessions) == 2 and [e["role"] for e in got].count("user") == 4


def test_at2_loop_error_turn_dropped_and_continues(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    calls = {"n": 0}

    def flaky(method, url, headers, body, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            return 500, {}, {"error": {"message": "boom"}}
        return stub(method, url, headers, body)
    r = run(env, ["chat", pid], monkeypatch, flaky, input="one\ntwo\nthree\n")
    assert r.exit_code == 0 and "error: HTTP 500" in r.stderr and "echo 2: three" in r.stdout
    roles = [e["role"] for e in lines(chat_files(env)[0])]
    assert roles == ["user", "assistant", "user", "error", "user", "assistant"]


def test_at2_shell_resource_without_message_exits_2(env, monkeypatch):
    pid = probed(env)
    f = env / "x.mll"
    f.write_text(f"chat {pid}\n")
    monkeypatch.setattr(ep, "requests_transport", Stub())
    r = CliRunner().invoke(cli.main, ["--db", str(env / "db.sqlite"), "shell", "-r", str(f)])
    assert r.exit_code == 2 and "needs -m" in r.output
    f.write_text(f"use {pid}\nchat -m hi --no-log\n")
    r = CliRunner().invoke(cli.main, ["--db", str(env / "db.sqlite"), "shell", "-r", str(f)])
    assert r.exit_code == 0 and "echo 1: hi" in r.output


def test_at2_loop_only_in_interactive_shell(monkeypatch):
    monkeypatch.setattr("modellens.shell.shell_wanted", lambda: True)
    t1, t2 = cli.IN_SHELL.set(True), cli.SHELL_INTERACTIVE.set(False)
    try:
        assert cli.chat_loop_wanted() is False
        cli.SHELL_INTERACTIVE.set(True)
        assert cli.chat_loop_wanted() is True
    finally:
        cli.SHELL_INTERACTIVE.reset(t2)
        cli.IN_SHELL.reset(t1)
    assert cli.chat_loop_wanted() is True


def test_at2_shell_row():
    from modellens import shell
    row = shell.CORE_TABLE["chat"]
    assert row.model_param == "pid" and row.kinds == ("file", "endpoint")


# ---------------------------------------------------------------- AT2 (real terminal)
def _start_stub():
    p = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "test_server.py"), "--backend", "stub", "--mode",
                          "chat-echo"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = p.stdout.readline()
    assert line.startswith("PORT "), line
    return p, int(line.split()[1])


@pytest.mark.quiet
@pytest.mark.skipif(os.name != "posix", reason="pty")
def test_at2_pty_shell_use_chat_ctrl_c_history(tmp_path):
    import pty
    import select
    import signal
    srv, port = _start_stub()
    try:
        home = tmp_path / "home"
        env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
        env.update({"HOME": str(tmp_path), "MODELLENS_HOME": str(home), "MODELLENS_HISTORY": str(tmp_path / "h"),
                    "MODELLENS_DB": str(tmp_path / "x.db"), "MODELLENS_OUTPUT": str(tmp_path / "out"),
                    "TERM": "xterm", "MODELLENS_PLUGINS": "none", "MODELLENS_NO_BANNER": "1"})
        # the probe in a child: forking the pty from a process with threads may deadlock
        subprocess.run([sys.executable, "-m", "modellens.cli", "probe", f"http://127.0.0.1:{port}/v1", "--model", MODEL,
                        "--no-guardrails", "-q"], env=env, cwd=tmp_path, check=True, timeout=60,
                       capture_output=True)
        import sqlite3
        con = sqlite3.connect(tmp_path / "x.db")
        ((model_id,),) = con.execute("SELECT id FROM profiles").fetchall()
        con.close()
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
            assert read_until(b"mll >", 30), buf[-500:]
            os.write(fd, f"use {model_id}\r".encode())
            assert read_until(b"mll (", 15), buf[-500:]
            os.write(fd, b"chat\r")
            assert read_until(b"you> ", 15), buf[-500:]
            os.write(fd, b"secret-turn-text\r")
            assert read_until(b"echo 1: secret-turn-text", 15), buf[-800:]
            # Ctrl-C only once the chat waits at its next prompt, never in the gap between the reply and the prompt
            end = time.time() + 60
            while time.time() < end and b"you> " not in buf[buf.index(b"echo 1: secret-turn-text"):]:
                read_until(b"\x00", 0.2)
            assert b"you> " in buf[buf.index(b"echo 1: secret-turn-text"):], buf[-500:]
            n = len(buf)
            os.write(fd, b"\x03")
            assert read_until(b"interrupted", 60), buf[-500:]
            buf_after = buf[n:]
            assert read_until(b"mll (", 10) or b"mll (" in buf_after, buf[-500:]
            os.write(fd, b"exit\r")
            end = time.time() + 15
            while time.time() < end:
                q, status = os.waitpid(pid, os.WNOHANG)
                if q:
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
        hist = (tmp_path / "h").read_text() if (tmp_path / "h").exists() else ""
        assert "chat" in hist and "secret-turn-text" not in hist
        logged = [json.loads(x) for f in (home / "chat").iterdir() for x in f.read_text().splitlines()]
        assert [e["role"] for e in logged] == ["user", "assistant"]
    finally:
        srv.terminate()
        srv.wait(10)


# ---------------------------------------------------------------- AT3 bodies
def test_at3_temperature_only_when_given(env, monkeypatch):
    pid = probed(env)
    stub = Stub()
    run(env, ["chat", pid, "-m", "a", "--no-log"], monkeypatch, stub)
    assert "temperature" not in stub.chats()[0][3]
    run(env, ["chat", pid, "-m", "a", "--no-log", "--temperature", "0.7"], monkeypatch, stub)
    assert stub.chats()[1][3]["temperature"] == 0.7
    assert run(env, ["chat", pid, "-m", "a", "--temperature", "nan"], monkeypatch, stub).exit_code == 2


def test_at3_known_rejection_wins(env, monkeypatch):
    pid = probed(env, sampling="temperature not accepted (provider default used)")
    stub = Stub()
    run(env, ["chat", pid, "-m", "a", "--no-log", "--temperature", "0.7"], monkeypatch, stub)
    assert len(stub.chats()) == 1 and "temperature" not in stub.chats()[0][3]


def test_at3_anthropic_system_field_and_openai_system_message(env, monkeypatch):
    pid = probed(env, "anthropic")
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "a", "--no-log", "--system", "be brief"], monkeypatch, stub)
    b = stub.chats()[0][3]
    assert r.exit_code == 0 and b["system"] == "be brief" and [m["role"] for m in b["messages"]] == ["user"]
    assert stub.chats()[0][1].endswith("/v1/messages")
    pid2 = probed(env, "openai")
    stub2 = Stub()
    run(env, ["chat", pid2, "-m", "a", "--no-log", "--system", "be brief"], monkeypatch, stub2)
    assert stub2.chats()[0][3]["messages"][0] == {"role": "system", "content": "be brief"}


def test_at3_chat_bodies_unchanged():
    """The probe golden stays green: `chat` is not routed through `converse`."""
    import inspect
    assert "converse" not in inspect.getsource(ep.ChatClient.chat)


# ---------------------------------------------------------------- AT4 refusals
def test_at4_no_sampling_control_refused_before_any_plan(env, monkeypatch):
    pid = probed(env, sampling=None)
    stub = Stub()
    called = []
    monkeypatch.setattr(hooks, "make_plan", lambda *a, **k: called.append(a))
    r = run(env, ["chat", pid, "-m", "hi"], monkeypatch, stub)
    assert r.exit_code == 1 and "run `mll probe` first" in r.output and not stub.log and not called
    assert not chat_files(env)


def test_at4_non_hf_file_refused(env, monkeypatch):
    f = env / "m.gguf"
    f.write_bytes(b"GGUF" + b"\0" * 64)
    lens = ModelLens(env / "db.sqlite", env / "out")
    from modellens.schemas import ModelProfile, Target
    p = lens.store.save(ModelProfile(target=Target(kind="file", location=str(f))))
    lens.close()
    r = run(env, ["chat", p.id, "-m", "hi"], monkeypatch)
    assert r.exit_code == 1 and "Hugging Face model folder" in r.output


def test_at4_plan_only(env, monkeypatch):
    pid = probed(env)
    stub = Stub()
    r = run(env, ["chat", pid, "--plan-only"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert "plan: chat: 1–50 requests [chat 1–50]" in r.stdout and "plan only: nothing was sent" in r.stdout
    assert not stub.log and not (env / "home" / "chat").exists()
    r = run(env, ["chat", pid, "--plan-only", "--json", "-m", "x"], monkeypatch, stub)
    doc = json.loads(r.stdout)
    assert doc["plan_only"] is True and doc["targets"][0]["stages"][0]["name"] == "chat"
    assert not stub.log and not (env / "home" / "chat").exists()


# ---------------------------------------------------------------- AT9 cost bound
class Capture:
    name = "capture"
    api = 2

    def __init__(self, veto_above=None):
        self.plans, self.veto_above = [], veto_above

    def before_requests(self, plan):
        self.plans.append(plan)
        if self.veto_above is not None:
            worst = sum(max((len(p.encode()) for p in s.prompts), default=0) * (s.requests_max or 0)
                        for s in plan.stages)
            if worst > self.veto_above:
                raise hooks.Veto("over the cap")


@pytest.mark.parametrize("style,headroom", [("openai", 0), ("anthropic", ep.THINKING_HEADROOM)])
def test_at9_plan_states_the_worst_case(env, monkeypatch, style, headroom):
    pid = probed(env, style)
    cap = Capture()
    monkeypatch.setattr(hooks, "_listeners", lambda m: [cap] if m == "before_requests" else [])
    r = run(env, ["chat", pid, "-m", "hi", "--no-log", "--max-input-bytes", "2048", "--max-tokens", "77",
                  "--max-requests", "3"], monkeypatch, Stub())
    assert r.exit_code == 0, r.output
    (s,) = cap.plans[0].stages
    assert s.name == "chat" and s.requests_min == 1 and s.requests_max == 3
    assert s.prompts == ("x" * 2048,) and s.max_output_tokens == 77 + headroom


def test_at9_cap_below_worst_case_refused_with_short_text(env, monkeypatch):
    pid = probed(env)
    cap = Capture(veto_above=10_000)
    monkeypatch.setattr(hooks, "_listeners", lambda m: [cap] if m == "before_requests" else [])
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "hi"], monkeypatch, stub)
    assert r.exit_code == 1 and "over the cap" in r.output and not stub.log and not chat_files(env)


def test_at9_turn_over_ceiling_not_sent(env, monkeypatch):
    pid = probed(env)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "y" * 1100, "--max-input-bytes", "1024"], monkeypatch, stub)
    assert r.exit_code == 1 and "--max-input-bytes" in r.output and not stub.log
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    r = run(env, ["chat", pid, "--max-input-bytes", "1024", "--no-log"], monkeypatch, stub,
            input="short\n" + "z" * 1000 + "\nok\n")
    assert r.exit_code == 0 and "nothing was sent" in r.stderr and len(stub.log) == 2


def test_at9_framing_counts():
    one = cm.input_bytes(None, [{"role": "user", "content": "a"}])
    many = cm.input_bytes(None, [{"role": "user", "content": ""}] * 10)
    assert one > 1 and many > 10 * len('{"role":"user","content":""}')


def test_at9_history_over_ceiling_exit_2(env, monkeypatch):
    pid = probed(env)
    h = env / "h.log"
    h.write_text("\n".join(json.dumps({"ts": "t", "session": "0123456789ab", "model_id": pid, "role": r,
                                       "text": "w" * 400}) for r in ("user", "assistant") * 2) + "\n")
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "hi", "--history", str(h), "--max-input-bytes", "1024"], monkeypatch, stub)
    assert r.exit_code == 2 and not stub.log


# ---------------------------------------------------------------- AT5 caps and keys
def test_at5_max_requests_in_loop(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    r = run(env, ["chat", pid, "--max-requests", "2", "--no-log"], monkeypatch, stub, input="a\nb\nc\n")
    assert r.exit_code == 0 and len(stub.log) == 2 and "request cap reached" in r.stderr


def test_at5_no_key_and_key_origin(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setenv("MODELLENS_API_KEY", "sk-test-0123456789abcdefghij")
    stub = Stub()
    run(env, ["chat", pid, "-m", "a", "--no-log", "--no-key"], monkeypatch, stub)
    assert "authorization" not in {k.lower() for k in stub.log[0][2]}
    # v0.69.1: `testserver` over plain http is a LAN name, so its key is asked for
    run(env, ["chat", pid, "-m", "a", "--no-log", "--auth", "key"], monkeypatch, stub)
    assert stub.log[1][2].get("authorization") == "Bearer sk-test-0123456789abcdefghij"
    assert all(u.startswith("http://testserver/v1/") for _, u, _, _ in stub.log)
    r = run(env, ["chat", pid, "--plan-only", "--auth", "key"], monkeypatch, stub)
    assert "credentials: authorization: bearer → http://testserver:80/v1" in r.stdout
    r = run(env, ["chat", pid, "--plan-only", "--no-key"], monkeypatch, stub)
    assert "credentials: none (--no-key)" in r.stdout


# ---------------------------------------------------------------- AT6 log rules
def test_at6_outfile_refusals(env, monkeypatch):
    pid = probed(env)
    stub = Stub()
    target = env / "real.log"
    target.write_text("")
    link = env / "link.log"
    link.symlink_to(target)
    (env / "adir").mkdir()
    for bad in (link, env / "adir", env / "db.sqlite", env / "DB.sqlite-wal"):
        r = run(env, ["chat", pid, "-m", "hi", "--outfile", str(bad)], monkeypatch, stub)
        assert r.exit_code == 1, (bad, r.output)
    assert not stub.log and target.read_text() == "" and not chat_files(env)
    loose = env / "loose.log"
    loose.write_text("")
    os.chmod(loose, 0o644)
    assert run(env, ["chat", pid, "-m", "hi", "--outfile", str(loose)], monkeypatch, stub).exit_code == 1
    (env / "home").mkdir(exist_ok=True)
    assert run(env, ["chat", pid, "-m", "hi", "--outfile", str(env / "home" / "x.log")], monkeypatch,
               stub).exit_code == 1
    assert not stub.log


def test_at6_outfile_written_and_no_log(env, monkeypatch):
    pid = probed(env)
    out = env / "t.log"
    r = run(env, ["chat", pid, "-m", "hi", "--outfile", str(out)], monkeypatch, Stub())
    assert r.exit_code == 0 and stat.S_IMODE(out.stat().st_mode) == 0o600 and len(lines(out)) == 2
    assert not (env / "home" / "chat").exists()
    r = run(env, ["chat", pid, "-m", "hi", "--no-log"], monkeypatch, Stub())
    assert r.exit_code == 0 and not (env / "home" / "chat").exists()


def test_at6_chat_folder_symlink_refused(env, monkeypatch):
    pid = probed(env)
    (env / "home").mkdir(exist_ok=True)
    (env / "elsewhere").mkdir()
    (env / "home" / "chat").symlink_to(env / "elsewhere")
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "hi"], monkeypatch, stub)
    assert r.exit_code == 1 and "symlink" in r.output and not stub.log


def test_at6_history_replays(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    run(env, ["chat", pid, "--system", "sys"], monkeypatch, Stub(), input="one\ntwo\nthree\n")
    log = chat_files(env)[0]
    first = lines(log)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "four", "--history", str(log), "--system", "sys", "--json"], monkeypatch, stub)
    doc = json.loads(r.stdout)
    assert doc["reply"] == "echo 4: four" and doc["session"] == first[0]["session"]
    body = stub.chats()[0][3]
    assert len(body["messages"]) == 8 and body["messages"][0]["role"] == "system"
    after = lines(log)
    assert [e["role"] for e in after].count("system") == 1 and after[-1]["text"] == "echo 4: four"


def test_at6_history_malformed_or_mixed(env, monkeypatch):
    pid = probed(env)
    h = env / "h.log"
    for text in ("not json\n", json.dumps({"role": "user", "text": "a", "session": "zz"}) + "\n",
                 "\n".join(json.dumps({"role": "user", "text": "a", "session": s}) for s in
                           ("0123456789ab", "ba9876543210")) + "\n",
                 json.dumps({"role": "assistant", "text": "a", "session": "0123456789ab"}) + "\n"):
        h.write_text(text)
        assert run(env, ["chat", pid, "-m", "x", "--history", str(h)], monkeypatch, Stub()).exit_code == 2


# ---------------------------------------------------------------- AT7 local
def test_at7_local_worker_gets_messages(env, monkeypatch):
    from modellens import deps, procs
    from modellens.testing import make_model
    d, _ = make_model(env)
    lens = ModelLens(env / "db.sqlite", env / "out")
    (p,) = [x for x in lens.scan(str(d)) if x.target.location == str(d)] or lens.scan(str(d))[:1]
    lens.close()
    monkeypatch.setattr(deps, "missing", lambda *m: [])
    seen = []

    def fake(task, config, ctx, timeout=None, module="modellens.workers"):
        seen.append((task, config))
        return {"generations": [{"text": f"local {len(config['messages'])}", "finish_reason": "stop"}]}
    monkeypatch.setattr(procs, "run_worker", fake)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    r = run(env, ["chat", p.id, "--system", "s", "--no-log"], monkeypatch, None, input="a\nb\n")
    assert r.exit_code == 0, r.output
    assert seen[1][0] == "hf_generate" and [m["role"] for m in seen[1][1]["messages"]] == [
        "system", "user", "assistant", "user"]
    assert seen[1][1]["temperature"] == 0.0 and "local 4" in r.stdout
    r = run(env, ["chat", p.id, "--plan-only"], monkeypatch, None)
    assert r.exit_code == 0 and "no API requests (local model)" in r.stdout


def test_at7_local_needs_torch(env, monkeypatch):
    from modellens import deps
    from modellens.testing import make_model
    d, _ = make_model(env)
    lens = ModelLens(env / "db.sqlite", env / "out")
    p = lens.scan(str(d))[0]
    lens.close()
    monkeypatch.setattr(deps, "missing", lambda *m: list(m))
    r = run(env, ["chat", p.id, "-m", "x"], monkeypatch, None)
    assert r.exit_code == 1 and "torch" in r.output


# ---------------------------------------------------------------- M1, minors 1-2
KEY = "sk-test-echo0123456789abcdefghij"


def test_review_m1_provider_error_text_is_scrubbed(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)

    def echo_401(method, url, headers, body, **kw):
        return 401, {}, {"error": {"message": f"invalid api key {KEY} \x1b[2J (Bearer {KEY})"}}
    r = run(env, ["chat", pid, "-m", "hi"], monkeypatch, echo_401)
    assert r.exit_code == 1 and "HTTP 401" in r.output
    assert KEY not in r.output and "\x1b" not in r.output
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    r = run(env, ["chat", pid], monkeypatch, echo_401, input="again\n")
    assert r.exit_code == 0 and KEY not in r.stdout + r.stderr
    raw = "".join(f.read_text() for f in chat_files(env))
    assert "HTTP 401" in raw and KEY not in raw


def test_review_minor1_outfile_home_by_identity(env, monkeypatch):
    pid = probed(env)
    home = env / "home"
    (home / "chat").mkdir(parents=True, exist_ok=True)
    stub = Stub()
    variant = env / "HOME" / "x.log"                    # a case variant of the home (APFS: the same folder)
    r = run(env, ["chat", pid, "-m", "hi", "--outfile", str(variant)], monkeypatch, stub)
    assert r.exit_code == 1 and not stub.log
    link = env / "via-link"
    link.symlink_to(home)
    r = run(env, ["chat", pid, "-m", "hi", "--outfile", str(link / "x.log")], monkeypatch, stub)
    assert r.exit_code == 1 and not stub.log
    ok = env / "HOME" / "CHAT" / "y.log" if os.path.exists(env / "HOME") else home / "chat" / "y.log"
    r = run(env, ["chat", pid, "-m", "hi", "--outfile", str(ok)], monkeypatch, stub)
    assert r.exit_code == 0, r.output


def test_review_minor1_symlinked_chat_folder_refused_for_outfile(env, monkeypatch):
    pid = probed(env)
    (env / "home").mkdir(exist_ok=True)
    (env / "elsewhere").mkdir()
    (env / "home" / "chat").symlink_to(env / "elsewhere")
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "hi", "--outfile", str(env / "home" / "chat" / "z.log")], monkeypatch, stub)
    assert r.exit_code == 1 and "symlink" in r.output and not stub.log
    assert not list((env / "elsewhere").iterdir())


def test_review_minor2_wide_chat_folder_tightened(env, monkeypatch):
    pid = probed(env)
    d = env / "home" / "chat"
    d.mkdir(parents=True)
    os.chmod(d, 0o755)
    r = run(env, ["chat", pid, "-m", "hi"], monkeypatch, Stub())
    assert r.exit_code == 0 and stat.S_IMODE(d.stat().st_mode) == 0o700
