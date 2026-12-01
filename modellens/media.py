# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.39.0: images and audio in `mll chat`, and the one-request media measurement of
`mll probe --media`.

Files are read once (open + fstat: a regular file only; at most MAX_FILE + 1 bytes), their kind decided by magic bytes
only (never the name or a content type), and sent unmodified (no transcoding: a JPEG keeps its EXIF block). The bytes
are never scrubbed, logged or printed: a transcript or `--json` names a file by kind, type, size and SHA-256 only.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import stat as st
import struct
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_FILE = 4 * 1024 * 1024                # D3: per file
MAX_ATTACH = 4                            # C1: per message
KINDS = ("image", "audio")
INPUT = {"image": "input:image", "audio": "input:audio"}
AUDIO_OUT = "output:audio"
# C8: the names `mll probe --media` takes and `deployment.media_support` is keyed by, in this order
PROBE_NAMES = {"image-in": "input:image", "audio-in": "input:audio", "audio-out": AUDIO_OUT}
MODALITY_NAME = {v: k for k, v in PROBE_NAMES.items()}
FIELD = "deployment.media_support"
SOURCE = "probe:media"
STATUSES = ("supported", "refused", "unknown")
VOICE_DEFAULT = "alloy"
VOICE_RE = re.compile(r"[a-z0-9_-]{1,32}")           # user input only (never API text)
AUDIO_REPLY_MAX = 32 * 1024 * 1024                    # C6: decoded bytes of one audio reply
AUDIO_B64_MAX = 4 * -(-AUDIO_REPLY_MAX // 3)          # its base64 length
AUDIO_TRANSPORT_MAX = 44 * 1024 * 1024                # what an audio-out request lets the transport read
REASON_MAX = 300
# C8: a 4xx is "refused" only when its scrubbed error text names the media
REFUSED_WORDS = ("image", "audio", "modalit", "image_url", "input_audio", "content type", "content-type")
# v0.44.3 (H2): a 4xx that says the probe's own (tiny) media is too small or short is no refusal of the modality:
# unknown, checked before REFUSED_WORDS, unless the text also says the media is not supported (review m5)
SIZE_WORDS = ("too small", "too short", "at least", "minimum", "pixel", "dimension", "width", "height", "duration")
UNSUPPORTED_WORDS = ("not support", "unsupported", "n't support", "not accept", "cannot process", "can't process")
PROBE_TEXT = "Reply with MLL."                        # the pinned free-check text (tests/golden/free-check-v0.33.0.json)
PROBE_MAX_TOKENS = 16


class MediaUsage(Exception):
    """A usage error (exit 2): a file that cannot be attached, an unknown kind or media name, a bad voice."""


# ---------------------------------------------------------------- magic bytes (D3)
_MP3_BITRATES = {1: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),
                 2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def _mp3_frame(data: bytes, at: int) -> tuple[int, tuple] | None:
    """(frame length, (version, sample rate)) of a valid MPEG audio layer III header at `at`, else None."""
    if at + 4 > len(data) or data[at] != 0xFF or data[at + 1] & 0xE0 != 0xE0:
        return None
    b1, b2 = data[at + 1], data[at + 2]
    version, layer = (b1 >> 3) & 3, (b1 >> 1) & 3
    br_i, sr_i, pad = b2 >> 4, (b2 >> 2) & 3, (b2 >> 1) & 1
    if version == 1 or layer != 1 or br_i in (0, 15) or sr_i == 3:
        return None
    rate = _MP3_RATES[version][sr_i]
    br = _MP3_BITRATES[1 if version == 3 else 2][br_i] * 1000
    length = (144 if version == 3 else 72) * br // rate + pad
    return (length, (version, rate)) if length >= 4 else None


def _mp3(data: bytes) -> bool:
    """`ID3`, or a valid layer III header followed by a second one of the same version and rate."""
    if data[:3] == b"ID3":
        return True
    first = _mp3_frame(data, 0)
    if first is None:
        return False
    second = _mp3_frame(data, first[0])
    return second is not None and second[1] == first[1]


def sniff(data: bytes) -> tuple[str, str, str] | None:
    """(kind, media type, format) from magic bytes only, or None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image", "image/png", "png"
    if data[:3] == b"\xff\xd8\xff":
        return "image", "image/jpeg", "jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image", "image/gif", "gif"
    if data[:4] == b"RIFF" and len(data) >= 12:          # RIFF must carry WAVE or WEBP
        if data[8:12] == b"WEBP":
            return "image", "image/webp", "webp"
        if data[8:12] == b"WAVE":
            return "audio", "audio/wav", "wav"
        return None
    if data[:4] == b"fLaC":
        return "audio", "audio/flac", "flac"
    if data[:4] == b"OggS":
        return "audio", "audio/ogg", "ogg"
    if _mp3(data):
        return "audio", "audio/mpeg", "mp3"
    return None


# ---------------------------------------------------------------- attachments (C2)
@dataclass(frozen=True)
class Attachment:
    kind: str                     # image | audio
    type: str                     # media type
    fmt: str                      # png, jpeg, gif, webp, wav, mp3, flac, ogg
    name: str                     # the last path component, escaped (messages only)
    sha256: str
    data: bytes = field(repr=False)

    @property
    def size(self) -> int:
        return len(self.data)

    @property
    def modality(self) -> str:
        return INPUT[self.kind]

    def entry(self) -> dict:
        """C10: what a log line, `--json` or a note says about it (never the bytes)."""
        return {"kind": self.kind, "type": self.type, "bytes": self.size, "sha256": self.sha256}

    @property
    def b64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")


def note(e: dict) -> str:
    """C4: the line an earlier turn's attachment becomes in the kept history and in a `--history` replay."""
    return f"[attachment not resent: {e.get('type')}, {e.get('bytes')} bytes, sha256 {str(e.get('sha256'))[:16]}]"


def with_notes(text: str, entries: list[dict]) -> str:
    return "\n".join([text, *(note(e) for e in entries)]) if entries else text


def _shown_name(path: str) -> str:
    from .detectors.endpoint import escape_control
    return escape_control(Path(path).name or str(path))[:120]


def inside(path: str | Path, folder: Path) -> bool:
    """Whether `path` (a file or a folder) lies inside `folder`, by file identity of every ancestor as written and
    resolved (APFS is case-insensitive; symlinks either way)."""
    from .chat import _ancestor_ids, _file_id
    fid = _file_id(folder)
    if fid is None:
        return False
    p = Path(path)
    return fid in (_ancestor_ids(p, resolve=False) | _ancestor_ids(p, resolve=True))


def read(path: str, *, db_path: str | None = None, home: Path | None = None) -> Attachment:
    """C2: one attachment, or MediaUsage naming the file's last path component."""
    from .chat import home_path
    from .cli import _is_catalogue
    shown = _shown_name(path)
    if _is_catalogue(Path(path), db_path):
        raise MediaUsage(f"--attach {shown}: the open catalogue database (or one of its files); not sent")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))     # a FIFO never blocks the open
    except OSError as exc:
        raise MediaUsage(f"--attach {shown}: cannot read it: {exc.strerror or type(exc).__name__}") from None
    try:
        info = os.fstat(fd)
        if st.S_ISDIR(info.st_mode):
            raise MediaUsage(f"--attach {shown}: a directory, not a file")
        if not st.S_ISREG(info.st_mode):
            raise MediaUsage(f"--attach {shown}: not a regular file")
        hm = home or home_path()             # the link's folder and the resolved target's folder
        if inside(Path(path).parent, hm) or inside(Path(os.path.realpath(path)).parent, hm):
            raise MediaUsage(f"--attach {shown}: inside the ModelLens home; not sent")
        buf = bytearray()
        while len(buf) <= MAX_FILE:
            chunk = os.read(fd, MAX_FILE + 1 - len(buf))
            if not chunk:
                break
            buf += chunk
    except OSError as exc:
        raise MediaUsage(f"--attach {shown}: cannot read it: {exc.strerror or type(exc).__name__}") from None
    finally:
        os.close(fd)
    data = bytes(buf)
    if len(data) > MAX_FILE:
        raise MediaUsage(f"--attach {shown}: over {MAX_FILE} bytes (4 MiB per file)")
    kind = sniff(data)
    if kind is None:
        raise MediaUsage(f"--attach {shown}: not a known image or audio format (png, jpeg, webp, gif; wav, mp3, flac, "
                         "ogg; decided by the file's first bytes)")
    return Attachment(kind[0], kind[1], kind[2], shown, hashlib.sha256(data).hexdigest(), data)


def parse_kinds(text: str | None) -> tuple[str, ...]:
    """`--attach-kinds image,audio`: the declared kinds, in KINDS order."""
    if text is None:
        return ()
    got = [x.strip() for x in str(text).split(",") if x.strip()]
    if not got or any(x not in KINDS for x in got):
        raise MediaUsage(f"--attach-kinds takes {', '.join(KINDS)} (comma-separated)")
    return tuple(k for k in KINDS if k in got)


def parse_probe(text: str | None) -> tuple[str, ...]:
    """`mll probe --media image-in,audio-in,audio-out`: the names, in PROBE_NAMES order."""
    if text is None:
        return ()
    got = [x.strip() for x in str(text).split(",") if x.strip()]
    if not got or any(x not in PROBE_NAMES for x in got):
        raise MediaUsage(f"--media takes {', '.join(PROBE_NAMES)} (comma-separated)")
    return tuple(k for k in PROBE_NAMES if k in got)


def check_voice(voice: str) -> str:
    if not VOICE_RE.fullmatch(voice or ""):
        raise MediaUsage("--voice takes 1-32 characters of a-z, 0-9, _ and -")
    return voice


def planned(kinds, attachments, audio_out: bool) -> tuple[str, ...]:
    """C11: the modalities a chat plan carries (declared kinds, the kinds of `--attach` files, audio out)."""
    ks = set(kinds) | {a.kind for a in attachments}
    return tuple([INPUT[k] for k in KINDS if k in ks] + ([AUDIO_OUT] if audio_out else []))


# ---------------------------------------------------------------- bodies (C3)
def parts(text: str, attachments, style: str) -> list[dict]:
    """A user message with attachments as content parts: the text, then each file in its style's format."""
    out: list[dict] = [{"type": "text", "text": text}]
    for a in attachments:
        if style == "anthropic":
            if a.kind != "image":
                raise ValueError("Anthropic style takes images only")
            out.append({"type": "image", "source": {"type": "base64", "media_type": a.type, "data": a.b64}})
        elif a.kind == "image":
            out.append({"type": "image_url", "image_url": {"url": f"data:{a.type};base64,{a.b64}"}})
        else:
            out.append({"type": "input_audio", "input_audio": {"data": a.b64, "format": a.fmt}})
    return out


def audio_fields(voice: str) -> dict:
    return {"modalities": ["text", "audio"], "audio": {"voice": voice, "format": "wav"}}


def reply_audio(raw: Any) -> tuple[dict | None, str | None]:
    """An OpenAI reply's `message.audio` ({data, transcript, ...}) and its transcript, or (None, None)."""
    if not isinstance(raw, dict):
        return None, None
    ch = raw.get("choices")
    msg = ch[0].get("message") if isinstance(ch, list) and ch and isinstance(ch[0], dict) else None
    audio = msg.get("audio") if isinstance(msg, dict) else None
    if not isinstance(audio, dict):
        return None, None
    tr = audio.get("transcript")
    return audio, tr if isinstance(tr, str) else None


def decode_audio(audio: dict) -> bytes:
    """C6: `audio.data` checked for length before decoding, decoded strictly, and a wav by its magic. ValueError
    names what is wrong."""
    data = audio.get("data")
    if not isinstance(data, str) or not data:
        raise ValueError("no audio data in the reply")
    if len(data) > AUDIO_B64_MAX:
        raise ValueError(f"the audio reply is over {AUDIO_REPLY_MAX} bytes decoded")
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, TypeError):
        raise ValueError("the audio data is not valid base64") from None
    if (sniff(raw) or ("", "", ""))[2] != "wav":
        raise ValueError("the audio data is not a wav file")
    return raw


def out_name(raw: bytes, now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"{now.strftime('%Y%m%dT%H%M%SZ')}_{hashlib.sha256(raw).hexdigest()[:16]}.wav"


# ---------------------------------------------------------------- the measurement (C8)
def _png_1x1() -> bytes:
    import zlib

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0)            # 1x1, 8-bit greyscale
    idat = zlib.compress(b"\x00\x00", 9)                          # filter 0, one black pixel
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _wav_silence(rate: int = 16000, seconds: float = 0.1) -> bytes:
    n = int(rate * seconds)
    data = b"\x00\x00" * n                                        # 16-bit mono PCM silence
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE" + b"fmt " +
            struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16) + b"data" + struct.pack("<I", len(data)) + data)


PROBE_PNG = _png_1x1()
PROBE_WAV = _wav_silence()


def probe_attachment(name: str) -> list[Attachment]:
    if name == "image-in":
        return [Attachment("image", "image/png", "png", "probe.png", hashlib.sha256(PROBE_PNG).hexdigest(), PROBE_PNG)]
    if name == "audio-in":
        return [Attachment("audio", "audio/wav", "wav", "probe.wav", hashlib.sha256(PROBE_WAV).hexdigest(), PROBE_WAV)]
    return []


def probe_body(name: str, style: str, model: str | None) -> tuple[str, dict]:
    """The one request of a media measurement (pinned by tests/golden/media-probe-v0.39.0.json): the free-check text
    with mll's own fixed media, `max_tokens` 16, no temperature, no thinking."""
    atts = probe_attachment(name)
    content: Any = parts(PROBE_TEXT, atts, style) if atts else PROBE_TEXT
    msgs = [{"role": "user", "content": content}]
    if style == "anthropic":
        if name != "image-in":
            raise ValueError("Anthropic style measures image-in only")
        return "/messages", {"model": model, "max_tokens": PROBE_MAX_TOKENS, "messages": msgs}
    body: dict[str, Any] = {"model": model, "messages": msgs, "max_tokens": PROBE_MAX_TOKENS}
    if name == "audio-out":
        body.update(audio_fields(VOICE_DEFAULT))
    return "/chat/completions", body


def _cut(text: str) -> str:
    from .detectors.endpoint import escape_control
    return escape_control(text)[:REASON_MAX]


def outcome(name: str, status: int | None, data: Any, keys=()) -> dict:
    """C8: supported = any 2xx not stopped by a moderation layer (audio out: valid `audio.data`); refused = a
    4xx whose scrubbed error text names the media; anything else unknown, its reason kept (cut 300)."""
    from .detectors import endpoint as ep
    from .secrets import scrub
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if status is None:
        return {"status": "unknown", "date": date, "reason": "no reply"}
    msg = scrub(ep.error_message(data) or ep.raw_text(data) or "", list(keys))
    if 200 <= status < 300:
        if ep.truncated(data):
            return {"status": "unknown", "date": date, "reason": f"HTTP {status}: reply over the read cap"}
        if ep.reply_blocked(data):
            return {"status": "unknown", "date": date, "reason": f"HTTP {status}: stopped by a moderation layer"}
        if name == "audio-out":
            audio, _ = reply_audio(data)
            try:
                decode_audio(audio or {})
            except ValueError as exc:
                return {"status": "unknown", "date": date, "reason": f"HTTP {status}: {exc}"}
        return {"status": "supported", "date": date}
    reason = _cut(f"HTTP {status}" + (f": {msg}" if msg else ""))
    blocked = ep.ChatResult(status, "", None, {}, data).blocked
    low = msg.lower()
    if any(w in low for w in SIZE_WORDS) and not any(w in low for w in UNSUPPORTED_WORDS):
        return {"status": "unknown", "date": date, "reason": reason}
    if 400 <= status < 500 and not blocked and any(w in low for w in REFUSED_WORDS):
        return {"status": "refused", "date": date, "reason": reason}
    return {"status": "unknown", "date": date, "reason": reason}


def stage_names(names) -> tuple[str, ...]:
    return tuple(PROBE_NAMES[n] for n in names)


# ---------------------------------------------------------------- the support rule (C7)
def stored(p) -> dict:
    """The profile's `deployment.media_support` as {name: {status, date, reason?}}; a malformed value or entry (a
    user's too) is no evidence (re-check minor)."""
    fr = p.fields.get(FIELD) if p is not None else None
    val = fr.value if fr is not None else None
    if not isinstance(val, dict):
        return {}
    return {k: v for k, v in val.items() if k in PROBE_NAMES and isinstance(v, dict) and v.get("status") in STATUSES}


def listing_caps(p) -> list[str]:
    fr = p.fields.get("deployment.capabilities")
    val = fr.value if fr is not None else None
    return [x for x in val if isinstance(x, str)] if isinstance(val, list) else []
