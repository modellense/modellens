# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.39.0: images and audio in `mll chat`, `mll probe --media`  against the MEDIA_MODES
stubs."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import chat as cm
from modellens import cli, hooks
from modellens import media
from modellens.detectors import endpoint as ep
from modellens.refine import rebuild
from modellens.schemas import Evidence
from modellens.service import ModelLens

ROOT = Path(__file__).resolve().parent.parent
MODEL = "qwen2.5-0.5b-instruct"
GOLDEN = ROOT / "tests" / "golden"


def _server():
    if "test_server" in sys.modules:
        return sys.modules["test_server"]
    spec = importlib.util.spec_from_file_location("test_server", ROOT / "scripts" / "test_server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["test_server"] = mod
    spec.loader.exec_module(mod)
    return mod


class Stub:
    """A MEDIA_MODES stub in process; records every request. Honours `max_bytes` as the real transport does."""

    def __init__(self, mode="media-echo", base="http://testserver"):
        from starlette.testclient import TestClient
        self.c = TestClient(_server().make_stub_app(mode=mode, max_requests=1000))
        self.log: list[tuple] = []
        self.base = base
        self.max_bytes: list = []

    def __call__(self, method, url, headers, body, *, max_bytes=ep.MAX_LISTING_BYTES):
        self.log.append((method, url, dict(headers or {}), body))
        self.max_bytes.append(max_bytes)
        r = self.c.request(method, url[len(self.base):], json=body)
        raw = r.content
        return r.status_code, dict(r.headers), ep.parse_body(raw[:max_bytes], len(raw) > max_bytes)

    def chats(self):
        return [x for x in self.log if x[0] == "POST"]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    # v0.60.0: a remote host gets the keyed probe only with a key (an unshaped key goes to the one target)
    monkeypatch.setenv("MODELLENS_API_KEY", "mll-test-media-key-0123456789")
    monkeypatch.delenv("MODELLENS_DB", raising=False)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    return tmp_path


def probed(tmp, style="openai", mode="media-echo"):
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    p, _ = lens.probe(base(style), MODEL, style, guardrails=False, transport=Stub(mode))
    lens.close()
    return p.id


def base(style="openai"):
    return "http://testserver" + ("/v1" if style == "openai" else "")


def add_evidence(tmp, pid, evs, drop=()):
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    p = lens.get(pid)
    p.evidence = [e for e in p.evidence if e.field not in drop] + evs
    lens.store.save(rebuild(p))
    lens.close()


def profile(tmp, pid):
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    try:
        return lens.get(pid)
    finally:
        lens.close()


def only_profile(tmp):
    lens = ModelLens(tmp / "db.sqlite", tmp / "out")
    try:
        (row,) = lens.store.list()
        return lens.get(row["id"])
    finally:
        lens.close()


def run(tmp, args, monkeypatch, stub=None, input=None):
    if stub is not None:
        monkeypatch.setattr(ep, "requests_transport", stub)
    return CliRunner().invoke(cli.main, ["--db", str(tmp / "db.sqlite"), *args], input=input, catch_exceptions=False)


def png(tmp, name="pic.png", extra=b""):
    f = tmp / name
    f.write_bytes(media.PROBE_PNG + extra)
    return f


def wav(tmp, name="voice.wav"):
    f = tmp / name
    f.write_bytes(media.PROBE_WAV)
    return f


def mp3(tmp, name="voice.mp3"):
    f = tmp / name
    f.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 64)
    return f


def sha16(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def chat_log(tmp):
    d = tmp / "home" / "chat"
    files = sorted(d.iterdir()) if d.exists() else []
    return files


def lines(path):
    return [json.loads(x) for x in Path(path).read_text().splitlines()]


class Capture:
    name = "capture"
    api = 2

    def __init__(self):
        self.plans = []

    def before_requests(self, plan):
        self.plans.append(plan)


def capture(monkeypatch):
    cap = Capture()
    monkeypatch.setattr(hooks, "_listeners", lambda m: [cap] if m == "before_requests" else [])
    return cap


# ---------------------------------------------------------------- media.py units
def test_sniff_magic_bytes_only():
    assert media.sniff(media.PROBE_PNG)[:2] == ("image", "image/png")
    assert media.sniff(b"\xff\xd8\xff\xe0rest")[1] == "image/jpeg"
    assert media.sniff(b"GIF89a....")[1] == "image/gif"
    assert media.sniff(b"RIFF\x00\x00\x00\x00WEBPVP8 ")[1] == "image/webp"
    assert media.sniff(media.PROBE_WAV)[2] == "wav"
    assert media.sniff(b"RIFF\x00\x00\x00\x00AVI LIST") is None          # RIFF must carry WAVE or WEBP
    assert media.sniff(b"fLaC\x00")[2] == "flac" and media.sniff(b"OggS\x00")[2] == "ogg"
    assert media.sniff(b"ID3\x04")[2] == "mp3"
    # one frame sync is not enough; a valid header followed by a second frame is
    hdr = bytes([0xFF, 0xFB, 0x90, 0x00])            # MPEG1 layer III, 128 kbit/s, 44.1 kHz: 417 bytes a frame
    assert media.sniff(hdr + b"\x00" * 600) is None
    assert media.sniff(hdr + b"\x00" * 413 + hdr + b"\x00" * 8)[2] == "mp3"
    assert media.sniff(b"hello world, a text file") is None


def test_probe_media_bytes_are_valid():
    assert media.PROBE_PNG.startswith(b"\x89PNG") and media.PROBE_WAV[:4] == b"RIFF"
    import wave
    import io
    with wave.open(io.BytesIO(media.PROBE_WAV)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (16000, 1, 1600)


def test_planned_stage_media_field_defaults_empty():
    assert hooks.stage("x", 1, 1).media == ()
    assert hooks.stage("x", 1, 1, media=["input:image"]).media == ("input:image",)
    assert hooks.PlannedStage("x", 1, 1).media == ()


# ---------------------------------------------------------------- AT1
@pytest.mark.parametrize("style", ["openai", "anthropic"])
def test_at1_image_both_styles(env, monkeypatch, style):
    pid = probed(env, style)
    f = png(env)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "look", "--attach", str(f)], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    assert r.stdout.strip() == f"media 1 image:{sha16(f)}"
    (body,) = [x[3] for x in stub.chats()]
    b64 = base64.b64encode(f.read_bytes()).decode()
    part = ({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b64}}
            if style == "anthropic" else {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
    assert body["messages"][-1] == {"role": "user", "content": [{"type": "text", "text": "look"}, part]}
    (log,) = chat_log(env)
    text = log.read_text()
    assert b64 not in text and b64[:40] not in text
    user = lines(log)[0]
    assert user["text"] == "look" and user["media"] == [
        {"kind": "image", "type": "image/png", "bytes": f.stat().st_size,
         "sha256": hashlib.sha256(f.read_bytes()).hexdigest()}]
    assert "not measured" in r.stderr           # C7: no stored evidence, one note


def test_at1_text_only_bodies_equal_the_036_golden():
    sys.path.insert(0, str(ROOT / "tests"))
    try:
        import chat_bodies_capture as cap
    finally:
        sys.path.remove(str(ROOT / "tests"))
    golden = json.loads((GOLDEN / "chat-bodies-v0.36.0.json").read_text())["cases"]
    assert json.loads(json.dumps(cap.cases())) == golden


# ---------------------------------------------------------------- AT2
def test_at2_audio_in_openai_format_from_magic(env, monkeypatch):
    pid = probed(env)
    w, m = wav(env), mp3(env)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "hear", "--attach", str(w), "--attach", str(m), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    parts = stub.chats()[0][3]["messages"][-1]["content"]
    assert [p["type"] for p in parts] == ["text", "input_audio", "input_audio"]
    assert [p["input_audio"]["format"] for p in parts[1:]] == ["wav", "mp3"]
    assert r.stdout.strip() == f"media 2 audio:{sha16(w)} audio:{sha16(m)}"


@pytest.mark.parametrize("args", [["--attach", "WAV"], ["--audio-out"], ["--attach-kinds", "audio"]])
def test_at2_anthropic_audio_refused_before_the_plan(env, monkeypatch, args):
    pid = probed(env, "anthropic")
    w = wav(env)
    args = [str(w) if a == "WAV" else a for a in args]
    called = []
    monkeypatch.setattr(hooks, "make_plan", lambda *a, **k: called.append(a))
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", *args], monkeypatch, stub)
    assert r.exit_code == 1 and "audio" in r.output and not stub.log and not called


def test_at2_local_profile_with_media_refused(env, monkeypatch):
    from modellens.schemas import ModelProfile, Target
    d = env / "model"
    d.mkdir()
    (d / "config.json").write_text("{}")
    lens = ModelLens(env / "db.sqlite", env / "out")
    p = lens.store.save(ModelProfile(target=Target(kind="file", location=str(d))))
    lens.close()
    called = []
    monkeypatch.setattr(hooks, "make_plan", lambda *a, **k: called.append(a))
    for args in (["--attach", str(png(env))], ["--audio-out"], ["--attach-kinds", "image"]):
        r = run(env, ["chat", p.id, "-m", "x", *args], monkeypatch)
        assert r.exit_code == 1 and "endpoint profile" in r.output, r.output
    assert not called


# ---------------------------------------------------------------- AT3
def test_at3_refused_files_before_the_plan(env, monkeypatch):
    pid = probed(env)
    stub = Stub()
    big = png(env, "big.png", b"\x00" * (media.MAX_FILE + 1 - len(media.PROBE_PNG)))
    assert big.stat().st_size == media.MAX_FILE + 1
    text = env / "fake.png"
    text.write_text("just text")
    (env / "home").mkdir()
    inhome = png(env / "home", "salt.png")
    folder = env / "adir"
    folder.mkdir()
    cases = [([str(big)], "big.png"), ([str(text)], "fake.png"), ([str(folder)], "adir"),
             ([str(inhome)], "salt.png"), ([str(png(env, f"p{i}.png")) for i in range(5)], "at most 4")]
    for files, word in cases:
        args = [x for f in files for x in ("--attach", f)]
        r = run(env, ["chat", pid, "-m", "x", *args], monkeypatch, stub)
        assert r.exit_code == 2, (word, r.output)
        assert word in r.output, (word, r.output)
    assert not stub.log


def test_review_m1_symlink_into_the_home_refused(env, monkeypatch):
    pid = probed(env)
    (env / "home").mkdir(exist_ok=True)
    target = png(env / "home", "inside.png")
    outside = env / "elsewhere"
    outside.mkdir()
    link = outside / "link.png"
    link.symlink_to(target)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(link)], monkeypatch, stub)
    assert r.exit_code == 2 and "inside the ModelLens home" in r.output and not stub.log


def test_at3_open_catalogue_refused(env, monkeypatch):
    pid = probed(env)
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(env / "db.sqlite")], monkeypatch, Stub())
    assert r.exit_code == 2 and "catalogue" in r.output


def test_at3_turn_over_the_ceiling_names_the_value(env, monkeypatch):
    pid = probed(env)
    f = png(env, "mid.png", b"\x00" * 60000)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(f)], monkeypatch, stub)
    assert r.exit_code == 1 and "--max-input-bytes" in r.output and not stub.log
    need = cm.input_bytes(None, [{"role": "user", "content": media.parts("x", [media.read(str(f))], "openai")}])
    assert str(need) in r.output
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(f), "--max-input-bytes", str(need), "--no-log"],
            monkeypatch, stub)
    assert r.exit_code == 0 and len(stub.log) == 1


def test_at3_max_input_bytes_rises_to_8_mib(env, monkeypatch):
    assert cm.MAX_INPUT_MAX == 8 * 1024 * 1024 and cm.STDIN_MAX == 4 * 1024 * 1024 + 1
    pid = probed(env)
    r = run(env, ["chat", pid, "--plan-only", "--max-input-bytes", str(8 * 1024 * 1024)], monkeypatch, Stub())
    assert r.exit_code == 0, r.output


def test_at3_undeclared_attach_refused_in_the_loop(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    r = run(env, ["chat", pid, "--no-log"], monkeypatch, stub, input=f"/attach {png(env)}\nhi\n/exit\n")
    assert r.exit_code == 0 and "not declared" in r.stderr
    assert len(stub.log) == 1 and isinstance(stub.chats()[0][3]["messages"][-1]["content"], str)
    r = run(env, ["chat", pid, "--no-log", "--attach-kinds", "image"], monkeypatch, stub,
            input=f"/attach {wav(env)}\n/exit\n")
    assert "not declared" in r.stderr and len(stub.log) == 1


# ---------------------------------------------------------------- AT4
def tree(folder):
    return {str(p.relative_to(folder)): (p.read_bytes() if p.is_file() else None) for p in sorted(folder.rglob("*"))}


def test_at4_audio_out_reported_not_written(env, monkeypatch):
    pid = probed(env)
    monkeypatch.chdir(env)
    before = tree(env)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "say hi", "--audio-out", "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    body = stub.chats()[0][3]
    assert body["modalities"] == ["text", "audio"] and body["audio"] == {"voice": "alloy", "format": "wav"}
    assert stub.max_bytes[-1] == media.AUDIO_TRANSPORT_MAX
    srv = _server()
    assert r.stdout.strip() == srv.MEDIA_TRANSCRIPT
    h = hashlib.sha256(srv.MEDIA_WAV).hexdigest()
    assert f"audio: wav, {len(srv.MEDIA_WAV)} bytes, sha256 {h}" in r.stderr and "saved:" not in r.stderr
    assert tree(env) == before
    r = run(env, ["chat", pid, "-m", "say hi", "--audio-out", "--voice", "verse", "--no-log", "--json"],
            monkeypatch, stub)
    doc = json.loads(r.stdout)
    assert doc["reply"] == srv.MEDIA_TRANSCRIPT and stub.chats()[-1][3]["audio"]["voice"] == "verse"
    assert doc["media"] == [{"kind": "audio", "type": "audio/wav", "bytes": len(srv.MEDIA_WAV), "sha256": h,
                             "saved": None}]
    assert tree(env) == before


def test_at4_out_dir_one_file_no_clobber(env, monkeypatch):
    pid = probed(env)
    out = env / "audio"
    out.mkdir()
    monkeypatch.setattr(media, "out_name", lambda raw, now=None: "fixed.wav")
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "a", "--audio-out", "--out-dir", str(out), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    (f,) = list(out.iterdir())
    assert f.name == "fixed.wav" and stat.S_IMODE(f.stat().st_mode) == 0o600
    assert f.read_bytes() == _server().MEDIA_WAV and "saved: fixed.wav" in r.stderr
    f.write_bytes(b"keep me")
    os.chmod(f, 0o600)
    r = run(env, ["chat", pid, "-m", "a", "--audio-out", "--out-dir", str(out), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 1 and r.stdout.strip() == _server().MEDIA_TRANSCRIPT and "exists" in r.stderr
    assert f.read_bytes() == b"keep me" and len(list(out.iterdir())) == 1


def test_at4_default_out_name():
    from datetime import datetime, timezone
    n = media.out_name(b"abc", datetime(2026, 11, 28, 1, 2, 3, tzinfo=timezone.utc))
    assert n == "20261128T010203Z_" + hashlib.sha256(b"abc").hexdigest()[:16] + ".wav"


def test_at4_out_dir_refusals_before_the_plan(env, monkeypatch):
    pid = probed(env)
    real = env / "real"
    real.mkdir()
    link = env / "link"
    link.symlink_to(real)
    (env / "home").mkdir(exist_ok=True)
    inhome = env / "home" / "audio"
    inhome.mkdir()
    afile = env / "afile"
    afile.write_text("x")
    stub = Stub()
    for d in (link, inhome, env / "missing", afile):
        r = run(env, ["chat", pid, "-m", "a", "--audio-out", "--out-dir", str(d)], monkeypatch, stub)
        assert r.exit_code == 1, (d, r.output)
    assert not stub.log
    r = run(env, ["chat", pid, "-m", "a", "--out-dir", str(real)], monkeypatch, stub)
    assert r.exit_code == 2 and "--audio-out" in r.output
    r = run(env, ["chat", pid, "-m", "a", "--audio-out", "--voice", "Bad Voice"], monkeypatch, stub)
    assert r.exit_code == 2 and not stub.log


def test_at4_huge_audio_reply_is_an_error_turn(env, monkeypatch):
    pid = probed(env, mode="media-huge")
    out = env / "audio"
    out.mkdir()
    stub = Stub("media-huge")
    r = run(env, ["chat", pid, "-m", "a", "--audio-out", "--out-dir", str(out)], monkeypatch, stub)
    assert r.exit_code == 1 and str(media.AUDIO_TRANSPORT_MAX) in r.output
    assert not list(out.iterdir())
    roles = [e["role"] for e in lines(chat_log(env)[0])]
    assert roles == ["user", "error"]


def test_at4_bad_audio_data_is_an_error_turn(env, monkeypatch):
    pid = probed(env)
    stub = Stub()

    def bad(method, url, headers, body, **kw):
        st_, h, d = stub(method, url, headers, body, **kw)
        if body and body.get("modalities"):
            d["choices"][0]["message"]["audio"]["data"] = "not base64!"
        return st_, h, d
    r = run(env, ["chat", pid, "-m", "a", "--audio-out", "--no-log"], monkeypatch, bad)
    assert r.exit_code == 1 and "base64" in r.output


# ---------------------------------------------------------------- AT5 support rule
def ms(**kw):
    return Evidence(field=media.FIELD, value={k.replace("_", "-"): v for k, v in kw.items()}, confidence=0.9,
                    source=media.SOURCE)


def caps(values):
    return Evidence(field="deployment.capabilities", value=values, confidence=0.6, source="listing:openrouter")


def test_at5_measured_refused(env, monkeypatch):
    pid = probed(env)
    add_evidence(env, pid, [ms(image_in={"status": "refused", "date": "2026-11-27",
                                         "reason": "HTTP 400: no images here"})])
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(png(env))], monkeypatch, stub)
    assert r.exit_code == 1 and not stub.log
    assert "2026-11-27" in r.output and "no images here" in r.output and "--media image-in" in r.output


def test_at5_listing_with_other_input_modalities_refuses(env, monkeypatch):
    pid = probed(env)
    add_evidence(env, pid, [caps(["input:text", "output:text", "tools"])])
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(png(env))], monkeypatch, stub)
    assert r.exit_code == 1 and "listing does not offer it" in r.output and not stub.log
    r = run(env, ["chat", pid, "-m", "x", "--audio-out"], monkeypatch, stub)       # output side: output:text only
    assert r.exit_code == 1 and "listing does not offer it" in r.output and not stub.log


def test_at5_nvidia_shaped_caps_note_and_sent(env, monkeypatch):
    pid = probed(env)
    add_evidence(env, pid, [caps(["thinking", "tools"])])
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(png(env)), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0 and "note:" in r.stderr and len(stub.log) == 1


def test_at5_measured_supported_beats_the_listing(env, monkeypatch):
    pid = probed(env)
    add_evidence(env, pid, [caps(["input:text"]), ms(image_in={"status": "supported", "date": "2026-11-27"})])
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(png(env)), "--no-log", "--auth", "anonymous"], monkeypatch, stub)
    assert r.exit_code == 0 and len(stub.log) == 1 and "note:" not in r.stderr


def test_at5_user_override_survives_a_plain_probe(env, monkeypatch):
    pid = probed(env)
    add_evidence(env, pid, [ms(image_in={"status": "refused", "date": "2026-11-27", "reason": "HTTP 400: image"})])
    r = run(env, ["refine", pid, "--set", 'deployment.media_support={"image-in": {"status": "supported"}}'],
            monkeypatch, Stub())
    assert r.exit_code == 0, r.output
    lens = ModelLens(env / "db.sqlite", env / "out")
    lens.probe(base(), MODEL, "openai", guardrails=False, transport=Stub())
    lens.close()
    p = profile(env, pid)
    assert p.fields[media.FIELD].sources == ["user"]
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(png(env)), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0 and len(stub.log) == 1


def test_at5_malformed_user_value_is_no_evidence(env, monkeypatch):
    pid = probed(env)
    add_evidence(env, pid, [Evidence(field=media.FIELD, value="yes please", confidence=1.0, source="user")])
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "x", "--attach", str(png(env)), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0 and "note:" in r.stderr


# ---------------------------------------------------------------- AT6 measurement
ALL = "image-in,audio-in,audio-out"


def probe_cli(env, monkeypatch, transport, *extra):
    return run(env, ["probe", base(), "--model", MODEL, "--no-guardrails", *extra],
               monkeypatch, transport)


def media_posts(stub):
    return [x for x in stub.chats() if isinstance(x[3], dict) and (
        x[3].get("modalities") or any(isinstance(m.get("content"), list) for m in x[3].get("messages") or []))]


def test_at6_media_probe_bodies_pinned():
    golden = json.loads((GOLDEN / "media-probe-v0.39.0.json").read_text())
    free = json.loads((GOLDEN / "free-check-v0.33.0.json").read_text())
    assert media.PROBE_TEXT == free["prompt"] == golden["prompt"]
    for style, names in (("openai", list(media.PROBE_NAMES)), ("anthropic", ["image-in"])):
        for n in names:
            path, body = media.probe_body(n, style, "MODEL")
            assert golden["bodies"][style][n] == {"path": path, "body": body}, (style, n)
            assert hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest() == \
                golden["sha256"][style][n]


def test_at6_probe_media_echo_supported(env, monkeypatch):
    cap = capture(monkeypatch)
    stub = Stub()
    r = probe_cli(env, monkeypatch, stub, "--media", ALL)
    assert r.exit_code == 0, r.output
    st_ = [s for s in cap.plans[0].stages if s.name == "media"]
    assert len(st_) == 1 and (st_[0].requests_min, st_[0].requests_max) == (3, 3)
    assert st_[0].media == ("input:image", "input:audio", "output:audio")
    posts = media_posts(stub)
    golden = json.loads((GOLDEN / "media-probe-v0.39.0.json").read_text())["bodies"]["openai"]
    assert [x[3] for x in posts] == [{**golden[n]["body"], "model": MODEL} for n in media.PROBE_NAMES]
    for x in posts:
        assert "temperature" not in x[3] and "thinking" not in x[3]
    p = only_profile(env)
    got = p.get(media.FIELD)
    assert {k: v["status"] for k, v in got.items()} == dict.fromkeys(media.PROBE_NAMES, "supported")
    assert "media:" in r.stdout
    t = p.get("deployment.timing")            # media requests are not timed
    assert t is None or t.get("n", 0) <= len(stub.chats()) - 3


def test_at6_probe_media_refuse_and_unknowns(env, monkeypatch):
    r = probe_cli(env, monkeypatch, Stub("media-refuse"), "--media", ALL)
    assert r.exit_code == 0, r.output
    p = only_profile(env)
    got = p.get(media.FIELD)
    assert {k: v["status"] for k, v in got.items()} == dict.fromkeys(media.PROBE_NAMES, "refused")
    assert "does not support image input" in got["image-in"]["reason"]
    stub = Stub()
    answers = iter([(400, {"error": {"message": "Unsupported parameter: max_tokens"}}),
                    (500, {"error": {"message": "image backend down"}})])

    def odd(method, url, headers, body, **kw):
        if body and body.get("messages") and isinstance(body["messages"][-1].get("content"), list):
            s_, d_ = next(answers)
            return s_, {}, d_
        return stub(method, url, headers, body, **kw)
    r = probe_cli(env, monkeypatch, odd, "--media", "image-in,audio-in")
    assert r.exit_code == 0, r.output
    p = profile(env, p.id)
    got = p.get(media.FIELD)
    assert got["image-in"]["status"] == "unknown" and "max_tokens" in got["image-in"]["reason"]
    assert got["audio-in"]["status"] == "unknown" and "HTTP 500" in got["audio-in"]["reason"]
    assert got["audio-out"]["status"] == "refused"        # not measured this time: kept


def test_at6_plain_probe_keeps_and_partial_media_merges(env, monkeypatch):
    probe_cli(env, monkeypatch, Stub("media-refuse"), "--media", ALL)
    p = only_profile(env)
    first = p.get(media.FIELD)
    probe_cli(env, monkeypatch, Stub())                    # a plain probe keeps the field
    assert profile(env, p.id).get(media.FIELD) == first
    probe_cli(env, monkeypatch, Stub(), "--media", "image-in")
    got = profile(env, p.id).get(media.FIELD)
    assert got["image-in"]["status"] == "supported"
    assert got["audio-in"] == first["audio-in"] and got["audio-out"] == first["audio-out"]
    assert [e.source for e in profile(env, p.id).evidence if e.field == media.FIELD] == [media.SOURCE]


def test_at6_plan_only_sends_and_writes_nothing(env, monkeypatch):
    pid = probed(env)
    before = profile(env, pid).model_dump_json()
    stub = Stub()
    r = probe_cli(env, monkeypatch, stub, "--media", ALL, "--plan-only", "--json")
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    st_ = [s for s in doc["targets"][0]["stages"] if s["name"] == "media"]
    assert st_ and st_[0]["media"] == ["input:image", "input:audio", "output:audio"]
    assert all("media" not in s for s in doc["targets"][0]["stages"] if s["name"] != "media")
    assert not stub.log and profile(env, pid).model_dump_json() == before


@pytest.mark.parametrize("extra", [["--no-key"], ["--style", "anthropic", "--media", "audio-in"],
                                   ["--media", "video-in"]])
def test_at6_usage_errors(env, monkeypatch, extra):
    stub = Stub()
    args = extra if "--media" in extra else ["--media", "image-in", *extra]
    r = run(env, ["probe", base(), "--model", MODEL, *args], monkeypatch, stub)
    assert r.exit_code == 2, r.output
    assert not stub.log


def test_at6_targets_with_media_refused(env, monkeypatch):
    f = env / "t.txt"
    f.write_text(f"{base()} {MODEL}\n")
    stub = Stub()
    r = run(env, ["probe", "--targets", str(f), "--media", "image-in"], monkeypatch, stub)
    assert r.exit_code == 2 and "--media" in r.output and not stub.log


def test_at6_anthropic_image_in(env, monkeypatch):
    stub = Stub()
    r = run(env, ["probe", base("anthropic"), "--model", MODEL, "--style", "anthropic", "--no-guardrails", "--media", "image-in"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    (post,) = media_posts(stub)
    assert post[1].endswith("/v1/messages") and post[3]["messages"][0]["content"][1]["type"] == "image"


# ---------------------------------------------------------------- AT7 later turns
def test_at7_loop_attach_one_message_then_a_note(env, monkeypatch):
    pid = probed(env)
    f = png(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    r = run(env, ["chat", pid, "--attach-kinds", "image"], monkeypatch, stub,
            input=f"/attach {f}\n/attach\nfirst\nsecond\n/exit\n")
    assert r.exit_code == 0, r.output
    assert "pic.png" in r.stderr                        # /attach alone lists the queue
    first, second = (x[3] for x in stub.chats())
    assert isinstance(first["messages"][-1]["content"], list)
    kept = second["messages"][0]["content"]
    b64 = base64.b64encode(f.read_bytes()).decode()
    assert isinstance(kept, str) and kept.startswith("first\n[attachment not resent: image/png, ")
    assert f"sha256 {sha16(f)}]" in kept and b64 not in json.dumps(second)
    assert second["messages"][-1] == {"role": "user", "content": "second"}


def test_at7_reset_clears_the_queue_and_first_attach_in_loop(env, monkeypatch):
    pid = probed(env)
    f = png(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    r = run(env, ["chat", pid, "--attach", str(f), "--no-log"], monkeypatch, stub,
            input=f"one\n/attach {f}\n/reset\ntwo\n/exit\n")
    assert r.exit_code == 0, r.output
    one, two = (x[3] for x in stub.chats())
    assert isinstance(one["messages"][-1]["content"], list)
    assert two["messages"] == [{"role": "user", "content": "two"}]


def test_at7_history_replays_with_the_note(env, monkeypatch):
    pid = probed(env)
    f = png(env)
    run(env, ["chat", pid, "-m", "look", "--attach", str(f)], monkeypatch, Stub())
    (log,) = chat_log(env)
    stub = Stub()
    r = run(env, ["chat", pid, "-m", "again", "--history", str(log), "--no-log"], monkeypatch, stub)
    assert r.exit_code == 0, r.output
    msgs = stub.chats()[0][3]["messages"]
    assert msgs[0]["content"] == media.with_notes("look", [lines(log)[0]["media"][0]])
    assert msgs[1]["content"] == f"media 1 image:{sha16(f)}" and msgs[2]["content"] == "again"


def test_at7_audio_reply_kept_as_its_transcript(env, monkeypatch):
    pid = probed(env)
    monkeypatch.setattr(cli, "chat_loop_wanted", lambda: True)
    stub = Stub()
    r = run(env, ["chat", pid, "--audio-out"], monkeypatch, stub, input="one\ntwo\n/exit\n")
    assert r.exit_code == 0, r.output
    assert stub.chats()[1][3]["messages"][1] == {"role": "assistant", "content": _server().MEDIA_TRANSCRIPT}
    got = lines(chat_log(env)[0])
    a = [e for e in got if e["role"] == "assistant"][0]
    assert a["text"] == _server().MEDIA_TRANSCRIPT and a["media"][0]["kind"] == "audio"
    assert "saved" not in a["media"][0] or a["media"][0]["saved"] is None


# ---------------------------------------------------------------- AT8 (core side) plan
@pytest.mark.parametrize("args,want", [
    (["--attach", "PNG"], ("input:image",)),
    (["--attach-kinds", "image,audio"], ("input:image", "input:audio")),
    (["--audio-out"], ("output:audio",)),
    ([], ())])
def test_at8_chat_plan_carries_media(env, monkeypatch, args, want):
    pid = probed(env)
    args = [str(png(env)) if a == "PNG" else a for a in args]
    cap = capture(monkeypatch)
    r = run(env, ["chat", pid, "-m", "x", "--no-log", *args], monkeypatch, Stub())
    assert r.exit_code == 0, r.output
    (s,) = cap.plans[0].stages
    assert s.media == want
    r = run(env, ["chat", pid, "-m", "x", "--plan-only", "--json", *args], monkeypatch, Stub())
    st_ = json.loads(r.stdout)["targets"][0]["stages"][0]
    assert st_.get("media", []) == list(want) and (("media" in st_) == bool(want))


def test_at6_partial_stores_keep_the_field(env, monkeypatch):
    probe_cli(env, monkeypatch, Stub("media-refuse"), "--media", "image-in")
    p = only_profile(env)
    first = p.get(media.FIELD)
    lens = ModelLens(env / "db.sqlite", env / "out")
    lens.probe(base(), MODEL, "openai", no_key=True, transport=Stub())            # keyless: a partial store
    lens.close()
    assert profile(env, p.id).get(media.FIELD) == first

    def reject(method, url, headers, body, **kw):
        if method == "POST":
            return 401, {}, {"error": {"message": "bad key"}}
        return Stub()(method, url, headers, body, **kw)
    lens = ModelLens(env / "db.sqlite", env / "out")
    with pytest.raises(ep.AuthRejected):
        lens.probe(base(), MODEL, "openai", guardrails=False, transport=reject)
    lens.close()
    assert profile(env, p.id).get(media.FIELD) == first


def test_review_minor3_media_requests_are_not_timed():
    stub = Stub()
    c = ep.ChatClient(base(), MODEL, "openai", None, stub)
    for n in media.PROBE_NAMES:
        status, _ = c.media_request(n)
        assert status == 200
    assert c.timings == [] and len(c.calls) == 3
    c.converse([{"role": "user", "content": "hi"}])
    assert len(c.timings) == 1
