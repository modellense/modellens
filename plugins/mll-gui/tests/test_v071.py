# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.7.1 (lite): the server side of AT2 (B2, the targets file on a failed
write), AT5 (B7, the two-host refusal text) and AT7's contrast row (B10). The page's side (B1, B4-B6, B8-B10's tree
action) is in tests/js/v071.test.js."""
import os
import subprocess
import sys

import pytest

import gfix
from mll_gui import flows
from test_theme import ratio, resolve, rule_decl
from test_v070 import list_capture, plan_list, targets_files


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)


# ---------------------------------------------------------------------------------------------- AT2 (B2)
def test_at2_failed_fsync_leaves_no_targets_file(served, monkeypatch):
    app, rec, c = served
    real_fsync = os.fsync
    calls = []

    def failing_fsync(fd):
        calls.append(fd)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(flows.os, "fsync", failing_fsync)
    try:
        with pytest.raises(OSError):
            app.flows._write_targets("http://127.0.0.1:9001/v1 m0\n")
    finally:
        monkeypatch.setattr(flows.os, "fsync", real_fsync)
    assert calls, "the patched fsync was not reached"
    assert targets_files(rec) == []
    assert app.flows.targets_files == set()


def test_at2_failed_write_leaves_no_targets_file(served, monkeypatch):
    app, rec, c = served
    real_write = os.write
    seen = {}

    def write(fd, data):
        if fd == seen.get("fd"):
            raise OSError(5, "Input/output error")
        return real_write(fd, data)

    real_open = os.open

    def opener(path, *a, **kw):
        fd = real_open(path, *a, **kw)
        if os.path.basename(str(path)).startswith("targets-"):
            seen["fd"] = fd                  # only the targets file's fd fails (review minor: no global os.write)
        return fd

    monkeypatch.setattr(flows.os, "open", opener)
    monkeypatch.setattr(flows.os, "write", write)
    with pytest.raises(OSError):
        app.flows._write_targets("http://127.0.0.1:9001/v1 m0\n")
    monkeypatch.undo()
    assert "fd" in seen
    assert targets_files(rec) == [] and app.flows.targets_files == set()


def test_at2_zero_byte_write_raises_and_leaves_no_file(served, monkeypatch):
    """Work review m2: os.write returning 0 raises OSError (never an endless loop)."""
    app, rec, c = served
    monkeypatch.setattr(flows.os, "write", lambda fd, data: 0)
    with pytest.raises(OSError):
        app.flows._write_targets("http://127.0.0.1:9001/v1 m0\n")
    monkeypatch.undo()
    assert targets_files(rec) == [] and app.flows.targets_files == set()


def test_at2_successful_write_still_registers_and_keeps_0600(served):
    app, rec, c = served
    path, digest = app.flows._write_targets("x m\n")
    assert path in app.flows.targets_files and os.stat(path).st_mode & 0o777 == 0o600
    app.flows._remove_file(path)
    assert targets_files(rec) == []


# ---------------------------------------------------------------------------------------------- AT5 (B7)
TWO_HOSTS = "http://127.0.0.1:9001/v1 m0\nhttp://127.0.0.1:9002/v1 m1\n"
GUI_TAIL = "use one list per host (the GUI sends one key to one host only)"


def real_two_host_stderr(tmp_path) -> tuple[int, str]:
    """The core's own refusal, from a real `mll probe --targets` (refused before any plan; nothing is sent)."""
    f = tmp_path / "targets.txt"
    f.write_text(TWO_HOSTS)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_")}
    env.update(MODELLENS_HOME=str(tmp_path / "corehome"), MODELLENS_DB=str(tmp_path / "core.db"),
               MODELLENS_API_KEY="test-key-0000", MODELLENS_PLUGINS="")
    r = subprocess.run([sys.executable, "-c", "from modellens.cli import main; main(prog_name='mll')", "probe",
                        "--plan-only", "--json", f"--targets={f}"], capture_output=True, text=True, env=env,
                       timeout=120, cwd=str(tmp_path))
    return r.returncode, r.stderr


def test_at5_two_host_refusal_reads_as_the_gui(served, tmp_path):
    app, rec, c = served
    code, err = real_two_host_stderr(tmp_path)
    # core 0.60.0 (check ladder): no refusal any more: an unbound MODELLENS_API_KEY goes to neither host (a note)
    assert code == 0 and "is not bound to 2 hosts" in err, err
    err = ("Usage: mll probe [OPTIONS] [URL|NAME]\nTry 'mll probe --help' for help.\n\nError: --targets line 2: the key "
           "would go to a second host (http://127.0.0.1:9002; line 1 sends it to http://127.0.0.1:9001): use one file per "
           "host, or --same-key-all-hosts\n")                                       # the 0.59.0 refusal, for the GUI's rewrite
    rec.on(lambda a: "--plan-only" in a and list_capture(a), code=2, out="", err=err)
    st, doc = plan_list(c, text=TWO_HOSTS, values={})
    # 0.33.0: a CLI refusal on the list is a plain 400 "Line N: …", without the usage text
    assert st == 400, doc
    shown = doc["error"]
    assert shown.count(GUI_TAIL) == 1, shown
    assert "--same-key-all-hosts" not in shown and "use one file per host" not in shown and "Usage:" not in shown
    assert shown.startswith("Line 2: the key would go to a second host") and shown.endswith(GUI_TAIL)
    assert targets_files(rec) == []


def test_at5_other_stderr_is_unchanged(served):
    app, rec, c = served
    cap = type("Cap", (), {})()
    for err in ("", "plain line\n", "Usage: mll probe\n\nError: something else, or --same-key-all-hosts later\n",
                "a\r\nb\n\n", "same-key-all-hosts\n"):
        cap.err = err
        assert app.flows._stderr(cap) == flows.clean_text(err, app.flows._keys()), err


# ---------------------------------------------------------------------------------------------- AT7 (B10) contrast
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_at7_disabled_palette_item_on_hover_contrast_3_to_1(theme):
    """A disabled control is exempt from WCAG 1.4.3's 4.5:1; the row asserts the 3:1 floor (labelled as such)."""
    fg = resolve(rule_decl(".pal-item.disabled", "color"), theme)
    bg = resolve(rule_decl(".pal-item:hover", "background"), theme)
    r = ratio(fg, bg)
    assert r >= 3.0, ("disabled palette item on hover, 3:1 floor", theme, round(r, 2))
