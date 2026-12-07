# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.50.0 (plan with its revisions): the "answering" and "exposure" summary lines, read from
stored evidence only (`modellens.verdict`, `mll show`, `plugin_api.profile_verdicts`). Stub profiles, no network."""
from __future__ import annotations

import json
import random
import time

import pytest
from click.testing import CliRunner

import export_catalogue as cat
from modellens import cli, plugin_api, verdict
from modellens.refine import rebuild_at
from modellens.schemas import Evidence, FieldResult, ModelProfile, Target
from modellens.service import ModelLens

T = "2026-12-06T10:00:00+00:00"
BASE = "http://127.0.0.1:8009/v1"


def E(field, value, conf, source, note=None):
    return Evidence(field=field, value=value, confidence=conf, source=source, note=note)


def replies(*models, provider=None):
    rows = [{"model": m, "provider": provider, "count": n} for m, n in models]
    return E("deployment.reply_models", {"replies": sum(n for _, n in models), "models": rows}, 0.8, "measure:replies")


def tok(tid, fams, check="matched"):
    out = [E("deployment.tokenizer_check", check, 0.9, "measure:tokenizer"),
           E("deployment.tokenizer_families", fams, 0.95, "measure:tokenizer")]
    if tid:
        out.append(E("architecture.tokenizer", tid, 0.95, "measure:tokenizer"))
    return out


def prof(hint, evidence, pid="bbbb00000001"):
    p = rebuild_at(ModelProfile(id=pid, target=Target(kind="endpoint", location=BASE, model_hint=hint,
                                                      api_style="openai"), evidence=list(evidence)), T)
    p.created_at = p.updated_at = T
    return p


@pytest.fixture
def lens(tmp_path):
    z = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    yield z
    z.close()


def show(lens, p, *extra, color=False):
    lens.store.save(p)
    r = CliRunner().invoke(cli.main, ["show", p.id, *extra], obj=lens, color=color)
    assert r.exit_code == 0, r.output
    return r.output


def line(out, start):
    return next((ln for ln in out.splitlines() if ln.startswith(start)), None)


# ---------------------------------------------------------------- AT1 agree, aliases, why order
@pytest.mark.parametrize("asked,reply", [
    ("claude-3-5-sonnet-latest", "claude-3-5-sonnet-20241022"),
    ("meta-llama/llama-3.1-8b-instruct:free", "llama-3.1-8b-instruct"),
    ("llama3", "llama3:latest"),
    ("x/qwen2.5-7b-instruct:nitro", "qwen2.5-7b-instruct"),
    ("gpt-4o", "GPT-4o-2024-08-06"),
])
def test_at1_aliases_normalise_equal(asked, reply):
    assert verdict.norm(asked) == verdict.norm(reply)


def test_at1_names_agree_without_a_measurement_is_not_agree():
    p = prof("gpt-4o", [replies(("gpt-4o-2024-08-06", 3))])
    a = verdict.answering(p)
    assert a["state"] == "unknown" and a["label"] == "names agree; not measured"


def test_r2_size_or_variant_suffix_never_agrees():
    assert verdict.norm("gpt-4o") != verdict.norm("gpt-4o-mini")
    assert verdict.norm("llama3:8b") != verdict.norm("llama3:70b")
    p = prof("gpt-4o", [replies(("gpt-4o-mini", 3)), *tok("openai-o200k", ["gpt", "phi"])])
    a = verdict.answering(p)
    assert a["state"] != "agree" and a["label"] == "names differ, same family"


def test_differs_on_reply_when_families_differ():
    p = prof("gpt-4o", [replies(("qwen2.5-72b-instruct", 4))])
    a = verdict.answering(p)
    assert a["state"] == "differs" and a["differs_on"] == ["reply"] and a["label"] == "differs on reply"


def test_mixed_replies_carry_their_count_and_a_second_model_blocks_agree():
    p = prof("qwen2.5-0.5b-instruct", [replies(("qwen2.5-0.5b-instruct", 3), ("qwen2.5-7b-instruct", 2)),
                                       *tok("qwen2.5", ["qwen"])])
    a = verdict.answering(p)
    assert a["mixed"] == 2 and a["reply"] == "qwen2.5-0.5b-instruct"
    assert a["state"] == "unknown" and a["label"] == "names differ, same family"


# ---------------------------------------------------------------- AT2 differs on tokenizer, yellow on a TTY only
# ---------------------------------------------------------------- AT3 the self-report alone never decides differs
def test_at3_only_the_self_report_disagrees_is_unknown_with_it_listed(lens):
    p = prof("gpt-4o", [E("identity.name", "gpt-4o", 0.9, "endpoint:response.model"), replies(("gpt-4o", 5)),
                        *tok("openai-o200k", ["gpt", "phi"]),
                        E("identity.name", "Claude", 0.3, "probe:self_id")])
    a = verdict.answering(p)
    assert a["self_report"] == "Claude"
    assert a["state"] == "unknown" and a["differs_on"] == ["self-report"]
    assert any(w["source"] == "probe:self_id" for w in a["why"])
    out = show(lens, p)
    assert "self-report Claude" in line(out, "  answering:")


# ---------------------------------------------------------------- AT4 no reply_models: no line, golden unchanged
def test_at4_no_reply_models_no_line_and_the_show_golden_is_byte_identical(tmp_path):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        files = tmp_path / "files"
        ps = cat.build(lens, files)
        for p in ps:
            assert verdict.answering(p) is None and verdict.exposure(p) is None
        golden = json.loads(cat.GOLDEN.read_text())
        assert cat.without_indicators_text(cat.show_texts(lens, files)) == golden["cases"]
    finally:
        lens.close()


def test_at4_profile_without_reply_models_prints_no_answering_line(lens):
    p = prof("gpt-4o", [E("identity.name", "gpt-4o", 0.9, "endpoint:response.model"), *tok("qwen2.5", ["qwen"])])
    assert verdict.answering(p) is None
    out = show(lens, p, "--evidence")
    assert "answering:" not in out and "exposure:" not in out


# ---------------------------------------------------------------- AT5 exposure
def test_at5_public_listing_and_replies():
    p = prof("m", [E("deployment.auth", "public listing", 0.9, "keyless:auth"), replies(("m", 2))])
    x = verdict.exposure(p)
    assert x["listing"] == "open" and x["chat"] == "answered"
    assert x["label"] == "listing open · chat answered"


def test_at5_auth_none_chat_open_without_a_key():
    p = prof("m", [E("deployment.auth_header_used", "none", 0.9, "endpoint:auth_header"), replies(("m", 2))])
    x = verdict.exposure(p)
    assert x["chat"] == "open without a key" and "chat open without a key" in x["label"]


def test_at5_listing_paths_all_auth_required_is_key_required():
    rows = [{"path": f"/p{i}", "auth": "none", "status": 401, "class": "auth required"} for i in range(3)]
    rows.append({"path": "/k", "auth": "key", "status": 200, "class": "listing", "count": 2})
    p = prof("m", [E("deployment.listing_paths", rows, 0.9, "catalogue:paths:none")])
    x = verdict.exposure(p)
    assert x["listing_paths"] == "key required" and x["listing"] == "unknown"
    rows2 = [{"path": "/api/tags", "auth": "none", "status": 200, "class": "listing (first page)"}]
    assert verdict.exposure(prof("m", [E("deployment.listing_paths", rows2, 0.9, "catalogue:paths:none")]))[
        "listing_paths"] == "open"


def test_at5_required_auth_is_key_required_and_nothing_stored_is_none():
    p = prof("m", [E("deployment.auth", "required (bearer)", 0.8, "keyless:auth")])
    assert verdict.exposure(p)["listing"] == "key required"
    assert verdict.exposure(prof("m", [])) is None


def test_at5_show_prints_the_exposure_line_and_evidence_adds_why(lens):
    p = prof("m", [E("deployment.auth", "public listing", 0.9, "keyless:auth"), replies(("m", 2))])
    out = show(lens, p)
    ln = line(out, "  exposure:")
    assert ln == "  exposure: listing open · chat answered (evidence, not a verdict)"
    lines = out.splitlines()
    assert lines[lines.index(ln) - 2].startswith(f"[{p.id}] endpoint:")      # at the top, under the header
    ev = show(lens, p, "--evidence")
    assert any(x.startswith("    why: deployment.auth") for x in ev.splitlines())
    assert sum(x.startswith("    would change:") for x in ev.splitlines()) == 2
    assert "    why:" not in out and "would change" not in out


# ---------------------------------------------------------------- AT6 hostile values, wrong types
def test_at6_hostile_values_are_scrubbed_cut_and_escaped_on_print(lens):
    long_id = "gpt-4o" + ("\x1b[31m\r" * 2000)
    key = "sk-" + "A1b2C3d4" * 6
    p = prof(long_id, [replies((key, 3)), E("identity.name", "x\x1b]0;t\x07" * 400, 0.3, "probe:self_id")])
    a = verdict.answering(p)
    assert key not in json.dumps(a)
    assert len(a["asked"]) <= verdict.VALUE_MAX and len(a["self_report"]) <= verdict.VALUE_MAX
    out = show(lens, p, "--evidence")
    head = out.split("  identity", 1)[0].split("  deployment", 1)[0]       # the header, the two lines and their why
    assert "  answering:" in head and "    would change:" in head
    assert key not in head and "\x1b" not in head and "\r" not in head
    assert len(line(out, "  answering:")) < 600


WEIRD = [None, 0, 7, -1.5, True, "", "x", [], ["a", 1, None], {}, {"models": "x"}, {"models": [1, None, {"model": 3}]},
         {"replies": "n", "models": [{"model": None, "count": "x"}]}, [{"auth": "none", "class": 5}], [None, "row"]]
FIELDS = ["deployment.reply_models", "deployment.tokenizer_check", "deployment.tokenizer_families",
          "architecture.tokenizer", "deployment.auth",
          "deployment.auth_header_used", "deployment.listing_paths", "identity.name"]


def test_at6_never_raises_on_wrong_types_time_boxed():
    rnd = random.Random(500)
    end = time.monotonic() + 2.0
    n = 0
    while time.monotonic() < end:
        fields = {f: FieldResult(value=rnd.choice(WEIRD), confidence=rnd.random(), sources=rnd.choice([[], ["s"]]))
                  for f in rnd.sample(FIELDS, rnd.randint(0, len(FIELDS)))}
        ev = [Evidence(field=rnd.choice(FIELDS), value=rnd.choice(WEIRD), confidence=rnd.random(),
                       source=rnd.choice(["probe:self_id", "measure:replies", "x"])) for _ in range(rnd.randint(0, 4))]
        p = ModelProfile(id="cccc00000001", target=Target(kind=rnd.choice(["endpoint", "file"]), location="x",
                                                          model_hint=rnd.choice([None, "", "gpt-4o"])),
                         fields=fields, evidence=ev)
        for fn in (verdict.answering, verdict.exposure):
            r = fn(p)
            assert r is None or isinstance(r, dict)
            json.dumps(r)
        json.dumps(plugin_api.profile_verdicts(p))
        n += 1
    assert n > 50
    assert verdict.answering(None) is None and verdict.exposure("junk") is None
    assert plugin_api.profile_verdicts(None) == {"answering": None, "exposure": None}


# ---------------------------------------------------------------- AT7 JSON unchanged, plugin_api accessor
def test_at7_show_json_carries_no_new_key_and_profile_verdicts_is_plain_json(lens):
    p = prof("gpt-4o", [E("deployment.auth", "public listing", 0.9, "keyless:auth"), replies(("gpt-4o", 2))])
    lens.store.save(p)
    r = CliRunner().invoke(cli.main, ["show", p.id, "--format", "json"], obj=lens)
    assert r.exit_code == 0
    doc = json.loads(r.output)
    assert "verdicts" not in doc and "answering" not in r.output and "would_change" not in r.output
    v = plugin_api.profile_verdicts(p)
    assert set(v) == {"answering", "exposure"}
    assert json.loads(json.dumps(v)) == v
    assert "profile_verdicts" in plugin_api.__all__


def test_lines_only_in_show_never_in_probe_or_refine_output(lens, capsys):
    p = prof("gpt-4o", [E("deployment.auth", "public listing", 0.9, "keyless:auth"), replies(("gpt-4o", 2))])
    cli._print_profile(p)
    out = capsys.readouterr().out
    assert "answering:" not in out and "exposure:" not in out


def test_m1_uncounted_replies_block_agree():
    ev = replies(("gpt-4o", 5)).value | {"other": 7}
    p = prof("gpt-4o", [E("identity.name", "gpt-4o", 0.9, "endpoint:response.model"),
                        E("deployment.reply_models", ev, 0.8, "measure:replies"), *tok("openai-o200k", ["gpt", "phi"])])
    a = verdict.answering(p)
    assert a["state"] == "unknown" and a["label"] == verdict.LABEL_UNKNOWN
