# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Revision M6: output is read line-wise, each whole line scrubbed (plugin_api.scrub with the env key) before it is
buffered; a line over 64 KiB is cut, the held part scrubbed whole and its cut tail masked, the rest of that line
dropped; the 2 MiB buffer is trimmed at line boundaries. Also: control characters escaped, URL user info masked."""
import os
import threading

import pytest

KEY = "sk-scrub-test-0123456789abcdefghij"


def job(**kw):
    from mll_gui import jobs
    return jobs.Job(["list"], ["list"], "run", keys=[KEY], **kw)


def pump(j, writes, *, max_line=64 * 1024):
    """Feed `writes` (bytes) through a real pipe, one os.write each, into jobs.pump on a reader thread."""
    from mll_gui import jobs
    r, w = os.pipe()
    rf = os.fdopen(r, "rb", buffering=8192)
    t = threading.Thread(target=jobs.pump, args=(rf, j, "out", max_line))
    t.start()
    for chunk in writes:
        os.write(w, chunk)
    os.close(w)
    t.join(10)
    assert not t.is_alive()
    rf.close()
    return [ln["t"] for ln in j.snapshot(0)["lines"]]


def test_key_split_across_two_reads():
    j = job()
    half = len(KEY) // 2
    out = pump(j, [b"before " + KEY[:half].encode(), KEY[half:].encode() + b" after\n", b"next\n"])
    assert out == ["before *** after", "next"]


def test_key_split_byte_by_byte():
    j = job()
    data = ("x " + KEY + " y\n").encode()
    out = pump(j, [bytes([b]) for b in data])
    assert out == ["x *** y"]


def test_header_forms_and_shapes_scrubbed():
    j = job()
    out = pump(j, [b"x-api-key: abcdefgh12345678\n", b"Authorization: Bearer abcdefghijklmnop\n",
                   b"sk-otherkey0123456789abcd\n"])
    assert all("abcdefgh" not in ln and "otherkey" not in ln for ln in out)


def test_key_in_an_over_long_line_inside_the_held_part():
    j = job()
    line = b"a" * 10 + KEY.encode() + b"b" * 200 + b"\n"
    out = pump(j, [line, b"next\n"], max_line=100)
    assert out[0].startswith("a" * 10 + "***") and out[0].endswith("[line cut at 100 bytes]")
    assert out[1] == "next"
    assert all(KEY[:6] not in ln[1:] for ln in out)


def test_key_straddling_the_cut():
    j = job()
    line = b"a" * 90 + KEY.encode() + b"b" * 50 + b"\n"
    out = pump(j, [line, b"tail\n"], max_line=100)
    assert out[0] == "a" * 90 + "*** [line cut at 100 bytes]"
    assert out[1] == "tail"
    assert all(KEY[10:20] not in ln for ln in out)


def test_secret_shape_straddling_the_cut():
    j = job()
    line = b"a" * 90 + b" sk-anothersecretvalue0123456789" + b"\n"
    out = pump(j, [line], max_line=100)
    assert "sk-another"[:6] not in out[0] and out[0].endswith("[line cut at 100 bytes]")


def test_trim_at_line_boundaries_never_splits_a_key():
    j = job(max_buffer=300)
    for i in range(40):
        j.feed("out", f"line {i:03d} {KEY} end")
    snap = j.snapshot(0)
    assert snap["dropped"] is True
    kept = [ln["t"] for ln in snap["lines"]]
    assert kept and all(t.startswith("line ") and t.endswith(" end") for t in kept)
    assert all(KEY[:4] not in t for t in kept)
    assert sum(len(t.encode()) for t in kept) <= 300
    assert snap["lines"][-1]["n"] == 39


def test_since_after_trim():
    j = job(max_buffer=20)
    for i in range(30):
        j.feed("err", f"e{i}")
    snap = j.snapshot(25)
    assert [ln["t"] for ln in snap["lines"]] == [f"e{i}" for i in range(25, 30)] and snap["dropped"] is False
    snap = j.snapshot(0)
    assert snap["dropped"] is True


@pytest.mark.parametrize("raw,want", [("\x1b[31mred\x1b[0m", "\\x1b[31mred\\x1b[0m"), ("bell\x07", "bell\\x07"),
                                      ("cr\rover", "cr\\rover"), ("bidi‮evil", "bidi\\u202eevil"),
                                      ("<script>alert(1)</script>&amp;", "<script>alert(1)</script>&amp;")])
def test_control_characters_escaped(raw, want):
    j = job()
    j.feed("out", raw)
    assert j.snapshot(0)["lines"][0]["t"] == want


def test_url_userinfo_masked():
    j = job()
    j.feed("out", "[abc] endpoint: https://user:pass@api.example.com/v1")
    assert j.snapshot(0)["lines"][0]["t"] == "[abc] endpoint: https://***@api.example.com/v1"


def test_invalid_utf8_replaced():
    j = job()
    out = pump(j, [b"ok \xff\xfe bytes\n"])
    assert out[0].startswith("ok ") and out[0].endswith(" bytes")
