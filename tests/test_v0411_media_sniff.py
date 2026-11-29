# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.41.1: plugin_api.media_sniff decides a file's kind exactly as `mll chat --attach` does."""
import struct

from modellens import media, plugin_api


def _fixtures() -> dict[str, bytes]:
    frame = b"\xff\xfb\x90\x00" + b"\x00" * 413          # MPEG-1 layer III, 128 kbit/s, 44.1 kHz: 417 bytes
    return {"png": media.PROBE_PNG, "jpeg": b"\xff\xd8\xff\xe0" + b"\x00" * 16, "gif": b"GIF89a" + b"\x00" * 8,
            "webp": b"RIFF" + struct.pack("<I", 4) + b"WEBP" + b"\x00" * 8, "wav": media.PROBE_WAV,
            "flac": b"fLaC" + b"\x00" * 8, "ogg": b"OggS" + b"\x00" * 8, "mp3": frame * 2}


def test_media_sniff_equals_media_sniff_on_every_type():
    seen = set()
    for fmt, data in _fixtures().items():
        want = media.sniff(data)
        assert want is not None and want[2] == fmt, fmt
        got = plugin_api.media_sniff(data)
        assert got == {"kind": want[0], "type": want[1], "ext": "." + want[2]}, fmt
        seen.add(want[1])
    assert len(seen) == 8


def test_media_sniff_none_on_text_and_odd_riff():
    for data in (b"", b"hello world\n", b"RIFF\x00\x00\x00\x00AVI ", b"%PDF-1.7"):
        assert media.sniff(data) is None and plugin_api.media_sniff(data) is None


def test_media_constants_equal_media_modules():
    assert plugin_api.MEDIA_MAX_FILE == media.MAX_FILE == 4 * 1024 * 1024
    assert plugin_api.MEDIA_MAX_ATTACH == media.MAX_ATTACH == 4
    assert plugin_api.MEDIA_KINDS == media.KINDS == ("image", "audio")
