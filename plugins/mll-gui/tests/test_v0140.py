# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-gui 0.14.0: images and audio in the Chat tab. Settings and consent carry the media
options; one attach route with its own body cap; the turn sized before any subprocess; files go with one turn; audio
replies served by token, whole or by one range; the session folder goes with the session."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

import pytest

import gfix
from mll_gui import chatflows, server
from modellens import media

PID = "abcdef012345"
PNG = media.PROBE_PNG
WAV = media.PROBE_WAV


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client
    gfix.stop(srv)
    app.chat.close()


def seed(lens):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m", api_style="openai"),
                      [Evidence(field="deployment.sampling_control", value="temperature accepted", confidence=0.9,
                                source="endpoint:sampling_check")])
    p.id = PID
    return lens.store.save(p)


def plan_doc(n=5, media_unpriced=False):
    plugins = {"cost": {"priced": False, "usd": None, "why_unpriced": "media stage", "media_unpriced": True}} \
        if media_unpriced else None
    return gfix.plan_doc("chat", stages=[{"name": "chat", "requests_min": 1, "requests_max": n,
                                          "max_output_tokens": 64, "n": 1, "credentials": "key"}], plugins=plugins)


def answer(rec, *, audio=None, requests=1):
    """The core's --json document; `audio(job, out_dir)` may write a file and return the reply's media list."""
    def doc(job):
        hist = next(a.split("=", 1)[1] for a in job.args if a.startswith("--history="))
        lines = [json.loads(x) for x in Path(hist).read_text().splitlines()]
        d = {"model_id": PID, "session": lines[0]["session"] if lines else "0123456789ab", "reply": "ok",
             "finish_reason": "stop", "requests": requests}
        if audio is not None:
            out = next(a.split("=", 1)[1] for a in job.args if a.startswith("--out-dir="))
            d["media"] = audio(job, out)
        return d
    rec.job_doc = doc


def open_session(served, lens, settings=None):
    app, rec, c = served
    seed(lens)
    s = {"max_tokens": 64, "max_requests": 5, "attach_kinds": ["image", "audio"], **(settings or {})}
    rec.on_plan(plan_doc(s["max_requests"]))
    st, doc = c.jpost("/api/chat/plan", {"model_id": PID, "settings": s})
    assert st == 200, doc
    st, opened = c.jpost("/api/chat/confirm", {"token": doc["token"]})
    assert st == 200, opened
    return doc, opened


def attach(c, sid, data, name="a.png"):
    return c.jpost("/api/chat/attach", {"session": sid, "name": name, "base64": base64.b64encode(data).decode()})


def wait(c, job):
    st, d = c.jget(f"/api/jobs/{job}?since=0&wait=5")
    assert st == 200 and d["done"], d
    return d


def big_png(n):
    return PNG + b"\x00" * (n - len(PNG))


# ---------------------------------------------------------------- AT2 body cap
def test_body_cap_only_the_attach_route_takes_6_mib(served, lens):
    app, rec, c = served
    _, opened = open_session(served, lens)
    data = big_png(media.MAX_FILE)                          # 4 MiB → 5.59 MiB of base64, under 6 MiB
    st, r = attach(c, opened["session"], data)
    assert st == 200, r
    over = b"x" * (server.MAX_BODY + 1)
    for route in ("/api/chat/send", "/api/chat/plan", "/api/run", "/api/chat/detach"):
        st, _, _ = c.post(route, over)
        assert st == 413, route
    # above 6 MiB: 413 before the body is read (only the headers are sent)
    st, hs, body = c.raw("POST", "/api/chat/attach", None,
                         {"Origin": f"http://{c.host}", "Content-Type": "application/json",
                          "Content-Length": str(server.ATTACH_BODY_MAX + 1)})
    assert st == 413 and b"larger than" in body
    assert server.ATTACH_BODY_MAX == 6 * 1024 * 1024 and server.MAX_BODY == 64 * 1024


# ---------------------------------------------------------------- AT3 attach refusals
def test_attach_refusals_and_the_written_file(served, lens):
    app, rec, c = served
    assert attach(c, "x" * 43, PNG)[0] == 403                     # no session
    _, opened = open_session(served, lens, {"attach_kinds": ["image"]})
    sid = opened["session"]
    st, r = c.jpost("/api/chat/attach", {"session": sid, "name": "a.png", "base64": "@@notbase64@@"})
    assert st == 400
    assert attach(c, sid, big_png(media.MAX_FILE + 1))[0] == 413
    st, r = attach(c, sid, b"just some text\n", "a.txt")
    assert st == 415 and "not a supported" in r["error"]
    st, r = attach(c, sid, WAV, "a.wav")
    assert st == 409 and "audio was not declared" in r["error"]
    for bad in ("a/b.png", "a\x00.png", "a\nb.png", "", "x" * 256):
        assert attach(c, sid, PNG, bad)[0] == 400, bad
    got = [attach(c, sid, PNG, f"p{i}.png") for i in range(4)]
    assert all(st == 200 for st, _ in got)
    st, r = attach(c, sid, PNG, "fifth.png")
    assert st == 409 and "at most 4" in r["error"]
    one = got[0][1]
    assert one["kind"] == "image" and one["type"] == "image/png" and one["bytes"] == len(PNG)
    assert one["sha256"] == hashlib.sha256(PNG).hexdigest() and one["name"] == "p0.png"
    assert len(one["id"]) == 32 and one["pending"] == 1 and got[3][1]["pending"] == 4
    sess = app.chat.session
    folder = Path(sess.folder)
    assert oct(folder.stat().st_mode & 0o777) == "0o700"
    files = sorted((folder / "att").iterdir())
    assert len(files) == 4 and all(f.name.startswith("att-") and f.suffix == ".png" for f in files)
    assert all(oct(f.stat().st_mode & 0o777) == "0o600" for f in files)
    assert all("p0" not in f.name for f in files)                 # the server picks the name, never the page
    st, r = c.jpost("/api/chat/detach", {"session": sid, "id": one["id"]})
    assert st == 200 and len(list((folder / "att").iterdir())) == 3
    assert c.jpost("/api/chat/detach", {"session": sid, "id": one["id"]})[0] == 404
    assert rec.started == []


# ---------------------------------------------------------------- AT4 consent
def test_plan_confirm_and_sends_carry_the_media_options(served, lens):
    app, rec, c = served
    answer(rec)
    plan, opened = open_session(served, lens, {"audio_out": True, "voice": "verse"})
    cap = rec.captures[0]
    assert "--attach-kinds=image,audio" in cap and "--audio-out" in cap and "--voice=verse" in cap
    assert "--max-input-bytes=8388608" in cap                     # the default with kinds
    assert rec.captures[1] == cap                                  # confirm re-plans the same argv
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "hi"})
    assert st == 200, r
    wait(c, r["job"])
    args = rec.started[0]
    for opt in ("--attach-kinds=image,audio", "--audio-out", "--voice=verse", "--max-input-bytes=8388608"):
        assert opt in args
    assert any(a.startswith("--out-dir=") and a.endswith("/audio") for a in args)


def test_settings_media_checked_and_defaults(served, lens):
    app, rec, c = served
    seed(lens)
    for bad in ({"attach_kinds": ["video"]}, {"attach_kinds": "image"}, {"attach_kinds": ["image", "image"]},
                {"audio_out": "yes"}, {"voice": "Bad Voice"}, {"voice": "alloy"},          # voice needs audio_out
                {"max_input_bytes": 1023}, {"max_input_bytes": 8388609}):
        st, r = c.jpost("/api/chat/plan", {"model_id": PID, "settings": bad})
        assert st == 400, bad
    assert rec.captures == []
    assert chatflows.settings_of({})["max_input_bytes"] == 65536
    assert chatflows.settings_of({"attach_kinds": ["audio"]})["max_input_bytes"] == 8 * 1024 * 1024
    assert chatflows.settings_of({"attach_kinds": ["audio", "image"]})["attach_kinds"] == ("image", "audio")


def test_changed_kinds_after_confirm_need_a_new_plan(served, lens):
    app, rec, c = served
    _, opened = open_session(served, lens, {"attach_kinds": ["image"]})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "hi", "settings": {"attach_kinds": ["audio"]}})
    assert st == 400                                               # a send never carries settings
    assert attach(c, opened["session"], WAV, "a.wav")[0] == 409
    rec.on_plan(plan_doc(5))
    st, doc = c.jpost("/api/chat/plan", {"model_id": PID, "settings": {"attach_kinds": ["audio"]}})
    assert st == 200 and "--attach-kinds=audio" in rec.captures[-1]


def test_cost_text_of_a_media_plan_says_media_is_not_priced():
    from mll_gui.flows import cost_text
    assert cost_text(plan_doc(media_unpriced=True)) == "no estimate: media is not priced"


# ---------------------------------------------------------------- AT5 send
def test_over_size_turn_refused_before_any_run(served, lens):
    app, rec, c = served
    answer(rec)
    _, opened = open_session(served, lens)
    sid = opened["session"]
    ids = [attach(c, sid, big_png(3 * 1024 * 1024), f"p{i}.png")[1]["id"] for i in range(2)]
    st, r = c.jpost("/api/chat/send", {"session": sid, "text": "two big ones", "attachments": ids})
    assert st == 409 and "over max input bytes" in r["error"] and r["needs"] > 8 * 1024 * 1024
    assert rec.started == [] and app.chat.session.remaining == 5
    assert len(app.chat.session.pending) == 2 and len(list(Path(app.chat.session.folder, "att").iterdir())) == 2


def test_send_with_files_then_files_deleted_and_the_note_replayed(served, lens):
    app, rec, c = served
    seen = []

    def held(job):
        hist = next(a.split("=", 1)[1] for a in job.args if a.startswith("--history="))
        seen.append(Path(hist).read_text())
        files = [a.split("=", 1)[1] for a in job.args if a.startswith("--attach=")]
        assert all(os.path.isfile(f) for f in files)
    rec.on_launch = held
    answer(rec)
    _, opened = open_session(served, lens)
    sid = opened["session"]
    a1, a2 = attach(c, sid, PNG, "x.png")[1], attach(c, sid, WAV, "y.wav")[1]
    st, r = c.jpost("/api/chat/send", {"session": sid, "text": "look", "attachments": [a1["id"], a2["id"]]})
    assert st == 200, r
    d = wait(c, r["job"])
    assert d["result"]["reply"] == "ok"
    files = [a.split("=", 1)[1] for a in rec.started[0] if a.startswith("--attach=")]
    assert len(files) == 2 and not any(os.path.exists(f) for f in files)
    sess = app.chat.session
    assert sess.pending == {}
    lines = [json.loads(x) for x in Path(sess.path).read_text().splitlines()]
    user = next(e for e in lines if e["role"] == "user")
    assert user["media"] == [{"kind": "image", "type": "image/png", "bytes": len(PNG), "sha256": a1["sha256"]},
                             {"kind": "audio", "type": "audio/wav", "bytes": len(WAV), "sha256": a2["sha256"]}]
    st, r = c.jpost("/api/chat/send", {"session": sid, "text": "again"})
    wait(c, r["job"])
    from modellens import chat as cm
    h = cm.read_history(next(a.split("=", 1)[1] for a in rec.started[1] if a.startswith("--history=")), 1 << 23) \
        if os.path.exists(sess.path) else None
    assert h is not None and "[attachment not resent: image/png" in h.messages[0]["content"]
    assert not any(a.startswith("--attach=") for a in rec.started[1])


def test_files_deleted_after_a_failed_run(served, lens):
    app, rec, c = served
    rec.job_code = 1
    rec.job_doc = None
    _, opened = open_session(served, lens)
    sid = opened["session"]
    a = attach(c, sid, PNG)[1]
    st, r = c.jpost("/api/chat/send", {"session": sid, "text": "x", "attachments": [a["id"]]})
    d = wait(c, r["job"])
    assert d["result"] is None
    f = next(x.split("=", 1)[1] for x in rec.started[0] if x.startswith("--attach="))
    assert not os.path.exists(f) and app.chat.session.pending == {}


def test_exit_1_with_a_reply_counts_as_answered(served, lens):
    app, rec, c = served
    rec.job_code = 1
    rec.job_lines = [("err", "Error: audio not saved: --out-dir x is a symlink; nothing sent")]

    def audio(job, out):
        return [{"kind": "audio", "type": "audio/wav", "bytes": len(WAV), "sha256": hashlib.sha256(WAV).hexdigest(),
                 "saved": None}]
    answer(rec, audio=audio, requests=1)
    _, opened = open_session(served, lens, {"audio_out": True})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "speak"})
    d = wait(c, r["job"])
    assert d["chat"]["remaining"] == 4 and d["chat"]["turns"] == 1
    assert "audio not saved" in d["chat_error"]
    lines = [json.loads(x) for x in Path(app.chat.session.path).read_text().splitlines()]
    asst = next(e for e in lines if e["role"] == "assistant")
    assert asst["media"] == [{"kind": "audio", "type": "audio/wav", "bytes": len(WAV),
                              "sha256": hashlib.sha256(WAV).hexdigest()}]


def test_detach_of_a_file_in_a_running_send_is_409(served, lens):
    app, rec, c = served
    answer(rec)
    rec.hold = True
    _, opened = open_session(served, lens)
    sid = opened["session"]
    a = attach(c, sid, PNG)[1]
    st, r = c.jpost("/api/chat/send", {"session": sid, "text": "x", "attachments": [a["id"]]})
    assert st == 200
    st, d = c.jpost("/api/chat/detach", {"session": sid, "id": a["id"]})
    assert st == 409
    st, d = c.jpost("/api/chat/send", {"session": sid, "text": "y", "attachments": [a["id"]]})
    assert st == 409
    rec.release(0)
    wait(c, r["job"])
    assert app.chat.session.pending == {}


def test_send_attachment_ids_checked(served, lens):
    app, rec, c = served
    answer(rec)
    _, opened = open_session(served, lens)
    sid = opened["session"]
    for bad in ("x", ["0" * 32], [1], ["a"] * 5):
        st, _ = c.jpost("/api/chat/send", {"session": sid, "text": "x", "attachments": bad})
        assert st in (400, 404), bad
    assert rec.started == []


# ---------------------------------------------------------------- AT6 audio
def _wav_writer(name_fn=None, data=WAV, link=False, report=None):
    def audio(job, out):
        sha = hashlib.sha256(data).hexdigest()
        name = name_fn(sha) if name_fn else media.out_name(data)
        if name and "/" not in name and ".." not in name:
            p = Path(out) / name
            if link:
                (Path(out) / "real.wav").write_bytes(data)
                os.symlink(Path(out) / "real.wav", p)
            else:
                p.write_bytes(data)
        return [{"kind": "audio", "type": "audio/wav", "bytes": len(data), "sha256": report or sha, "saved": name}]
    return audio


@pytest.mark.parametrize("kw", [{"name_fn": lambda s: "../x.wav"}, {"name_fn": lambda s: "a/b.wav"},
                                {"link": True}, {"data": PNG}, {"report": "0" * 64},
                                {"name_fn": lambda s: "x.wav"}])
def test_bad_saved_values_get_no_token(served, lens, kw):
    app, rec, c = served
    answer(rec, audio=_wav_writer(**kw))
    _, opened = open_session(served, lens, {"audio_out": True})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "speak"})
    d = wait(c, r["job"])
    assert d["chat"].get("audio", []) == [] and app.chat.audio == {}


def test_audio_served_whole_and_by_one_range(served, lens):
    app, rec, c = served
    answer(rec, audio=_wav_writer())
    _, opened = open_session(served, lens, {"audio_out": True})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "speak"})
    d = wait(c, r["job"])
    (a,) = d["chat"]["audio"]
    assert a["bytes"] == len(WAV) and a["sha256"] == hashlib.sha256(WAV).hexdigest()
    url = f"/api/chat/audio/{a['token']}"
    assert opened["session"] not in url and len(a["token"]) == 32
    st, hs, body = c.get(url)
    assert st == 200 and body == WAV
    assert hs["content-type"] == "audio/wav" and hs["accept-ranges"] == "bytes"
    assert hs["content-disposition"] == f'inline; filename="{a["name"]}"'
    assert hs["content-security-policy"] == server.CSP and hs["x-content-type-options"] == "nosniff"
    n = len(WAV)
    for rng, lo, hi in (("bytes=0-1", 0, 1), ("bytes=10-", 10, n - 1), ("bytes=-5", n - 5, n - 1),
                        (f"bytes=4-{n + 100}", 4, n - 1)):
        st, hs, body = c.get(url, {"Range": rng})
        assert st == 206 and body == WAV[lo:hi + 1], rng
        assert hs["content-range"] == f"bytes {lo}-{hi}/{n}"
    for rng in ("bytes=0-1,4-5", f"bytes={n}-", "bytes=5-2", "bytes=-0", "bytes=x-y"):
        st, hs, _ = c.get(url, {"Range": rng})
        assert st == 416 and hs["content-range"] == f"bytes */{n}", rng
    assert c.get(url, {"Origin": "http://evil.example"})[0] == 403
    assert c.get("/api/chat/audio/" + "A" * 32)[0] == 404
    folder = app.chat.session.folder
    c.jpost("/api/chat/stop", {"session": opened["session"]})
    assert not os.path.exists(folder) and app.chat.audio == {}
    assert c.get(url)[0] == 404


def test_session_end_removes_the_folder_with_pending_files(served, lens):
    app, rec, c = served
    _, opened = open_session(served, lens)
    attach(c, opened["session"], PNG)
    folder = app.chat.session.folder
    assert os.path.isdir(folder)
    open_session(served, lens)                                     # a new session ends the old one
    assert not os.path.exists(folder)
    folder2 = app.chat.session.folder
    app.chat.close()
    assert not os.path.exists(folder2)


# ---------------------------------------------------------------- fixes
def test_last_request_audio_turn_keeps_its_audio_until_stop(served, lens):
    """M1: a session that runs out of requests on an audio turn is spent, not ended: further sends 409 (nothing run),
    the audio stays playable until Stop."""
    app, rec, c = served
    answer(rec, audio=_wav_writer())
    _, opened = open_session(served, lens, {"audio_out": True, "max_requests": 1})
    sid = opened["session"]
    st, r = c.jpost("/api/chat/send", {"session": sid, "text": "speak"})
    d = wait(c, r["job"])
    assert d["chat"]["remaining"] == 0 and d["chat"]["ended"] is None and d["chat"]["spent"]
    (a,) = d["chat"]["audio"]
    url = f"/api/chat/audio/{a['token']}"
    st, _, body = c.get(url)
    assert st == 200 and body == WAV
    st, r2 = c.jpost("/api/chat/send", {"session": sid, "text": "more"})
    assert st == 409 and "spent" in r2["error"] and len(rec.started) == 1
    assert attach(c, sid, PNG)[0] == 409
    assert c.get(url)[0] == 200                                    # a refused send keeps it
    folder = app.chat.session.folder
    assert c.jpost("/api/chat/stop", {"session": sid})[0] == 200
    assert c.get(url)[0] == 404 and not os.path.exists(folder)


def test_spent_session_audio_goes_at_expiry(served, lens):
    app, rec, c = served
    answer(rec, audio=_wav_writer())
    _, opened = open_session(served, lens, {"audio_out": True, "max_requests": 1})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "speak"})
    (a,) = wait(c, r["job"])["chat"]["audio"]
    folder = app.chat.session.folder
    base = app.chat.clock()
    app.chat.clock = lambda: base + chatflows.IDLE_TTL + 1
    assert c.get(f"/api/chat/audio/{a['token']}")[0] == 404
    assert app.chat.session is None and not os.path.exists(folder)


def test_text_turn_without_audio_still_ends_at_the_last_request(served, lens):
    app, rec, c = served
    answer(rec)
    _, opened = open_session(served, lens, {"max_requests": 1})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "x"})
    d = wait(c, r["job"])
    assert d["chat"]["ended"] and app.chat.session is None


def test_range_header_edge_cases(served, lens):
    """m1: an over-long digit run is 416 (never a 500); the unit matches case-insensitively."""
    app, rec, c = served
    answer(rec, audio=_wav_writer())
    _, opened = open_session(served, lens, {"audio_out": True})
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "speak"})
    (a,) = wait(c, r["job"])["chat"]["audio"]
    url = f"/api/chat/audio/{a['token']}"
    for rng in ("bytes=" + "9" * 5000 + "-", "bytes=0-" + "9" * 5000, "bytes=-" + "9" * 5000):
        st, hs, _ = c.get(url, {"Range": rng})
        assert st == 416, rng[:20]
    st, hs, body = c.get(url, {"Range": "Bytes=0-1"})
    assert st == 206 and body == WAV[:2]


def test_send_after_a_concurrent_stop_runs_nothing(served, lens, monkeypatch):
    """m2: the session is re-checked under the lock before the child starts."""
    app, rec, c = served
    answer(rec)
    _, opened = open_session(served, lens)
    sess = app.chat.session
    real = app.chat._profile

    def stop_meanwhile(pid):
        app.chat._end(sess, "stopped")
        return real(pid)
    monkeypatch.setattr(app.chat, "_profile", stop_meanwhile)
    st, r = c.jpost("/api/chat/send", {"session": opened["session"], "text": "x"})
    assert st == 403 and rec.started == []


def test_frame_margin_only_with_files(served, lens):
    """m3: a text-only turn is sized without the 4 KiB margin; a turn with files gets it."""
    app, rec, c = served
    _, opened = open_session(served, lens, {"attach_kinds": []})
    sess = app.chat.session
    size = os.path.getsize(sess.path)
    assert app.chat._turn_size(sess, "hi", []) == len(json.dumps("hi")) + size
    _, opened = open_session(served, lens)
    sess = app.chat.session
    a = attach(c, opened["session"], PNG)[1]
    assert app.chat._turn_size(sess, "hi", [a["id"]]) == \
        chatflows.b64_len(len(PNG)) + len(json.dumps("hi")) + os.path.getsize(sess.path) + chatflows.FRAME_MARGIN
