# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.13.1: list values are printed in full, never cut."""
from __future__ import annotations

import pytest
from click.testing import CliRunner

from modellens import cli
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

CLAUDE = ["claude-fable-5-2", "claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-1",
          "claude-opus-5", "claude-sonnet-5", "claude-fable-5", "claude-opus-4-8", "claude-opus-4-7",
          "claude-sonnet-4-6", "claude-opus-4-6", "claude-opus-4-5-20251101", "claude-haiku-4-5-20251001"]


def _lens(tmp_path):
    return ModelLens(tmp_path / "db.sqlite", tmp_path / "out")


def _profile(lens, field, value, extra=()):
    ev = [Evidence(field=field, value=value, confidence=0.9, source="endpoint:GET /models"), *extra]
    return lens.upsert(Target(kind="endpoint", location="http://127.0.0.1:1/v1", model_hint="m"), ev)


def _show(tmp_path, lens, pid, *args):
    lens.close()
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "show", pid, *args])
    assert r.exit_code == 0, r.output
    return r.output


def _items_after(out, name):
    """Items printed on the continuation lines after the field's line."""
    lines = out.splitlines()
    i = next(k for k, ln in enumerate(lines) if ln.strip().startswith(name))
    items = []
    for ln in lines[i + 1:]:
        if not ln.startswith("      ") or ln.startswith("      #"):
            break
        items += [x.strip() for x in ln.strip().rstrip(",").split(", ")]
    return lines[i], items


# ---------------------------------------------------------------- 7: the profile printer

def test_0131_7_all_fourteen_models_with_count(tmp_path):
    lens = _lens(tmp_path)
    p = _profile(lens, "deployment.available_models", CLAUDE)
    out = _show(tmp_path, lens, p.id)
    head, items = _items_after(out, "available_models")
    assert "available_models (14)" in head and "0.90" in head
    assert items == CLAUDE
    assert all(len(ln) <= 100 for ln in out.splitlines() if ln.startswith("      "))


def test_0131_7_long_lists_never_cut(tmp_path):
    lens = _lens(tmp_path)
    ids = [f"vendor/very-long-model-identifier-number-{i:04d}-instruct-awq" for i in range(1000)]
    p = _profile(lens, "deployment.available_models", ids)
    out = _show(tmp_path, lens, p.id)
    head, items = _items_after(out, "available_models")
    assert "(1000)" in head and items == ids


def test_0131_7_one_per_line_when_items_are_ambiguous(tmp_path):
    lens = _lens(tmp_path)
    p = _profile(lens, "guardrails.categories_refused", ["fraud, privacy", "", "cyber"])
    out = _show(tmp_path, lens, p.id)
    lines = out.splitlines()
    i = next(k for k, ln in enumerate(lines) if "categories_refused (3)" in ln)
    assert lines[i + 1].strip() == '"fraud, privacy"' and lines[i + 2].strip() == '""'
    assert lines[i + 3].strip() == '"cyber"'


def test_0131_7_control_characters_are_escaped(tmp_path):
    lens = _lens(tmp_path)
    p = _profile(lens, "deployment.available_models", ["evil\x1b[31mred", "ok\nnext"])
    out = _show(tmp_path, lens, p.id)
    assert "\x1b" not in out and "\\x1b[31m" in out and "\\n" in out


def test_0131_7_empty_list_and_numbers(tmp_path):
    lens = _lens(tmp_path)
    p = _profile(lens, "guardrails.categories_refused", [],
                 [Evidence(field="deployment.tokenizer_deltas", value=[3, 4, 12, 7, 9, 11, 5, 2, 8], confidence=0.9,
                           source="measure:tokenizer")])
    out = _show(tmp_path, lens, p.id)
    # merge drops empty lists outside KEEP_EMPTY (an empty list is missing data); v0.44.3 (H10): an empty
    # guardrails.categories_refused is a result, printed as none
    head, items = _items_after(out, "categories_refused")
    assert "(0)" in head and items == ["none"] and cli.value_lines([]) == ["      none"]
    head, items = _items_after(out, "tokenizer_deltas")
    assert "(9)" in head and items == ["3", "4", "12", "7", "9", "11", "5", "2", "8"]


def test_0131_7_dicts_in_full_and_scalars_unchanged(tmp_path):
    lens = _lens(tmp_path)
    d = {f"key{i}": "v" * 20 for i in range(10)}
    p = _profile(lens, "deployment.extra_info", d,
                 [Evidence(field="identity.name", value="x" * 80, confidence=0.9, source="endpoint:response.model")])
    out = _show(tmp_path, lens, p.id)
    joined = "".join(ln.strip() for ln in out.splitlines() if ln.startswith("      ") and "key" in ln)
    assert all(f'"key{i}": "{"v" * 20}"' in joined for i in range(10))
    name = next(ln for ln in out.splitlines() if ln.strip().startswith("name"))
    assert "x" * 60 in name and "x" * 61 not in name                # scalars still cut at 60


# ---------------------------------------------------------------- 8: show --evidence and the shell

def test_0131_8_show_evidence_prints_full_lists(tmp_path):
    lens = _lens(tmp_path)
    p = _profile(lens, "deployment.available_models", CLAUDE)
    out = _show(tmp_path, lens, p.id, "--evidence")
    tail = out.split("endpoint:GET /models", 1)[0].rsplit("deployment.available_models", 1)[1]
    rest = out.split("deployment.available_models", 2)[-1]
    assert all(m in rest for m in CLAUDE), (tail, rest)


def test_0131_8_shell_show_equals_cli(tmp_path):
    from modellens import shell
    lens = _lens(tmp_path)
    p = _profile(lens, "deployment.available_models", CLAUDE)
    cli_out = _show(tmp_path, lens, p.id)
    res = tmp_path / "r.mll"
    res.write_text(f"show {p.id}\n")
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "shell", "-r", str(res)])
    assert r.exit_code == 0, r.output
    for m in CLAUDE:
        assert m in r.output
    assert _items_after(r.output, "available_models")[1] == _items_after(cli_out, "available_models")[1]
    del shell


# ---------------------------------------------------------------- 9: every model the API lists is stored

class ModelsAPI:
    def __init__(self, n, style="openai", page=None, stuck=False):
        self.ids = [f"model-{i:04d}" for i in range(n)]
        self.style, self.page, self.stuck, self.gets = style, page, stuck, []

    def __call__(self, method, url, headers, body):
        if method == "GET":
            self.gets.append(url)
            if self.style == "openai":
                return 200, {}, {"data": [{"id": i} for i in self.ids]}
            q = dict(kv.split("=", 1) for kv in url.split("?", 1)[1].split("&")) if "?" in url else {}
            limit = int(q.get("limit", 20))
            start = 0 if self.stuck or "after_id" not in q else self.ids.index(q["after_id"]) + 1
            size = min(limit, self.page or limit)
            chunk = self.ids[start:start + size]
            return 200, {}, {"data": [{"id": i, "type": "model"} for i in chunk],
                             "has_more": self.stuck or start + size < len(self.ids),
                             "first_id": chunk[0] if chunk else None, "last_id": chunk[-1] if chunk else None}
        if self.style == "anthropic":
            return 200, {}, {"model": "m", "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                             "usage": {"input_tokens": 9, "output_tokens": 1}}
        return 200, {}, {"model": "m", "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 9}}


def _meta(api, style):
    c = ep.ChatClient("http://127.0.0.1:1" + ("/v1" if style == "openai" else ""), "m", style, None, api)
    return ep.probe_metadata(c)


def _field(evs, f):
    return next((e for e in evs if e.field == f), None)


def test_0131_9_more_than_fifty_models_are_kept():
    evs = _meta(ModelsAPI(120), "openai")
    assert len(_field(evs, "deployment.available_models").value) == 120
    assert _field(evs, "deployment.available_models_capped") is None


def test_0131_9_cap_is_recorded():
    evs = _meta(ModelsAPI(1200), "openai")
    assert len(_field(evs, "deployment.available_models").value) == ep.MAX_MODELS == 1000
    assert _field(evs, "deployment.available_models_capped").value == "first 1000 of 1200 stored"


def test_0131_9_anthropic_pages_through_the_listing():
    api = ModelsAPI(45, style="anthropic", page=20)
    evs = _meta(api, "anthropic")
    assert _field(evs, "deployment.available_models").value == api.ids
    assert len(api.gets) == 3 and "limit=1000" in api.gets[0] and "after_id=model-0019" in api.gets[1]


def test_0131_9_anthropic_cap_and_stuck_pager_stop():
    api = ModelsAPI(1500, style="anthropic", page=1000)
    evs = _meta(api, "anthropic")
    assert len(_field(evs, "deployment.available_models").value) == 1000
    assert _field(evs, "deployment.available_models_capped").value == "first 1000 stored; the API lists more"
    api = ModelsAPI(30, style="anthropic", page=10, stuck=True)
    evs = _meta(api, "anthropic")
    assert len(api.gets) <= 3
    assert len(_field(evs, "deployment.available_models").value) == 10


def test_0131_9_list_models_failure_and_bad_pages():
    def broken(method, url, headers, body):
        if method == "GET":
            return 200, {}, {"data": "nope", "has_more": True}
        return 200, {}, {"model": "m", "content": [], "stop_reason": "end_turn"}
    c = ep.ChatClient("http://127.0.0.1:1", "m", "anthropic", None, broken)
    assert c.list_models() == []


@pytest.mark.parametrize("n", [0, 1, 14])
def test_0131_9_small_listings_unchanged(n):
    evs = _meta(ModelsAPI(n), "openai")
    f = _field(evs, "deployment.available_models")
    assert (f is None) if n == 0 else (len(f.value) == n)
