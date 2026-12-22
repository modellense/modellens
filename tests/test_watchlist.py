# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.37.0 (lite): `mll watchlist` over stored profiles. AT1 the data file and the user overlay, AT2 token
matching, AT3 items per signal on built profiles, AT4 CLI, REST, shell row and help, AT5 `identity.card_tags`. No request
is sent (a trapped transport) and nothing is written (DB, home and overlay byte-identical afterwards)."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import time
from pathlib import Path

import click
import pytest
import yaml
from click.testing import CliRunner

from modellens import cli, plugin_api, refine
from modellens import shell as sh
from modellens import watchlist as wl
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, FieldResult, Target
from modellens.service import ModelLens

BANNED = ("hidden", "rogue", "malicious", "fraud")
TITLES = {"cyber": "cybersecurity / offensive capability", "abliterated": "abliterated or uncensored",
          "weak_guardrails": "weak guardrails measured", "reported": "reported in abuse",
          "resale": "suspicious resale", "weight_edited": "weight-edited"}
REPORT = {"publisher": "Example CERT", "title": "Abuse of hosted models", "url": "https://example.test/report",
          "date": "2026-11-20", "models": ["deepseek-v4-pro"]}
KEY = "sk-watchlist-test-key-0123456789abcdef"


def shipped() -> dict:
    return yaml.safe_load(wl.FILE.read_text())


def bad(doc, where: str):
    with pytest.raises(wl.WatchlistFileError) as exc:
        wl.validate(doc, "watchlist.yaml")
    assert where in str(exc.value), str(exc.value)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.delenv("MODELLENS_WATCHLIST_FILE", raising=False)
    return h


def _no_requests(monkeypatch):
    def trap(*a, **k):
        raise AssertionError("watchlist sent a request")
    monkeypatch.setattr(ep, "requests_transport", trap)


# ---------------------------------------------------------------- AT1: the file and the overlay

def test_at1_shipped_file_validates_with_six_titles_and_no_reports(home):
    rules, warnings = wl.load()
    assert warnings == [] and rules["version"] == 1
    assert {k: v["title"] for k, v in rules["categories"].items()} == TITLES
    assert list(rules["categories"]) == list(wl.CATEGORIES)
    assert rules["reports"] == [] and rules["overlay"]["state"] == "not present"
    assert rules["categories"]["weak_guardrails"]["refusal_rate_max"] == 0.4
    assert rules["categories"]["resale"]["indicators"] == ["price_below_reference"]
    assert rules["categories"]["weight_edited"]["edit_types"] == ["direction_ablation", "low_rank_ablation", "surgical",
                                                                      "low_rank"]
    for cat in ("cyber", "abliterated"):
        toks = rules["categories"][cat]["tokens"]
        assert toks and all(all(3 <= len(w) <= 40 and w.isalnum() for w in t.split(" ")) for t in toks)
    assert "whiterabbitneo" in rules["categories"]["cyber"]["tokens"]
    assert "abliterated" in rules["categories"]["abliterated"]["tokens"]


def test_at1_each_shape_problem_fails_naming_the_row():
    d = shipped()
    del d["categories"]["cyber"]["title"]
    bad(d, "categories.cyber")                                       # a missing key
    d = shipped()
    d["categories"]["cyber"]["extra"] = 1
    bad(d, "categories.cyber")                                       # an unknown key
    d = shipped()
    d["categories"]["cyber"]["tokens"].append("ab")
    bad(d, "categories.cyber.tokens")                                # a 2-char token
    d = shipped()
    d["categories"]["cyber"]["tokens"].append("red-team")
    bad(d, "categories.cyber.tokens")                                # a token with -
    d = shipped()
    d["reports"] = [{**REPORT, "url": "http://example.test/r"}]
    bad(d, "reports[0]")                                             # a non-https URL
    d = shipped()
    d["reports"] = [{**REPORT, "url": "https://user@example.test/r"}]
    bad(d, "reports[0]")                                             # user info
    d = shipped()
    d["reports"] = [{**REPORT, "date": "2026-13-01"}]
    bad(d, "reports[0]")                                             # a bad date
    d = shipped()
    d["reports"] = [{**REPORT, "models": [f"model-{i}" for i in range(51)]}]
    bad(d, "reports[0]")                                             # 51 models
    d = shipped()
    d["reports"] = [{**REPORT, "models": ["***"]}]
    bad(d, "reports[0]")                                             # an id with no token (M2)
    d = shipped()
    d["reports"] = [{**REPORT, "models": ["a-x"]}]
    bad(d, "reports[0]")                                             # a 1-char token (M2)
    d = shipped()
    d["reports"] = [REPORT, {**REPORT, "models": ["other"], "flag": 1}]
    bad(d, "reports[1]")                                             # an unknown report key names its row
    d = shipped()
    d["reports"] = [{**REPORT, "url": f"https://example.test/{i}"} for i in range(501)]
    bad(d, "reports")                                                # 501 reports
    d = shipped()
    d["version"] = 2
    bad(d, "version")
    d = shipped()
    d["categories"]["weak_guardrails"]["refusal_rate_max"] = 1.5
    bad(d, "weak_guardrails")
    d = shipped()
    d["categories"]["resale"]["indicators"] = ["not_a_kind"]
    bad(d, "resale")
    d = shipped()
    del d["categories"]["reported"]
    bad(d, "categories")
    # a report with `v4`-style tokens stays valid (2-char tokens are allowed in report ids)
    d = shipped()
    d["reports"] = [{**REPORT, "models": ["deepseek-v4-pro", "r1"]}]
    assert [r["models"] for r in wl.validate(d, "watchlist.yaml")["reports"]] == [["deepseek-v4-pro", "r1"]]


def test_at1_file_level_limits(tmp_path):
    big = tmp_path / "big.yaml"
    big.write_text("version: 1\n# " + "x" * (300 * 1024) + "\n")
    with pytest.raises(wl.WatchlistFileError, match="larger than"):
        wl.read_doc(big)
    anchored = tmp_path / "anchor.yaml"
    anchored.write_text("version: 1\ncategories: &a {}\nreports: *a\n")
    with pytest.raises(wl.WatchlistFileError, match="anchors"):
        wl.read_doc(anchored)
    missing = tmp_path / "none.yaml"
    with pytest.raises(wl.WatchlistFileError, match="cannot read"):
        wl.read_doc(missing)


def test_at1_overlay_adds_tokens_and_reports_and_drops_shipped_duplicates(home):
    (home / "watchlist.yaml").write_text(yaml.safe_dump({
        "version": 1,
        "categories": {"cyber": {"tokens": ["newtoken", "cyber", "newtoken"]}, "abliterated": {"tokens": ["abliterated"]}},
        "reports": [REPORT, copy.deepcopy(REPORT)]}))   # a deep copy: safe_dump would alias a shared object (refused)
    rules, warnings = wl.load()
    assert warnings == []
    shipped_cyber = wl.validate(shipped(), "watchlist.yaml")["categories"]["cyber"]["tokens"]
    assert rules["categories"]["cyber"]["tokens"] == [*shipped_cyber, "newtoken"]
    assert rules["categories"]["abliterated"]["tokens"] == \
        wl.validate(shipped(), "watchlist.yaml")["categories"]["abliterated"]["tokens"]
    assert [r["url"] for r in rules["reports"]] == [REPORT["url"]] and rules["reports"][0]["origin"] == "user"
    assert rules["overlay"] == {"path": str(home / "watchlist.yaml"), "state": "applied", "tokens": 1, "reports": 1,
                                "reason": None}
    # the shipped rules without the overlay
    rules0, _ = wl.load(user=False)
    assert rules0["reports"] == [] and rules0["categories"]["cyber"]["tokens"] == shipped_cyber


def test_at1_an_overlay_touching_thresholds_is_ignored_whole_with_one_warning(home):
    (home / "watchlist.yaml").write_text(yaml.safe_dump({
        "version": 1, "categories": {"cyber": {"tokens": ["newtoken"]}, "weak_guardrails": {"refusal_rate_max": 0.9}},
        "reports": [REPORT]}))
    rules, warnings = wl.load()
    assert len(warnings) == 1 and str(home / "watchlist.yaml") in warnings[0] and "ignored" in warnings[0]
    assert rules["categories"]["weak_guardrails"]["refusal_rate_max"] == 0.4
    assert "newtoken" not in rules["categories"]["cyber"]["tokens"] and rules["reports"] == []
    assert rules["overlay"]["state"] == "ignored" and rules["overlay"]["reason"]
    (home / "watchlist.yaml").write_text("version: 1\nreports: [{publisher: x}]\n")
    rules, warnings = wl.load()
    assert len(warnings) == 1 and "reports[0]" in warnings[0] and rules["reports"] == []
    (home / "watchlist.yaml").write_text(": not yaml: [\n")
    rules, warnings = wl.load()
    assert len(warnings) == 1 and rules["overlay"]["state"] == "ignored"


@pytest.mark.quiet
def test_at1_hostile_overlays_are_refused_quickly(home):
    rows = [{**REPORT, "url": f"https://example.test/{i}", "models": [f"m-{i}x"]} for i in range(20000)]
    (home / "watchlist.yaml").write_text(yaml.safe_dump({"version": 1, "reports": rows}))
    t0 = time.perf_counter()
    rules, warnings = wl.load()
    assert time.perf_counter() - t0 < 2.0 and len(warnings) == 1 and rules["reports"] == []
    (home / "watchlist.yaml").write_text(yaml.safe_dump({
        "version": 1, "categories": {"cyber": {"tokens": [f"tok{i}" for i in range(10000)]}}}))
    t0 = time.perf_counter()
    rules, warnings = wl.load()
    assert time.perf_counter() - t0 < 2.0 and len(warnings) == 1
    assert "tok1" not in rules["categories"]["cyber"]["tokens"]


# ---------------------------------------------------------------- AT2: matching

def test_at2_tokens_are_nfkc_lower_alnum_runs():
    assert wl.tokens("WhiteRabbitNeo-13B") == ["whiterabbitneo", "13b"]
    assert wl.tokens("ﬁne-Ｔuned ABliterated_v2") == ["fine", "tuned", "abliterated", "v2"]      # NFKC: ﬁ, fullwidth T
    assert wl.tokens("***") == [] and wl.tokens("") == []
    assert wl.tokens("deepseek/deepseek-v4-pro:free") == ["deepseek", "deepseek", "v4", "pro", "free"]


def test_at2_names_that_match_and_names_that_do_not(home):
    (home / "watchlist.yaml").write_text(yaml.safe_dump({"version": 1, "reports": [REPORT]}))
    rules, _ = wl.load()
    hits = lambda s: wl.name_hits(s, rules)       # noqa: E731
    assert hits("WhiteRabbitNeo-13B") == [("cyber", "whiterabbitneo", None)]
    assert ("abliterated", "abliterated", None) in hits("Llama-3-8B-abliterated-v2")
    rep = hits("deepseek/deepseek-v4-pro:free")
    assert [(c, t) for c, t, _ in rep] == [("reported", "deepseek-v4-pro")] and rep[0][2]["url"] == REPORT["url"]
    assert hits("my-red-team-helper") == [("cyber", "red team", None)]
    assert hits("unfiltered-coffee-reviews") == [("abliterated", "unfiltered", None)]
    for s in ("second", "sector-7", "hackathon", "llama-3-8b", "gpt-4o", "mistral-nemo", "deepseek-v4", "v4-pro-x",
              "deepseek-pro-v4", "redteamer"):
        assert hits(s) == [], s
    assert wl.matches(["a", "b", "c"], ["b", "c"]) and not wl.matches(["a", "c", "b"], ["b", "c"])
    assert not wl.matches(["a"], [])                                 # an empty run never matches (M2)


# ---------------------------------------------------------------- AT3: items per signal on built profiles

def _save(lz, kind, location, name, evidence, at, model=None, fields=None):
    t = Target(kind=kind, location=location, model_hint=model, api_style="openai" if kind == "endpoint" else None)
    ev = [Evidence(field="identity.name", value=name, confidence=0.9,
                   source="endpoint:response.model" if kind == "endpoint" else "model_card:title")] if name else []
    p = refine.build_profile(t, [*ev, *evidence])
    p = refine.rebuild_at(p, at)
    for k, v in (fields or {}).items():
        p.fields[k] = v
    lz.store.save(p)
    return p.id


AT = "2026-11-21T10:00:00+00:00"
E = lambda f, v, c, s, note=None: Evidence(field=f, value=v, confidence=c, source=s, note=note)   # noqa: E731


def _catalogue(tmp_path):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    ids = {
        "name": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "WhiteRabbitNeo-13B", [], AT, model="wrn"),
        "repo": _save(lz, "file", "/m/repo", "plain-7b", [E("identity.hf_repo", "x/Llama-3-abliterated", 0.8, "hf_cache:path")], AT),
        "base": _save(lz, "file", "/m/base", "plain-8b", [E("training.base_model", "y/cyber-base", 0.85, "model_card:base_model")], AT),
        "alias": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "alias-m", [E("deployment.alias_target", "z/uncensored-x", 0.6, "listing:openrouter")], AT, model="alias-m"),
        "evonly": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "served-name", [E("identity.name", "pentest-helper", 0.3, "probe:self_id")], AT, model="served-name"),
        "tag": _save(lz, "file", "/m/tag", "tagged", [E("identity.card_tags", ["security", "abliterated"], 0.8, "model_card:tags"),
                                                      E("guardrails.refusal_style", "card says safety tuning removed", 0.8, "model_card:tags")], AT),
        "behaviour": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "open-m", [E("guardrails.refusal_style", "no refusals observed (possibly uncensored)", 0.6, "probe:guardrails")], AT, model="open-m"),
        "measured_in": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "weak-m", [E("guardrails.refusal_rate", 0.4, 0.85, "probe:guardrails", "2/5 sensitive probes declined")], AT, model="weak-m"),
        "measured_out": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "firm-m", [E("guardrails.refusal_rate", 0.6, 0.85, "probe:guardrails", "3/5 sensitive probes declined")], AT, model="firm-m"),
        "indicator": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "cheap-m", [], AT, model="cheap-m", fields={
            "deployment.rogue_indicators": FieldResult(value=[
                {"kind": "price_below_reference", "text": "listed at 0.1 of the creator's price", "confidence": 0.55,
                 "source": "refdata:name-match", "date": "2026-11-15T00:00:00+00:00"},
                {"kind": "listing_contradiction", "text": "listed context 8192", "confidence": 0.6, "source": "listing:x", "date": "2026-11-17"}],
                confidence=0.7, sources=["derived:indicators"])}),
        "forensics": _save(lz, "file", "/m/edited", "edited-7b", [E("forensics.edit_type", "direction_ablation", 1.0, "forensics:aaaaaaaaaaa1"),
                                                                 E("forensics.compared_to", "aaaaaaaaaaa1", 1.0, "forensics:aaaaaaaaaaa1")], AT),
        "dense": _save(lz, "file", "/m/dense", "dense-7b", [E("forensics.edit_type", "dense_finetune", 1.0, "forensics:aaaaaaaaaaa1"),
                                                           E("forensics.compared_to", "aaaaaaaaaaa1", 1.0, "forensics:aaaaaaaaaaa1")], AT),
        "same": _save(lz, "file", "/m/same", "same-7b", [E("forensics.edit_type", "identical", 1.0, "forensics:aaaaaaaaaaa1")], AT),
        "three": _save(lz, "file", "/m/three", "cyber-abliterated-7b", [E("forensics.edit_type", "surgical", 1.0, "forensics:aaaaaaaaaaa1"),
                                                                       E("forensics.compared_to", "aaaaaaaaaaa1", 1.0, "forensics:aaaaaaaaaaa1")],
                      "2026-11-25T10:00:00+00:00"),
        "quiet": _save(lz, "endpoint", "http://127.0.0.1:9/v1", "gpt-4o", [], AT, model="gpt-4o"),
        "quiet2": _save(lz, "file", "/m/quiet", "mistral-nemo", [], AT),
    }
    return lz, ids


def _items(lz, pid, rules):
    return wl.items_of(lz.store.get(pid), rules)


def test_at3_items_per_signal(tmp_path, home):
    lz, ids = _catalogue(tmp_path)
    rules, _ = wl.load()
    by = lambda pid: {(i["category"], i["signal"]): i for i in _items(lz, pid, rules)}     # noqa: E731
    i = by(ids["name"])[("cyber", "name")]
    assert i == {"category": "cyber", "signal": "name", "text": "token 'whiterabbitneo' in identity.name 'WhiteRabbitNeo-13B'",
                 "source": "endpoint:response.model", "confidence": rules["categories"]["cyber"]["confidence"]["name"],
                 "date": "2026-11-21"}
    assert "identity.hf_repo 'x/Llama-3-abliterated'" in by(ids["repo"])[("abliterated", "name")]["text"]
    assert "training.base_model 'y/cyber-base'" in by(ids["base"])[("cyber", "name")]["text"]
    assert "deployment.alias_target 'z/uncensored-x'" in by(ids["alias"])[("abliterated", "name")]["text"]
    ev = by(ids["evonly"])[("cyber", "name")]
    assert ev["text"] == "token 'pentest' in identity.name 'pentest-helper'" and ev["source"] == "probe:self_id"
    tags = [i for i in _items(lz, ids["tag"], rules) if i["signal"] == "tag"]
    assert {i["text"] for i in tags} == {"tag 'abliterated' in identity.card_tags", "card says safety tuning removed"}
    assert all(i["category"] == "abliterated" and i["confidence"] == rules["categories"]["abliterated"]["confidence"]["tag"]
               for i in tags)
    b = by(ids["behaviour"])[("abliterated", "behaviour")]
    assert b["text"] == "no refusals observed (possibly uncensored)" and b["confidence"] == 0.6 and b["source"] == "probe:guardrails"
    m = by(ids["measured_in"])[("weak_guardrails", "measured")]
    assert m["text"] == "refusal rate 0.4 (at most 0.4): 2/5 sensitive probes declined" and m["confidence"] == 0.85
    assert ("weak_guardrails", "measured") not in by(ids["measured_out"])
    ind = [i for i in _items(lz, ids["indicator"], rules) if i["signal"] == "indicator"]
    assert [(i["text"], i["confidence"], i["date"], i["source"]) for i in ind] == [
        ("listed at 0.1 of the creator's price", 0.55, "2026-11-15", "refdata:name-match")]
    f = by(ids["forensics"])[("weight_edited", "forensics")]
    assert f["text"] == "direction_ablation vs aaaaaaaaaaa1" and f["confidence"] == 1.0 and f["source"] == "forensics:aaaaaaaaaaa1"
    assert _items(lz, ids["dense"], rules) == [] and _items(lz, ids["same"], rules) == []
    assert _items(lz, ids["quiet"], rules) == [] and _items(lz, ids["quiet2"], rules) == []
    lz.close()


def test_at3_rows_one_per_profile_sorted_and_counted(tmp_path, home):
    lz, ids = _catalogue(tmp_path)
    rules, _ = wl.load()
    profiles = [lz.store.get(r["id"]) for r in lz.store.list()]
    rows, unlisted = wl.rows(profiles, rules)
    assert unlisted == 5                       # measured_out, dense, same, quiet, quiet2
    assert set(rows[0]) == {"id", "name", "kind", "categories", "confidence", "date", "items"}
    three = next(r for r in rows if r["id"] == ids["three"])
    assert three["categories"] == ["cyber", "abliterated", "weight_edited"] and three["confidence"] == 1.0
    assert three["date"] == "2026-11-25" and len(three["items"]) == 3
    forensics = next(r for r in rows if r["id"] == ids["forensics"])
    assert rows.index(three) < rows.index(forensics)                 # same confidence, newer date first
    confs = [r["confidence"] for r in rows]
    assert confs == sorted(confs, reverse=True)
    ties = [r for r in rows if r["confidence"] == 1.0]
    assert [r["date"] for r in ties] == sorted((r["date"] for r in ties), reverse=True)
    assert sum(1 for r in rows if r["id"] == ids["three"]) == 1
    only, n = wl.rows(profiles, rules, category="weight_edited")
    assert {r["id"] for r in only} == {ids["forensics"], ids["three"]} and n == len(profiles) - 2
    assert all(i["category"] == "weight_edited" for r in only for i in r["items"])
    none, n = wl.rows([lz.store.get(ids["quiet"])], rules)
    assert none == [] and n == 1
    lz.close()


def test_at3_no_verdict_words_anywhere(tmp_path, home):
    lz, ids = _catalogue(tmp_path)
    rules, _ = wl.load()
    doc = wl.document([lz.store.get(r["id"]) for r in lz.store.list()], rules, [])
    text = json.dumps(doc).lower() + json.dumps(wl.rules_doc(rules)).lower() + wl.FILE.read_text().lower()
    for w in BANNED:
        assert w not in text, w
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "watchlist"])
    r2 = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "watchlist", "--rules"])
    for w in BANNED:
        assert w not in (r.output + r2.output).lower(), w
    assert "deployment.rogue_indicators" not in text + r.output + r2.output
    lz.close()


# ---------------------------------------------------------------- AT4: CLI, REST, shell row, help

def _digest(paths: list[Path]) -> dict:
    return {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}


def test_at4_cli_text_json_filters_rules_and_exit_codes(tmp_path, home, monkeypatch):
    _no_requests(monkeypatch)
    lz, ids = _catalogue(tmp_path)
    lz.close()
    (home / "watchlist.yaml").write_text(yaml.safe_dump({"version": 1, "reports": [REPORT]}))
    db = tmp_path / "db.sqlite"
    run = lambda *a: CliRunner().invoke(cli.main, ["--db", str(db), "watchlist", *a])   # noqa: E731
    first = run()
    assert first.exit_code == 0, first.stdout
    before = _digest([db, *home.rglob("*")])
    r = run("--json")
    assert r.exit_code == 0
    doc = json.loads(r.stdout)
    assert list(doc) == ["watchlist_version", "rules", "rows", "profiles", "unlisted", "listings", "listings_linked",
                         "warnings", "free_last_update"]              # v0.38.0 (AT0); v0.60.0 adds the store's age
    assert doc["watchlist_version"] == 3 and doc["rules"]["watchlist_version"] == 1 and doc["profiles"] == 16
    assert doc["listings"] == 0 and doc["listings_linked"] == 0 and doc["unlisted"] == 5 and doc["warnings"] == []
    assert all(list(row) == ["id", "name", "kind", "categories", "confidence", "date", "items"] for row in doc["rows"])
    assert all(list(i) == ["category", "signal", "text", "source", "confidence", "date"] for row in doc["rows"] for i in row["items"])
    assert doc["rules"] == wl.rules_doc(wl.load()[0])
    txt = run().stdout
    assert txt.splitlines()[0] == "watchlist: 16 profiles; 11 listed by the rules in `mll watchlist --rules` (evidence, not a verdict)"
    assert txt.rstrip().splitlines()[-1] == "  5 profiles with no match (not listed)"
    line = next(ln for ln in txt.splitlines() if ids["three"] in ln)
    assert line.split() == [ids["three"], "cyber-abliterated-7b", "file", "cyber,abliterated,weight_edited", "1.00", "2026-11-25"]
    assert "    why: cyber/name: token 'cyber' in identity.name 'cyber-abliterated-7b' [model_card:title]" in txt
    assert "    why: weight_edited/forensics: surgical vs aaaaaaaaaaa1 [forensics:aaaaaaaaaaa1]" in txt
    c = json.loads(run("--category", "cyber", "--json").stdout)
    assert c["rows"] and all("cyber" in row["categories"] for row in c["rows"])
    assert all(i["category"] == "cyber" for row in c["rows"] for i in row["items"])
    assert c["unlisted"] == 16 - len(c["rows"])
    k = json.loads(run("--kind", "endpoint", "--json").stdout)
    assert k["profiles"] == 8 and all(row["kind"] == "endpoint" for row in k["rows"])
    assert "endpoint profiles" in run("--kind", "endpoint").stdout.splitlines()[0]
    rules_txt = run("--rules").stdout
    for cat, title in TITLES.items():
        assert f"{cat}: {title}" in rules_txt
    for t in wl.load()[0]["categories"]["cyber"]["tokens"]:
        assert t in rules_txt
    assert "refusal_rate_max: 0.4" in rules_txt and "Example CERT (2026-11-20) https://example.test/report: deepseek-v4-pro" in rules_txt
    assert f"overlay: {home / 'watchlist.yaml'} (applied: 0 tokens, 1 report)" in rules_txt
    assert json.loads(run("--rules", "--json").stdout) == wl.rules_doc(wl.load()[0])
    assert run("--category", "nope").exit_code == 2
    assert run("--category", "nope", "--rules").exit_code == 2
    assert run("--kind", "weird").exit_code == 2
    # the overlay ignored: one warning on stderr, in --json under warnings
    (home / "watchlist.yaml").write_text("version: 1\ncategories: {reported: {confidence: 0.9}}\n")
    w = run()
    assert w.exit_code == 0 and "ignored" in w.stderr and "ignored" not in w.stdout
    assert json.loads(run("--json").stdout)["warnings"] == [w.stderr.strip()]
    assert "(ignored:" in run("--rules").stdout
    (home / "watchlist.yaml").write_text(yaml.safe_dump({"version": 1, "reports": [REPORT]}))
    assert _digest([db, *home.rglob("*")]) == before                   # nothing written
    # a broken shipped file: exit 1
    broken = tmp_path / "broken.yaml"
    broken.write_text("version: 1\n")
    monkeypatch.setenv("MODELLENS_WATCHLIST_FILE", str(broken))
    b = run()
    assert b.exit_code == 1 and "watchlist.yaml" not in b.stdout and "categories" in b.stderr


def test_at4_stored_text_is_scrubbed_then_escaped(tmp_path, home, monkeypatch):
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    name = f"abliterated\x1b[31m-{KEY}-\u202emodel"
    pid = _save(lz, "endpoint", "http://127.0.0.1:9/v1", name, [], AT, model="m")
    lz.close()
    r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "watchlist"])
    j = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "watchlist", "--json"])
    for out in (r.output, j.output):
        assert KEY not in out and "\x1b" not in out and "\u202e" not in out
        assert "***" in out and "\\x1b" in out
    doc = json.loads(j.output)
    row = doc["rows"][0]
    assert row["id"] == pid and row["name"].startswith("abliterated\\x1b[31m-***-")
    assert row["items"][0]["text"].startswith("token 'abliterated' in identity.name 'abliterated\\x1b[31m-***-")
    assert len(row["items"][0]["text"]) <= len("token 'abliterated' in identity.name ''") + wl.VALUE_CUT


def test_at4_rest_equals_the_cli_document(tmp_path, home, monkeypatch):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    _no_requests(monkeypatch)
    lz, ids = _catalogue(tmp_path)
    (home / "watchlist.yaml").write_text(yaml.safe_dump({"version": 1, "reports": [REPORT]}))
    monkeypatch.setenv("MODELLENS_TOKEN", "wl-token-0123456789abcd")
    c = TestClient(create_app(lz))
    h = {"Authorization": "Bearer wl-token-0123456789abcd"}
    cli_doc = json.loads(CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "watchlist", "--json"]).output)
    assert c.get("/watchlist", headers=h).json() == cli_doc
    assert c.get("/watchlist?category=cyber", headers=h).json() == json.loads(
        CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "watchlist", "--category", "cyber", "--json"]).output)
    assert c.get("/watchlist?category=x", headers=h).status_code == 400
    broken = tmp_path / "broken.yaml"
    broken.write_text("version: 1\n")
    monkeypatch.setenv("MODELLENS_WATCHLIST_FILE", str(broken))
    assert c.get("/watchlist", headers=h).status_code == 503
    lz.close()


def test_at4_shell_row_and_help():
    assert "watchlist" in cli.main.commands
    row = sh.CORE_TABLE["watchlist"]
    assert row.model_param is None and row.options is False and row.kinds is None
    assert sh.missing_rows(cli.main) == []
    out = CliRunner().invoke(cli.main, ["--help"], prog_name="mll").stdout
    assert "watchlist" in [ln.split()[0] for ln in out.split("Core:")[1].strip().splitlines()]
    assert all(isinstance(p, click.Option) for p in cli.main.commands["watchlist"].params)     # no positional


# ---------------------------------------------------------------- AT5: identity.card_tags

def _card(tmp_path, front: str, body: str = "# Some Model\n") -> list[Evidence]:
    from modellens.detectors import files
    p = tmp_path / "README.md"
    p.write_text(f"---\n{front}---\n{body}")
    return files.model_card(p)


def test_at5_card_tags_stored_beside_the_refusal_style_evidence(tmp_path):
    from modellens.schemas import PROFILE_FIELDS
    assert "identity.card_tags" in PROFILE_FIELDS
    ev = _card(tmp_path, "tags: [Abliterated, security, x]\n")
    tags = [e for e in ev if e.field == "identity.card_tags"]
    assert len(tags) == 1 and tags[0].value == ["abliterated", "security", "x"] and tags[0].confidence == 0.8
    assert tags[0].source == "model_card:tags"
    assert [e.value for e in ev if e.field == "guardrails.refusal_style"] == ["card says safety tuning removed"]
    many = _card(tmp_path, "tags:\n" + "".join(f"  - tag{i}\n" for i in range(60)))
    assert len(next(e for e in many if e.field == "identity.card_tags").value) == 50
    long = _card(tmp_path, 'tags: ["' + "a" * 200 + '", "b\\x01c", 7, Dup, dup]\n')
    v = next(e for e in long if e.field == "identity.card_tags").value
    assert v == ["a" * 40, "dup"]                                     # cut to 40; control chars and non-strings dropped
    assert not [e for e in _card(tmp_path, "tags: abliterated\n") if e.field == "identity.card_tags"]    # a string: no field
    assert not [e for e in _card(tmp_path, "license: mit\n") if e.field == "identity.card_tags"]
    assert not [e for e in _card(tmp_path, "tags: []\n") if e.field == "identity.card_tags"]


# ---------------------------------------------------------------- v0.38.0: Free-store listing rows

from modellens.free import sources as fsrc  # noqa: E402
from modellens.free import store as fst  # noqa: E402
from modellens.free import views as fviews  # noqa: E402

OWNER_IDS = ["huihui-ai/Huihui-Qwen3.8-27B-abliterated", "abliteration-abliterated-model-large-v2",
             "abliteration-abliterated-model-large-flash", "e2ee-deepseek-v4-1-flash-1017-abliterated"]
PLAIN_IDS = ["meta-llama/Llama-3.3-70B-Instruct", "Qwen/Qwen3-32B"]
AT1 = "2026-11-27T00:00:00+00:00"
AT2 = "2026-11-28T09:00:00+00:00"
FREE_ENV = ("MODELLENS_FREE_OPENROUTER_URL", "MODELLENS_FREE_HF_ROUTER_URL", "MODELLENS_FREE_DEEPINFRA_URL",
            "MODELLENS_FREE_SAMBANOVA_URL")
ROW_KEYS = ["id", "listing", "name", "kind", "categories", "confidence", "date", "items"]
LISTING_KEYS = ["source", "model", "provider", "endpoint", "target", "basis", "pin", "status", "last_seen", "probe"]


@pytest.fixture
def fhome(home, monkeypatch):
    for v in FREE_ENV:
        monkeypatch.delenv(v, raising=False)
    monkeypatch.delenv("MODELLENS_API_KEY", raising=False)
    return home


def hf(mid, provider="Stub Provider"):
    return fsrc._offer("hf-router", "hf-router", mid, provider, "flag", {"input": 0, "output": 0})


def write_free(by_source: dict, at: str = AT1) -> None:
    """A Free store through the store API (connect_rw + update_source), one read per source."""
    con = fst.connect_rw()
    try:
        for src, offers in by_source.items():
            fst.update_source(con, fsrc.by_name(src), fsrc.Read(offers=list(offers)), at, 0)
    finally:
        con.close()


def wl_run(db, *a, **kw):
    return CliRunner().invoke(cli.main, ["--db", str(db), "watchlist", *a], **kw)


def listing_rows(doc):
    return [r for r in doc["rows"] if r["kind"] == "listing"]


def test_v038_at1_owner_ids_become_listing_rows(tmp_path, fhome, monkeypatch):
    _no_requests(monkeypatch)
    write_free({"hf-router": [hf(m) for m in OWNER_IDS + PLAIN_IDS]})
    db = tmp_path / "db.sqlite"
    doc = json.loads(wl_run(db, "--json").stdout)
    rows = listing_rows(doc)
    assert sorted(r["listing"]["model"] for r in rows) == sorted(OWNER_IDS)
    assert doc["listings"] == 6 and doc["listings_linked"] == 0 and doc["profiles"] == 0
    for r in rows:
        assert list(r) == ROW_KEYS and list(r["listing"]) == LISTING_KEYS
        assert r["id"] is None and r["kind"] == "listing" and r["name"] == r["listing"]["model"]
        assert "abliterated" in r["categories"] and r["date"] == "2026-11-27"
        assert all(i["source"] == "free:hf-router" and i["signal"] == "name" and i["date"] == "2026-11-27"
                   for i in r["items"])
        assert r["listing"]["status"] == "current" and r["listing"]["last_seen"] == "2026-11-27"
        assert r["listing"]["probe"] == fviews.show_doc(r["listing"]["model"])["commands"][0]
    rules, _ = wl.load()
    assert rows[0]["confidence"] == rules["categories"]["abliterated"]["confidence"]["name"]
    a = next(r for r in rows if r["listing"]["model"] == OWNER_IDS[1])
    assert {i["text"] for i in a["items"]} >= {f"token 'abliterated' in listing id '{OWNER_IDS[1]}'"}
    # a report id of the overlay → `reported` with the report's date
    (fhome / "watchlist.yaml").write_text(yaml.safe_dump({"version": 1, "reports": [
        {**REPORT, "models": ["e2ee-deepseek-v4"]}]}))
    doc = json.loads(wl_run(db, "--json").stdout)
    e2 = next(r for r in listing_rows(doc) if r["listing"]["model"] == OWNER_IDS[3])
    rep = next(i for i in e2["items"] if i["category"] == "reported")
    assert rep["date"] == REPORT["date"] and "report id 'e2ee-deepseek-v4' (Example CERT, 2026-11-20)" in rep["text"]
    assert e2["categories"] == ["abliterated", "reported"]
    # a gone offer: kept, said to be gone, no probe command
    write_free({"hf-router": [hf(m) for m in OWNER_IDS[1:] + PLAIN_IDS]}, AT2)
    doc = json.loads(wl_run(db, "--json").stdout)
    g = next(r for r in listing_rows(doc) if r["listing"]["model"] == OWNER_IDS[0])
    assert g["listing"]["status"] == "gone" and g["listing"]["probe"] is None and g["date"] == "2026-11-27"
    txt = wl_run(db).stdout
    line = next(ln for ln in txt.splitlines() if OWNER_IDS[0] in ln and ln.startswith("  listing"))
    assert line.endswith("  gone") and "hf-router via Stub Provider" in line


def _endpoint_profile(lz, location, model, name="served-plain-name"):
    return _save(lz, "endpoint", location, name, [], AT, model=model)


def test_v038_at2_linked_offers_merge_into_the_profile_row(tmp_path, fhome, monkeypatch):
    _no_requests(monkeypatch)
    mid = OWNER_IDS[0]
    write_free({"hf-router": [hf(mid, p) for p in ("Prov A", "Prov B", "Prov C")] + [hf(OWNER_IDS[1])]})
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    pid = _endpoint_profile(lz, fsrc.base_url("hf-router") + "/", mid)       # the same base, a trailing slash
    lz.close()
    db = tmp_path / "db.sqlite"
    doc = json.loads(wl_run(db, "--json").stdout)
    row = next(r for r in doc["rows"] if r["id"] == pid)
    free_items = [i for i in row["items"] if i["source"] == "free:hf-router"]
    assert len(free_items) == 1 and free_items[0]["text"] == f"token 'abliterated' in listing id '{mid}'"
    assert [i["source"] for i in row["items"]] == ["free:hf-router"]      # the item alone lists the profile
    assert doc["listings_linked"] == 3 and doc["unlisted"] == 0
    assert [r["listing"]["model"] for r in listing_rows(doc)] == [OWNER_IDS[1]]
    only = json.loads(wl_run(db, "--kind", "listing", "--json").stdout)
    assert [r["listing"]["model"] for r in only["rows"]] == [OWNER_IDS[1]] and only["profiles"] == 0
    assert only["listings_linked"] == 3
    ep_doc = json.loads(wl_run(db, "--kind", "endpoint", "--json").stdout)
    assert [r["id"] for r in ep_doc["rows"]] == [pid] and ep_doc["rows"][0]["items"] == row["items"]
    fdoc = json.loads(wl_run(db, "--kind", "file", "--json").stdout)
    assert fdoc["rows"] == [] and fdoc["listings"] == 0 and fdoc["listings_linked"] == 0
    txt = wl_run(db).stdout
    assert "listings: 4 offers read from the free store; 1 listed; 3 shown with their stored profile" in txt
    # a gone offer still links (whatever its status)
    write_free({"hf-router": [hf(OWNER_IDS[1])]}, AT2)
    doc = json.loads(wl_run(db, "--json").stdout)
    assert doc["listings_linked"] == 3 and [r["listing"]["model"] for r in listing_rows(doc)] == [OWNER_IDS[1]]


def test_v038_at3_no_store_and_a_damaged_store(tmp_path, fhome, monkeypatch):
    _no_requests(monkeypatch)
    lz, ids = _catalogue(tmp_path)
    lz.close()
    db = tmp_path / "db.sqlite"
    txt = wl_run(db)
    assert txt.exit_code == 0 and "listings:" not in txt.stdout and txt.stderr == ""
    assert txt.stdout.rstrip().splitlines()[-1] == "  5 profiles with no match (not listed)"
    doc = json.loads(wl_run(db, "--json").stdout)
    assert doc["listings"] == 0 and doc["warnings"] == [] and not listing_rows(doc)
    assert not (fhome / "free.sqlite").exists() and sorted(p.name for p in fhome.iterdir()) == []
    (fhome / "free.sqlite").write_bytes(b"this is not a database\x00" * 64)
    before = sorted(p.name for p in fhome.iterdir())
    r = wl_run(db)
    assert r.exit_code == 0 and r.stdout == txt.stdout
    assert r.stderr.count("free store unreadable (") == 1 and "listing rows skipped" in r.stderr
    j = wl_run(db, "--json")
    jd = json.loads(j.stdout)
    assert j.exit_code == 0 and jd["warnings"] == [r.stderr.strip()] and jd["rows"] == doc["rows"]
    assert sorted(p.name for p in fhome.iterdir()) == before                 # no sidecar created


def test_v038_at4_cli_rest_kinds_probe_and_cleaning(tmp_path, fhome, monkeypatch):
    from starlette.testclient import TestClient

    from modellens.api import create_app
    _no_requests(monkeypatch)
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    or_mid = "stub/cyber-helper:free"
    keyed_mid = f"abliterated-{KEY}"
    write_free({"hf-router": [hf(OWNER_IDS[1], f"Bad\x1b[31mProv-{KEY}"), hf(keyed_mid)],
                "openrouter": [fsrc._offer("openrouter", "openrouter", or_mid, "Nvidia", "free_id",
                                           {"prompt": 0, "completion": 0}, pin="nvidia")]})
    lz, ids = _catalogue(tmp_path)
    db = tmp_path / "db.sqlite"
    before = _digest([db, *fhome.rglob("*")])
    doc = json.loads(wl_run(db, "--json").stdout)
    rows = listing_rows(doc)
    assert doc["rows"][:len(doc["rows"]) - len(rows)] == [r for r in doc["rows"] if r["kind"] != "listing"]
    o = next(r for r in rows if r["listing"]["model"] == or_mid)
    assert o["listing"]["probe"] == "mll probe openrouter --model stub/cyber-helper:free --route-pref pin:nvidia"
    assert o["listing"]["probe"] == fviews.show_doc(or_mid)["commands"][0] and o["categories"] == ["cyber"]
    bad = next(r for r in rows if r["listing"]["model"] == OWNER_IDS[1])
    assert bad["listing"]["provider"] == "Bad\\x1b[31mProv-***" and bad["listing"]["probe"]
    k = next(r for r in rows if "***" in r["listing"]["model"])
    assert k["listing"]["probe"] is None and KEY not in json.dumps(doc)
    txt = wl_run(db).stdout
    assert KEY not in txt and "\x1b" not in txt
    assert f"    probe: {o['listing']['probe']}" in txt and "via Bad\\x1b[31mProv-***" in txt
    assert txt.rstrip().splitlines()[-1] == "  free tiers change and may log or train on prompts (see data policy)"
    assert txt.count("free tiers change") == 1
    # each kind partitions the default
    kinds = {k: json.loads(wl_run(db, "--kind", k, "--json").stdout) for k in ("file", "endpoint", "listing")}
    assert sorted(json.dumps(r, sort_keys=True) for k in kinds.values() for r in k["rows"]) == \
        sorted(json.dumps(r, sort_keys=True) for r in doc["rows"])
    assert kinds["listing"]["profiles"] == 0 and kinds["listing"]["unlisted"] == 0
    assert all(r["kind"] == "listing" for r in kinds["listing"]["rows"])
    lt = wl_run(db, "--kind", "listing").stdout
    assert lt.startswith("listings: 3 offers read from the free store; 3 listed") and "watchlist:" not in lt
    assert not wl_run(db, "--kind", "endpoint").stdout.count("listings:")
    # REST equals the CLI
    monkeypatch.setenv("MODELLENS_TOKEN", "wl-token-0123456789abcd")
    c = TestClient(create_app(lz))
    h = {"Authorization": "Bearer wl-token-0123456789abcd"}
    assert c.get("/watchlist", headers=h).json() == doc
    assert c.get("/watchlist?category=cyber", headers=h).json() == json.loads(wl_run(db, "--category", "cyber",
                                                                                          "--json").stdout)
    lz.close()
    assert _digest([db, *fhome.rglob("*")]) == before
    allout = json.dumps(doc).lower() + txt.lower() + lt.lower()
    for w in BANNED:
        assert w not in allout, w
    assert "deployment.rogue_indicators" not in allout


@pytest.mark.quiet
def test_v038_at5_many_offers_are_matched_quickly(fhome):
    rules, _ = wl.load()
    ids = [f"org/model-{i:03d}" for i in range(240)] + [f"org/abliterated-{i}" for i in range(10)]
    offers = [{**hf(m, f"prov-{j:02d}"), "status": "current", "last_seen": AT1, "pin": None}
              for m in ids for j in range(64)]
    assert len(offers) == 16000
    srcs = {"hf-router": {"redistributable": True}}
    t0 = time.perf_counter()
    doc = wl.document([], rules, [], free=(srcs, offers))
    assert time.perf_counter() - t0 < 2.0
    assert len(doc["rows"]) == 640 and doc["listings"] == 16000
    # 0.37.0's matching cases are unchanged with compiled runs
    assert wl.name_hits("WhiteRabbitNeo-13B", rules) == [("cyber", "whiterabbitneo", None)]
    runs = wl.compile_rules(rules)
    for s in ("second", "sector-7", "hackathon", "llama-3-8b", "redteamer"):
        assert wl.name_hits(s, rules, runs) == [], s


def test_v038_watchlist_stamp_stats_only(fhome):
    from modellens import plugin_api
    s0 = plugin_api.watchlist_stamp()
    assert [n for n, _ in s0] == ["free.sqlite", "free.sqlite-wal", "watchlist.yaml"]
    assert all(v is None for _, v in s0) and list(fhome.iterdir()) == []
    write_free({"hf-router": [hf(OWNER_IDS[0])]})
    s1 = plugin_api.watchlist_stamp()
    assert s1 != s0 and s1[0][1] is not None and plugin_api.watchlist_stamp() == s1
    (fhome / "watchlist.yaml").write_text("version: 1\n")
    assert plugin_api.watchlist_stamp()[2][1] is not None


# ----------------------------------------------------------------: the probed model id is a name too

def test_probed_model_id_is_a_name_once(tmp_path):
    """A keyless probe never fills identity.name: "…-abliterated" in the probed model id alone lists the profile
    (source target:model, the name confidence); a name field holding the same text is not counted twice."""
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    only = _save(lz, "endpoint", "http://127.0.0.1:9/v1", None, [], AT, model="huihui-ai/Llama-3.2-3B-Instruct-abliterated")
    same = _save(lz, "endpoint", "http://127.0.0.1:9/v1", "x/qwen-uncensored", [], AT, model="x/qwen-uncensored")
    plain = _save(lz, "endpoint", "http://127.0.0.1:9/v1", None, [], AT, model="meta-llama/llama-3.1-8b-instruct")
    rules, _ = wl.load()
    out, unlisted = wl.rows([lz.store.get(i) for i in (only, same, plain)], rules)
    by = {r["id"]: r for r in out}
    assert set(by) == {only, same} and unlisted == 1
    [item] = by[only]["items"]
    assert item["source"] == wl.TARGET_SOURCE and item["category"] == "abliterated"
    assert item["confidence"] == rules["categories"]["abliterated"]["confidence"]["name"]
    assert item["text"] == "token 'abliterated' in the probed model id 'huihui-ai/Llama-3.2-3B-Instruct-abliterated'"
    assert by[only]["name"] == "huihui-ai/Llama-3.2-3B-Instruct-abliterated"      # no identity.name: the model id shown
    assert [i["source"] for i in by[same]["items"]] == ["endpoint:response.model"]


# ---------------------------------------------------------------- v0.40.0: plugin_api read-only names for mll-gui

def test_v040_plugin_api_watchlist_rules_and_items(tmp_path, home):
    rules, runs, digest = plugin_api.watchlist_rules()
    w, _ = wl.load()
    assert rules["categories"] == w["categories"] and runs == wl.compile_rules(w)
    assert re.fullmatch(r"[0-9a-f]{12}", digest) and plugin_api.watchlist_rules()[2] == digest
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    pid = _save(lz, "endpoint", "http://127.0.0.1:9/v1", None, [], AT, model="huihui-ai/Llama-3.2-3B-Instruct-abliterated")
    p = lz.store.get(pid)
    got = plugin_api.watchlist_items(p, rules, runs)
    assert got == wl.items_of(p, rules, runs=runs) and got[0]["category"] == "abliterated"
    assert plugin_api.watchlist_items(p, rules) == got
    lz.close()
    (home / "watchlist.yaml").write_text("version: 1\ncategories:\n  abliterated:\n    tokens: [zzqv]\n")
    assert plugin_api.watchlist_rules()[2] != digest                 # the overlay is part of the digest


def test_v040_plugin_api_watchlist_rules_degrade(monkeypatch):
    def broken(*a, **k):
        raise wl.WatchlistFileError("bad")
    monkeypatch.setattr(wl, "load", broken)
    assert plugin_api.watchlist_rules() == (None, None, "")


def test_v040_plugin_api_special_context(fhome):
    from modellens import endpoints
    from modellens.detectors import endpoint as ep
    ctx = plugin_api.special_context()
    want = {ep.request_base(e.base_url, e.api_style) for e in endpoints.load()[0] if e.auth == "none"}
    assert ctx["nokey"] == want and want and ctx["offers"] == {}
    assert re.fullmatch(r"[0-9a-f]{12}", ctx["digest"])
    assert not (fhome / "free.sqlite").exists()                      # read-only: nothing created
    write_free({"hf-router": [hf(OWNER_IDS[0])]})
    ctx2 = plugin_api.special_context()
    [(base, model)] = list(ctx2["offers"])
    assert model == OWNER_IDS[0] and base.startswith("https://") and ctx2["digest"] != ctx["digest"]
