# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.68.0: only findings that say something against a measurement (or the listing against itself)
are filed as `listing_contradiction`; what the reader skipped is not. The texts come from the core's own functions."""
from __future__ import annotations

import json
import sqlite3
from datetime import date

import pytest

from modellens import listings, routing, triage
from modellens.refine import INDICATORS, INDICATORS_SOURCE, build_profile
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

E = Evidence
LF = "deployment.listing_findings"


def real_contradictions() -> list[str]:
    ev = [E(field="training.knowledge_cutoff", value="2024-01", confidence=0.5, source="listing:openrouter"),
          E(field="training.knowledge_cutoff", value="June 2023", confidence=0.4, source="probe:cutoff"),
          E(field="deployment.alias_target", value="acme/new", confidence=0.6, source="listing:openrouter"),
          E(field="identity.name", value="acme/old", confidence=0.9, source="endpoint:response.model"),
          E(field="deployment.expiration_date", value="2025-01-01", confidence=0.6, source="listing:openrouter")]
    out = listings.contradictions(ev, date(2026, 1, 1))
    assert len(out) == 3
    _, dup = listings.find_entry([{"id": "m", "a": 1}, {"id": "m", "a": 2}], "m", None)
    copy = next(e for e in listings.evidence({"data": [{"id": "m"}]}, "m", None, None, copy_differs=True) if e.field == LF)
    return [*out, dup, *copy.value]


def reader_notes() -> list[str]:
    notes: list[str] = []
    for f, raw in (("deployment.context_length", "x"), ("training.knowledge_cutoff", "x"), ("identity.hf_repo", "x"),
                   ("deployment.listed_tokenizer", 5), ("deployment.listed_tokenizer", "z" * 999),
                   ("deployment.expiration_date", "x"), ("deployment.listed_price", ("-1", "-1"))):
        listings._checked("openrouter", f, "pricing", raw, "m", None, notes)
    listings._providers([{"provider": f"p{i}"} for i in range(500)], None, notes)
    for raw in (5, "z" * 5000, "a\x00b", "  "):
        routing.clean_name(raw, None, "provider_name", notes)
    for raw in (5, "a\x00b"):
        routing.clean_short(raw, None, "headquarters", notes)
    rows = [{"model_id": "m", "provider_name": f"p{i}", "safety_retention": "?"} for i in range(200)]
    for e in listings.data_policy({"zdr_list": (200, {"data": rows})}, "m", None):
        if e.field == LF:
            notes += e.value
    notes.append("listing matches two shapes (openrouter, nvidia); read as unknown")
    return notes


def profile(findings):
    return build_profile(Target(kind="endpoint", location="https://x.example.com/v1", model_hint="m", api_style="openai"),
                         [E(field="identity.name", value="m", confidence=0.9, source="endpoint:response.model"),
                          E(field=LF, value=findings, confidence=0.9, source=listings.FINDINGS_SOURCE)])


def test_at6_every_text_is_classed():
    good, notes = real_contradictions(), reader_notes()
    assert len(good) == 5 and len(notes) >= 15
    assert [x for x in good if not listings.is_contradiction(x)] == []
    assert [x for x in notes if listings.is_contradiction(x)] == []
    assert not listings.is_contradiction(routing.FINDING + "pinned A but served by B")
    assert not listings.is_contradiction(None) and not listings.is_contradiction(5)


def test_at6_indicators_and_triage():
    assert profile(reader_notes()).get(INDICATORS) is None
    assert profile(reader_notes()).get(LF)                                  # the notes stay as evidence
    assert triage.rank([profile(reader_notes())]) == ([], 1)
    p = profile(reader_notes() + real_contradictions() + [routing.FINDING + "pinned A but served by B"])
    kinds = [x["kind"] for x in p.get(INDICATORS)]
    assert kinds == ["listing_contradiction"] * 5 + ["routing"]


# ---------------------------------------------------------------- AT7: profiles stored before 0.68.0
def old_store(tmp_path, items):
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = lens.store.save(profile([x["text"] for x in items]))
    lens.close()
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    d = json.loads(conn.execute("SELECT data FROM profiles").fetchone()[0])
    d["evidence"] = [e for e in d["evidence"] if e["source"] != INDICATORS_SOURCE] + [
        {"field": INDICATORS, "value": items, "confidence": 0.9, "source": INDICATORS_SOURCE}]
    d["fields"][INDICATORS] = {"value": items, "confidence": 0.9, "sources": [INDICATORS_SOURCE]}
    text = json.dumps(d)
    conn.execute("UPDATE profiles SET data=?", (text,))
    conn.execute("UPDATE history SET data=?", (text,))
    conn.commit()
    conn.close()
    return p.id, text


def item(text, kind="listing_contradiction", conf=0.9):
    return {"kind": kind, "confidence": conf, "source": "listing:findings", "date": "2026-01-02T00:00:00Z", "text": text}


@pytest.mark.parametrize("keep", [False, True])
def test_at7_old_false_items_are_dropped_on_read_only(tmp_path, monkeypatch, keep):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    true = [item(real_contradictions()[0], conf=0.5), item(routing.FINDING + "x", kind="routing", conf=0.4)] if keep else []
    pid, text = old_store(tmp_path, [item("dropped pricing: not a price"), *true])
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    p = lens.get(pid)
    assert (p.get(INDICATORS) or []) == true                                # kinds, dates and texts unchanged
    ev = [e for e in p.evidence if e.source == INDICATORS_SOURCE]
    assert [e.value for e in ev] == ([true] if keep else [])
    if keep:
        assert p.fields[INDICATORS].confidence == ev[0].confidence == 0.5
    assert bool(triage.rank([p])[0]) is keep
    lens.close()
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    assert conn.execute("SELECT data FROM profiles").fetchone()[0] == text  # nothing written
    conn.close()


def test_at7_odd_stored_values_never_raise(tmp_path, monkeypatch):
    from modellens import secrets
    from modellens.refine import settle_indicators
    from modellens.schemas import FieldResult
    for value in ("text", None, 5, {"a": 1}, [1, None, "x", {"kind": "listing_contradiction"}, {"kind": 5}]):
        p = profile(["dropped pricing: x"])
        p.evidence.append(E(field=INDICATORS, value=value, confidence=0.9, source=INDICATORS_SOURCE))
        p.fields[INDICATORS] = FieldResult(value=value, confidence=0.9, sources=[INDICATORS_SOURCE])
        settle_indicators(p)
        assert p.get(INDICATORS) == ([1, None, "x", {"kind": 5}] if isinstance(value, list) else value)
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")               # the other return path: registered secrets
    pid, _ = old_store(tmp_path, [item("dropped pricing: x")])
    monkeypatch.setattr(secrets, "registered", lambda: [("zzz-never-there",)])
    monkeypatch.setattr(secrets, "scrub_tree", lambda d, extras: d)
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    assert lens.get(pid).get(INDICATORS) is None
    lens.close()


def test_at7_history_and_no_op_refine(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    pid, text = old_store(tmp_path, [item("dropped pricing: x")])
    lens = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    n = len(lens.store.history_profiles(pid))
    assert all(p.get(INDICATORS) is None for _, p in lens.store.history_profiles(pid))
    lens.correct(pid, corrections={}, unset=[])
    assert len(lens.store.history_profiles(pid)) == n
    lens.close()
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    assert conn.execute("SELECT data FROM profiles").fetchone()[0] == text
    conn.close()
