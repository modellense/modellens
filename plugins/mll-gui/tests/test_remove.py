# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""§4.7 + revision n4: removal through dry run → confirm. The confirm runs the full IDs the dry run resolved (never
IDs from the client), `--force` only from the tick stored at dry run, and the typed-count guard whenever the resolved
set equals the whole catalogue."""
import json

import pytest

import gfix


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client, lens
    gfix.stop(srv)


def seed(lens, pid, family="llama", location=None):
    from modellens.plugin_api import Evidence, Target
    from modellens.refine import build_profile
    p = build_profile(Target(kind="file", location=location or f"/models/{pid}"),
                      [Evidence(field="identity.family", value=family, confidence=0.9, source="user")])
    p.id = pid
    return lens.store.save(p)


def dry_doc(ids, *, refused=(), errors=(), stopped=None):
    return {"dry_run": True, "removed": [{"profile": {"id": i}, "history": [{"ts": "t"}], "evals": [], "jobs": []}
                                         for i in ids],
            "already_gone": [], "refused": list(refused), "errors": list(errors), "stopped": stopped}


def answer(rec, doc, code=0, err=""):
    rec.on(lambda a: a[:1] == ["remove"] and "--dry-run" in a, code, json.dumps(doc), err)


A, B, C = "aaaa11112222", "bbbb11112222", "cccc11112222"


def test_dry_run_then_confirm_runs_the_resolved_ids(served):
    app, rec, c, lens = served
    for p in (A, B, C):
        seed(lens, p)
    answer(rec, dry_doc([A]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": ["aaaa"]}})
    assert st == 200
    assert rec.captures[-1] == ["remove", "--dry-run", "--json", "--", A]     # prefix resolved (M4)
    assert [i["id"] for i in d["items"]] == [A] and d["items"][0]["family"] == "llama"
    assert d["whole_catalogue"] is False and d["token"]
    st, r = c.jpost("/api/remove/confirm", {"token": d["token"]})
    assert st == 200
    assert rec.started == [["remove", "--yes", "--json", "--", A]]


def test_filter_dry_run(served):
    app, rec, c, lens = served
    for p in (A, B, C):
        seed(lens, p, family="qwen" if p == C else "llama")
    answer(rec, dry_doc([A, B]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"family": "llama", "kind": "file"}})
    assert rec.captures[-1] == ["remove", "--family=llama", "--kind=file", "--dry-run", "--json"]
    c.jpost("/api/remove/confirm", {"token": d["token"]})
    assert rec.started == [["remove", "--yes", "--json", "--", A, B]]


def test_ids_and_filter_together_refused(served):
    app, rec, c, lens = served
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A], "family": "llama"}})
    assert st == 400 and rec.captures == []
    st, d = c.jpost("/api/remove/dry-run", {"values": {}})
    assert st == 400 and rec.captures == []


def test_confirm_never_takes_ids(served):
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    for extra in ({"model_ids": [B]}, {"ids": [A, B]}, {"force": True}, {"values": {}}):
        st, r = c.jpost("/api/remove/confirm", {"token": d["token"], **extra})
        assert st == 400
    assert rec.started == []


def test_force_only_from_the_dry_run_tick(served):
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A], "force": True}})
    assert rec.captures[-1] == ["remove", "--dry-run", "--force", "--json", "--", A]
    c.jpost("/api/remove/confirm", {"token": d["token"]})
    assert rec.started[-1] == ["remove", "--yes", "--force", "--json", "--", A]
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    c.jpost("/api/remove/confirm", {"token": d["token"]})
    assert rec.started[-1] == ["remove", "--yes", "--json", "--", A]


def test_force_tick_must_be_boolean(served):
    app, rec, c, lens = served
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A], "force": "yes"}})
    assert st == 400


def test_refused_dry_run_gives_no_token(served):
    app, rec, c, lens = served
    seed(lens, A)
    answer(rec, dry_doc([], refused=[{"id": A, "reason": "has children"}], stopped="refused"), code=1,
           err="refused: has children")
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    assert st == 409 and "token" not in d and d["refused"] == [{"id": A, "reason": "has children"}]


def test_dry_run_without_document(served):
    app, rec, c, lens = served
    answer(rec, "oops", code=2)
    rec.rules[0] = (rec.rules[0][0], 2, "", "Usage: ...")
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    assert st == 422 and d["stderr"] == "Usage: ..."


def test_whole_catalogue_by_filter_needs_typed_count(served):
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A, B]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"kind": "file"}})
    assert d["whole_catalogue"] is True and d["count"] == 2
    for typed in (None, "", "1", "3", "two", 2.5):
        body = {"token": d["token"]} if typed is None else {"token": d["token"], "typed_count": typed}
        st, r = c.jpost("/api/remove/confirm", body)
        assert st == 400 and "2" in r["error"]
    assert rec.started == []
    st, r = c.jpost("/api/remove/confirm", {"token": d["token"], "typed_count": "2"})
    assert st == 200 and rec.started == [["remove", "--yes", "--json", "--", A, B]]


def test_whole_catalogue_by_id_list_needs_typed_count(served):
    """n4: an ID list that names every profile is guarded too."""
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A, B]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A, B]}})
    assert d["whole_catalogue"] is True
    assert c.jpost("/api/remove/confirm", {"token": d["token"]})[0] == 400
    assert c.jpost("/api/remove/confirm", {"token": d["token"], "typed_count": 2})[0] == 200


def test_guard_rechecked_at_confirm(served):
    """A profile removed elsewhere between dry run and confirm makes the stored set the whole catalogue."""
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    assert d["whole_catalogue"] is False
    lens.store.remove_profile(B)
    assert c.jpost("/api/remove/confirm", {"token": d["token"]})[0] == 400
    assert c.jpost("/api/remove/confirm", {"token": d["token"], "typed_count": "1"})[0] == 200


def test_remove_token_one_time_and_not_a_plan_token(served):
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    assert c.jpost("/api/confirm", {"token": d["token"]})[0] == 409            # remove tokens only at remove/confirm
    assert c.jpost("/api/remove/confirm", {"token": d["token"]})[0] == 200
    assert c.jpost("/api/remove/confirm", {"token": d["token"]})[0] == 409
    assert len(rec.started) == 1


def test_remove_confirm_takes_the_slot(served):
    app, rec, c, lens = served
    seed(lens, A)
    seed(lens, B)
    answer(rec, dry_doc([A]))
    st, d = c.jpost("/api/remove/dry-run", {"values": {"model_ids": [A]}})
    rec.hold = True
    c.jpost("/api/run", {"path": ["list"], "values": {}})
    st, r = c.jpost("/api/remove/confirm", {"token": d["token"]})
    assert st == 409 and "a job is running" in r["error"]
