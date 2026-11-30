# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.43.7 (plan, row F): F1 a reply that drops most stored rows is skipped; F2 a moving
`as_of` alone re-saves a profile only after REFRESH_DAYS; F3 an unreadable store keeps the evidence it would replace;
F4 test override URLs refuse whitespace and control characters. Offline."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from modellens.free import link
from modellens.free import sources as fsrc
from modellens.free import store as fst
from modellens.refdata import REFRESH_DAYS, STALE_DAYS
from modellens.refdata import match as rm
from modellens.refdata import store as rs
from modellens.refdata.validate import RefRows, SourceSkipped
from modellens.schemas import Evidence, Target
from modellens.service import ModelLens

SRC = SimpleNamespace(name="models.dev", licence="MIT", attribution="x", redistributable=True)
FREE = SimpleNamespace(name="openrouter", licence="x", attribution="x", redistributable=True)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_REFDATA_SNAPSHOT", "")
    return h


def _models(n, start=0):
    return [{"ref_id": f"v/m{i}", "creator": "v", "name": f"m{i}"} for i in range(start, start + n)]


def _refdata(con, n, start=0, at="2026-11-01T00:00:00+00:00"):
    return rs.update_source(con, SRC, RefRows(models=_models(n, start)), at)


def _stored(con):
    return {r["ref_id"] for r in con.execute("SELECT ref_id FROM model WHERE source = ?", (SRC.name,))}


# ---------------------------------------------------------------- F1
def test_f1_refdata_reply_dropping_most_models_is_skipped(home):
    con = rs.connect_rw()
    try:
        _refdata(con, 20)
        with pytest.raises(SourceSkipped, match="15 of 20 stored models would go"):
            _refdata(con, 5)
        assert len(_stored(con)) == 20                       # the last good rows kept
        _refdata(con, 10)                                     # half kept: accepted
        assert len(_stored(con)) == 10
    finally:
        con.close()


def test_f1_refdata_small_sources_shrink_freely(home):
    con = rs.connect_rw()
    try:
        _refdata(con, 9)
        _refdata(con, 1, start=100)
        assert _stored(con) == {"v/m100"}
    finally:
        con.close()


def _offers(n, start=0):
    return [{"source": FREE.name, "model": f"v/m{i}:free", "provider": "p", "endpoint": "openrouter", "basis": "listing"}
            for i in range(start, start + n)]


def _current(con):
    return {r["model"] for r in con.execute("SELECT model FROM free_offer WHERE source = ? AND status = 'current'",
                                            (FREE.name,))}


def test_f1_free_reply_dropping_most_offers_is_skipped_carried_count_as_kept(home):
    con = fst.connect_rw()
    try:
        fst.update_source(con, FREE, fsrc.Read(offers=_offers(12)), "2026-11-01T00:00:00+00:00", 1)
        with pytest.raises(SourceSkipped, match="9 of 12 stored offers would go"):
            fst.update_source(con, FREE, fsrc.Read(offers=_offers(3)), "2026-11-02T00:00:00+00:00", 1)
        assert len(_current(con)) == 12
        carried = {f"v/m{i}:free" for i in range(3, 12)}       # a stopped read: the rest not reached
        fst.update_source(con, FREE, fsrc.Read(offers=_offers(3), carried=carried, stopped="HTTP 429"),
                          "2026-11-03T00:00:00+00:00", 1)
        assert len(_current(con)) == 12
        renamed = [dict(o, provider="q") for o in _offers(12)]   # a renamed provider is not vanished
        fst.update_source(con, FREE, fsrc.Read(offers=renamed), "2026-11-04T00:00:00+00:00", 1)
        assert len(_current(con)) == 12
    finally:
        con.close()


# ---------------------------------------------------------------- F2
def _price(as_of, inp=1.0):
    return [Evidence(field=rm.REF_PRICE, value={"input": inp, "output": 2.0, "unit": "USD/1M", "source": "models.dev",
                                                "as_of": as_of}, confidence=0.5, source=rm.SOURCE_PREFIX + "name-match")]


def test_f2_same_but_dates():
    old = _price("2026-11-01")
    assert rm.same_but_dates(old, _price("2026-11-01"))
    assert rm.same_but_dates(old, _price("2026-11-02"))
    assert rm.same_but_dates(old, _price("2026-11-30"))                         # 29 days
    assert not rm.same_but_dates(old, _price("2026-12-01"))                     # REFRESH_DAYS (30): re-saved
    assert not rm.same_but_dates(old, _price("2026-11-02", inp=1.5))            # a changed price
    assert not rm.same_but_dates(old, [])
    assert REFRESH_DAYS * 2 == STALE_DAYS


def test_f2_replace_keeps_the_stored_items_when_only_a_recent_date_moved():
    other = Evidence(field="identity.name", value="x", confidence=0.5, source="endpoint:x")
    ev = [other, *_price("2026-11-01")]
    out, changed = rm.replace(ev, _price("2026-11-10"))
    assert not changed and out == ev and out[1].value["as_of"] == "2026-11-01"
    out, changed = rm.replace(ev, _price("2026-12-05"))
    assert changed and out[-1].value["as_of"] == "2026-12-05"


def test_f2_free_link_uses_the_same_rule():
    v = {"source": "openrouter", "providers": ["p"], "basis": "listing", "status": "current"}
    old = [Evidence(field=link.FIELD, value={**v, "as_of": "2026-11-01"}, confidence=0.5, source=link.SOURCE_PREFIX + "openrouter")]
    new = [Evidence(field=link.FIELD, value={**v, "as_of": "2026-11-02"}, confidence=0.5, source=link.SOURCE_PREFIX + "openrouter")]
    assert link.replace(old, new) == (old, False)


def test_f2_apply_all_saves_nothing_when_only_the_date_moved(home, tmp_path, monkeypatch):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        p = lz.upsert(Target(kind="endpoint", location="https://h.example/v1", model_hint="m"), [])
        day = {"as_of": "2026-11-01"}
        monkeypatch.setattr(rm, "reference_evidence", lambda *a, **k: _price(day["as_of"]))
        assert lz.refdata_apply_all() == [p.id]
        n = len(lz.store.history(p.id))
        day["as_of"] = "2026-11-02"
        assert lz.refdata_apply_all() == []
        assert len(lz.store.history(p.id)) == n
        assert lz.get(p.id).get("deployment.reference_price")["as_of"] == "2026-11-01"
        day["as_of"] = "2026-12-01"
        assert lz.refdata_apply_all() == [p.id]
    finally:
        lz.close()


# ---------------------------------------------------------------- F3
def test_f3_unreadable_stores_keep_the_evidence(home, tmp_path, monkeypatch):
    lz = ModelLens(tmp_path / "db.sqlite", tmp_path / "out")
    try:
        monkeypatch.setattr(rm, "reference_evidence", lambda *a, **k: _price("2026-11-01"))
        t = Target(kind="endpoint", location="https://h.example/v1", model_hint="m")
        p = lz.upsert(t, [])
        assert p.get("deployment.reference_price") is not None
        (home / "refdata.sqlite").write_bytes(b"not a database" * 100)
        (home / "free.sqlite").write_bytes(b"not a database" * 100)
        monkeypatch.setattr(rm, "reference_evidence", lambda *a, **k: [])        # would drop it if it were read
        assert lz._readable_view() is None and lz._readable_free() is None
        assert lz.refdata_apply_all() == []
        p2 = lz.upsert(t, [Evidence(field="identity.name", value="x", confidence=0.5, source="endpoint:x")])
        assert p2.id == p.id and p2.get("deployment.reference_price") is not None
    finally:
        lz.close()


def test_f3_absent_store_is_not_damaged(home):
    assert ModelLens._readable_view() is not None
    assert ModelLens._readable_free() == ({}, [])


# ---------------------------------------------------------------- F4
BAD = ["http://127.0.0.1\t.evil.example:9/v1", "http://127.0.0.1:9/v1\n", "http://127.0.0.1:9/ v1", "\rhttp://127.0.0.1:9",
       "http://127.0.0.1:9/v1\x7f"]


@pytest.mark.parametrize("url", BAD)
def test_f4_free_override(url):
    with pytest.raises(ValueError):
        fsrc.check_override("MODELLENS_FREE_OPENROUTER_URL", url)


@pytest.mark.parametrize("url", BAD)
def test_f4_modelsdev_override(url, monkeypatch):
    from modellens.refdata import sources as rsrc
    monkeypatch.setenv("MODELLENS_REFDATA_MODELSDEV_URL", url)
    with pytest.raises(ValueError):
        rsrc.modelsdev_url()


def test_f4_modelsdev_override_loopback_only(monkeypatch):
    from modellens.refdata import sources as rsrc
    monkeypatch.setenv("MODELLENS_REFDATA_MODELSDEV_URL", "https://example.com/api.json")
    with pytest.raises(ValueError):
        rsrc.modelsdev_url()
    monkeypatch.setenv("MODELLENS_REFDATA_MODELSDEV_URL", "http://127.0.0.1:9/api.json")
    assert rsrc.modelsdev_url() == "http://127.0.0.1:9/api.json"


@pytest.mark.parametrize("url", BAD)
def test_f4_rdap_bootstrap_override(url, monkeypatch):
    from modellens import hostinfo
    monkeypatch.setenv(hostinfo.BOOTSTRAP_ENV, url)
    with pytest.raises(hostinfo.HostinfoUsage):
        hostinfo.bootstrap_base()
