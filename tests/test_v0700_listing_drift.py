# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.70.0: the listing's fields as drift signals, the refreshed
listing entry, and ids an endpoint stopped listing leaving its watchlist row. Fake transports only."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

import pytest

from modellens import drift, listings, refine, triage
from modellens import watchlist as wl
from modellens.schemas import Evidence, Target
from modellens.testing import FakeAPI

from v0530_helpers import URL, lens, run

M = "gpt-4o-2024-08-06"
KEY = "sk-v0700-listing-0123456789abcdef"
NOKEY = "listed (no key)"


def entry(mid=M, **kw):
    e = {"id": mid, "canonical_slug": mid, "hugging_face_id": "", "context_length": 128000,
         "architecture": {"input_modalities": ["text"], "output_modalities": ["text"], "tokenizer": "GPT"},
         "pricing": {"prompt": "0.000001", "completion": "0.000002"},
         "top_provider": {"max_completion_tokens": 4096}, "supported_parameters": ["tools"],
         "expiration_date": None, "alias_target": None}
    e.update(kw)
    return e


class Router(FakeAPI):
    """An OpenRouter-shaped listing the test edits between runs; `status` answers the listing with an error, `chat401`
    every chat, `top` adds keys to the listing's body."""

    def __init__(self, *entries):
        super().__init__(served=M)
        self.entries, self.status, self.chat401, self.top, self.script = list(entries) or [entry()], 200, False, {}, []

    def __call__(self, method, url, headers, body, **kw):
        path = urlsplit(url).path
        if path.endswith("/models"):
            self.log.append((method, url, body))
            if self.status != 200:
                return self.status, {}, {"error": {"message": "down"}}
            es = self.script.pop(0) if self.script else self.entries
            data = [*es, entry("other/a"), entry("other/b")]
            return 200, {}, {"data": data, "total_count": len(data), **self.top}
        if self.chat401 and body:
            self.log.append((method, url, body))
            return 401, {}, {"error": {"message": "bad key"}}
        return super().__call__(method, url, headers, body)


@pytest.fixture
def lz(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    monkeypatch.setenv("MODELLENS_API_KEY", KEY)
    return lens(tmp_path)


def probe(lz, api, **kw):
    if not kw.get("no_key"):
        kw.update(guardrails=False)
    return lz.probe(URL, M, transport=api, **kw)


def dr(lz, p, api, **kw):
    return lz.drift(p.id, transport=api, **kw)


def one(changes, sig):
    (c,) = [c for c in changes if c["signal"] == sig]
    return c


# ---------------------------------------------------------------- 1: the four signals

@pytest.mark.parametrize("field,value,sig,frm,to,sev", [
    ("context_length", 64000, "listed context", "128000", "64000", "minor"),
    ("expiration_date", "2099-01-08", "listed expiry", "(none)", "2099-01-08", "minor"),
    ("alias_target", "openai/gpt-next", "alias target", "(none)", "openai/gpt-next", "major"),
    ("architecture", {"tokenizer": "Llama3"}, "listed tokenizer", "GPT", "Llama3", "major")])
def test_1_each_signal(lz, field, value, sig, frm, to, sev):
    api = Router()
    p, _ = probe(lz, api)
    api.entries = [entry(**{field: value})]
    r = dr(lz, p, api)
    (c,) = r.changes
    assert (c["signal"], c["from"], c["to"], c["severity"], c["stage"]) == (sig, frm, to, sev, "listing")
    assert c["previous_since"] != "unknown date" and r.code == 3
    r.fail_on = "major"
    assert r.exit == (0 if sev == "minor" else 3)
    assert sig in drift.format_report(r)
    kinds = [x["kind"] for x in triage.items_of(lz.get(p.id))]
    assert ("drift (minor)" if sev == "minor" else "drift") in kinds


def test_1_expiry_comes_and_goes_and_nothing_changed_is_quiet(lz):
    api = Router()
    p, _ = probe(lz, api)
    r = dr(lz, p, api)
    assert r.code == 0 and set(drift.LISTING_SIGNALS) <= set(r.unchanged)
    assert not set(drift.LISTING_SIGNALS) & set(r.not_compared)
    api.entries = [entry(expiration_date="2099-01-08")]
    assert one(dr(lz, p, api).changes, "listed expiry")["to"] == "2099-01-08"
    api.entries = [entry()]
    c = one(dr(lz, p, api).changes, "listed expiry")
    assert (c["from"], c["to"]) == ("2099-01-08", "(none)")


# ---------------------------------------------------------------- 2: drift refreshes the entry

def test_2_the_entry_is_stored_and_the_rest_stays(lz):
    api = Router()
    p, _ = probe(lz, api)
    q = lz.get(p.id)
    q.evidence += [Evidence(field="deployment.data_policy", value={"zdr_endpoints": []}, confidence=0.6,
                            source="listing:openrouter"),
                   listings.findings_evidence(["dropped zdr safety_retention: not true or false", "routing: x",
                                               "dropped expiration_date: not a date"])]
    lz.store.save(refine.rebuild(q))
    lz.correct(p.id, corrections={"deployment.context_length": 5})
    api.entries = [entry(context_length=64000, architecture={"tokenizer": "Llama3"})]
    api.log.clear()
    assert dr(lz, p, api).code == 3
    assert sum(u.endswith("/models") for _, u, _ in api.log) == 1            # no further request
    assert dr(lz, p, api).code == 0                                            # stored: reported once
    q = lz.get(p.id)
    assert q.get("deployment.context_length") == 5                             # the user's correction
    assert [e.value for e in q.evidence if e.field == "deployment.context_length" and e.source != "user"] == [64000]
    assert q.get("deployment.data_policy") == {"zdr_endpoints": []}
    f = q.get("deployment.listing_findings")
    assert "dropped zdr safety_retention: not true or false" in f and "dropped expiration_date: not a date" not in f


# ---------------------------------------------------------------- 3: no entry, no claim

@pytest.mark.parametrize("how", ["gone", "failed", "twice", "bad date"])
def test_3_without_a_readable_value_nothing_is_claimed(lz, how):
    api = Router(entry(expiration_date="2099-01-08", alias_target="openai/a"))
    p, _ = probe(lz, api)
    before = lz.get(p.id).get("deployment.context_length")
    if how == "gone":
        api.entries = [entry("other/c")]
    elif how == "failed":
        api.status = 500
    elif how == "twice":
        api.entries = [entry(), entry(context_length=1)]
    else:
        api.entries = [entry(expiration_date="soon", alias_target="openai/a")]
    r = dr(lz, p, api)
    assert not [c for c in r.changes if c["signal"] in drift.LISTING_SIGNALS]
    assert lz.get(p.id).get("deployment.context_length") == before
    api.status, api.entries = 200, [entry(expiration_date="2099-01-08", alias_target="openai/b")]
    r = dr(lz, p, api)
    assert [c["signal"] for c in r.changes if c["signal"] in drift.LISTING_SIGNALS] == ["alias target"]


def test_3_the_baseline_comes_from_history_after_a_probe_without_an_entry(lz):
    api = Router(entry(alias_target="openai/a"))
    p, _ = probe(lz, api)
    api.entries = [entry("other/c")]
    _, d = probe(lz, api)
    assert [c["signal"] for c in d["drift"]] == ["listed"]
    assert not listings.entry_items(lz.get(p.id).evidence)
    api.entries = [entry(alias_target="openai/b")]
    _, d = probe(lz, api)
    c = one(d["drift"], "alias target")
    assert (c["from"], c["to"]) == ("openai/a", "openai/b")


# ---------------------------------------------------------------- 4: the price is information

def test_4_a_price_change_alone_is_a_note(lz):
    api = Router()
    p, _ = probe(lz, api)
    api.entries = [entry(pricing={"prompt": "0.000003", "completion": "0.000002"})]
    r = dr(lz, p, api)
    assert r.code == 0 and r.changes == []
    assert [n for n in r.notes if n.startswith("listed price: 0.000001 in, 0.000002 out -> 0.000003 in")]
    assert lz.get(p.id).get("deployment.listed_price")["prompt"] == "0.000003"


# ---------------------------------------------------------------- 5: probes

def test_5_keyless_reprobe_reports_and_keeps_other_signals(lz, monkeypatch):
    api = Router()
    p, d = probe(lz, api, no_key=True)
    assert "drift" not in d and p.get("deployment.drift") is None
    _, d = probe(lz, api, no_key=True)
    assert "drift" not in d and lz.get(p.id).get("deployment.drift") is None
    q = lz.get(p.id)
    other = {"signal": "served id", "from": "a", "to": "b", "severity": "major", "measured_at": "2026-12-01"}
    q.evidence.append(Evidence(field="deployment.drift", value=[other], confidence=0.9, source="drift:check"))
    lz.store.save(refine.rebuild(q))
    api.entries = [entry(expiration_date="2099-01-08")]
    _, d = probe(lz, api, no_key=True)
    assert [c["signal"] for c in d["drift"]] == ["listed expiry"]
    assert [c["signal"] for c in lz.get(p.id).get("deployment.drift")] == ["served id", "listed expiry"]
    api.entries = [entry("other/c")]
    _, d = probe(lz, api, no_key=True)
    c = one(d["drift"], NOKEY)
    assert (c["from"], c["to"], c["severity"]) == ("True", "False", "major")
    assert not [c for c in d["drift"] if c["signal"] in drift.LISTING_SIGNALS]
    api.entries = [entry(expiration_date="2099-01-08")]
    _, d = probe(lz, api, no_key=True)
    assert [(c["signal"], c["to"]) for c in d["drift"]] == [(NOKEY, "True")]


def test_5_a_paged_list_never_says_not_listed(lz):
    api = Router()
    p, _ = probe(lz, api, no_key=True)
    api.entries, api.top = [entry("other/c")], {"has_more": True}
    q, d = probe(lz, api, no_key=True)
    assert "drift" not in d and q.get("deployment.available_models_capped")
    api.top = {}
    p, _ = probe(lz, Router())
    api.top = {"has_more": True}
    r = dr(lz, p, api)
    assert "listed" in r.not_compared


def test_5_the_no_key_probe_prints_the_change(lz, tmp_path, monkeypatch):
    from modellens.detectors import endpoint as ep
    api = Router()
    monkeypatch.setattr(ep, "requests_transport", api)
    args = ["probe", URL, "--model", M, "--no-key"]
    assert run(tmp_path / "db.sqlite", args).exit_code == 0
    api.entries = [entry(expiration_date="2099-01-08")]
    out = run(tmp_path / "db.sqlite", args)
    assert "listed expiry (none) -> 2099-01-08" in out.output


def test_5_a_rejected_keyed_run_compares_the_listing_only(lz):
    from modellens.detectors import endpoint as ep
    api = Router()
    p, _ = probe(lz, api)
    api.entries, api.chat401 = [entry(alias_target="openai/b")], True
    with pytest.raises(ep.AuthRejected) as e:
        probe(lz, api)
    assert [c["signal"] for c in e.value.details["drift"]] == ["alias target"]
    assert [c["signal"] for c in lz.get(p.id).get("deployment.drift")] == ["alias target"]


# ---------------------------------------------------------------- 6: history, prune, --repeat, no key

def test_6_history_and_prune_keep_the_change(lz):
    api = Router()
    p, _ = probe(lz, api)
    api.entries = [entry(alias_target="openai/b")]
    dr(lz, p, api)
    for _ in range(3):
        dr(lz, p, api)
    h = [x for x in drift.history(lz, p.id) if x["signal"] == "alias target"]
    assert [(x["from"], x["to"]) for x in h] == [("(none)", "openai/b")]
    rows = lz.store.history_rows(p.id)
    kept = drift.prune_selection(rows, 1, M)
    assert {rows[0][0], rows[1][0]} <= kept


def test_6_repeat_an_alias_seen_once_is_intermittent(lz):
    api = Router()
    p, _ = probe(lz, api)
    api.script = [[entry()], [entry(alias_target="openai/b")], [entry()]]
    (row,) = drift.run_many(lz, [p.id], transport=api, repeat=3, parallel=1, host_interval=0)
    assert row.code == 3 and row.result.repeat["signals"]["alias target"] == {"changed": 1, "compared": 3}
    q = lz.get(p.id)
    assert q.get("deployment.drift_intermittent") == {"alias target": "1/3"}
    assert q.get("deployment.alias_target") is None


# ---------------------------------------------------------------- 7: the watchlist

BAD = "x/foo-abliterated"
OLD, NEW, LATER = "2026-12-20T10:00:00+00:00", "2026-12-22T10:00:00+00:00", "2026-12-23T10:00:00+00:00"


def prof(model, *lists, at=OLD, url=URL):
    """lists: (ids, source, read time or None, capped)."""
    ev = []
    for ids, src, read, capped in lists:
        ev.append(Evidence(field="deployment.available_models", value=list(ids), confidence=0.9, source=src))
        if read:
            ev.append(Evidence(field="deployment.listing_read", value=read, confidence=0.9, source=src))
        if capped:
            ev.append(Evidence(field="deployment.available_models_capped", value="x", confidence=0.9, source=src))
    t = Target(kind="endpoint", location=url, model_hint=model, api_style="openai")
    return refine.rebuild_at(refine.build_profile(t, ev), at)


def shown(*ps):
    return any(BAD in i["text"] for r in wl.endpoint_rows(ps, wl.load(user=False)[0]) for i in r["items"])


KEYED, NOK = "endpoint:GET /models", "keyless:GET /models"
WITH, WITHOUT = [BAD, "a", "b", "c"], ["a", "b", "c"]


@pytest.mark.parametrize("old,new,still", [
    ((WITH, NOK, None, False), (WITHOUT, NOK, NEW, False), False),
    ((WITH, NOK, OLD, False), (WITHOUT, KEYED, NEW, False), False),
    ((WITH, NOK, None, False), (WITHOUT, NOK, None, False), True),                # never timed: 0.63.0's union
    ((WITH, NOK, OLD, False), (["a"], NOK, NEW, False), True),                    # a short list
    ((WITH, NOK, OLD, False), (WITHOUT, NOK, NEW, True), True),                   # a capped one
    ((WITH, NOK, OLD, False), (WITHOUT, "catalogue:/api/tags", None, False), True),
    ((WITH, "user", None, False), (WITHOUT, NOK, NEW, False), True)])
def test_7_who_supersedes_whom(lz, old, new, still):
    a = prof("m1", old, at=LATER)                             # touched later without a listing read
    assert shown(a, prof("m2", new, at=NEW)) is still
    assert shown(prof("m2", new, at=NEW), a) is still


def test_7_a_short_newest_list_does_not_bring_ids_back(lz):
    ps = [prof("m1", (WITH, NOK, OLD, False)), prof("m2", (WITHOUT, NOK, NEW, False)), prof("m3", (["a"], NOK, LATER, False))]
    assert not shown(*ps)


def test_7_two_lists_in_one_profile_in_both_orders(lz):
    k, n = (WITH, KEYED, OLD, False), (WITHOUT, NOK, NEW, False)
    assert not shown(prof("m", k, n)) and not shown(prof("m", n, k))
    assert shown(prof("m", (WITHOUT, KEYED, OLD, False), (WITH, NOK, NEW, False)))


def test_7_end_to_end_one_drift_clears_the_endpoint(lz):
    api = Router(entry(), entry(BAD))
    p, _ = probe(lz, api, no_key=True)
    q, _ = lz.probe(URL, "other/a", transport=api, guardrails=False)
    row = lambda: any(BAD in i["text"] for r in wl.endpoint_rows([lz.get(p.id), lz.get(q.id)], wl.load(user=False)[0])
                      for i in r["items"])                                    # noqa: E731
    assert row()
    api.entries = [entry()]
    dr(lz, q, api)
    assert row() is False
    with pytest.raises(Exception, match="listing_read"):
        lz.correct(q.id, corrections={"deployment.listing_read": "x"})


def test_7_a_keyed_drift_drops_the_keyless_list(lz):
    api = Router()
    p, _ = probe(lz, api)
    probe(lz, api, no_key=True)
    assert {e.source for e in lz.get(p.id).evidence if e.field == "deployment.available_models"} == {KEYED, NOK}
    dr(lz, p, api)
    left = [e.source for e in lz.get(p.id).evidence if e.field in ("deployment.available_models",
                                                                   "deployment.listing_read")]
    assert left == [KEYED, KEYED]


# ---------------------------------------------------------------- the tables

def test_every_dropped_note_of_the_reader_is_known():
    """ENTRY_FIELDS / ENTRY_KEYS name what `_read` can give, for every shape."""
    bad = {"id": M, "canonical_slug": M, "context_length": "x", "top_provider": {"max_completion_tokens": "x"},
           "architecture": {"tokenizer": 5, "input_modalities": ["text"]}, "knowledge_cutoff": "x", "hugging_face_id": "x",
           "alias_target": "y", "expiration_date": "x", "pricing": {"prompt": "x", "completion": "x"},
           "supported_parameters": ["tools"], "providers": [{"provider": "a", "status": "live"}],
           "metadata": {"context_length": "x", "max_tokens": "x", "pricing": {"prompt": "x", "completion": "x"}},
           "context_window": "x", "max_completion_tokens": "x", "max_input_tokens": "x", "max_tokens": "x"}
    for shape in listings.METADATA_SHAPES:
        notes = []
        for f, (lkey, raw) in listings._read(shape, bad).items():
            assert f in listings.ENTRY_FIELDS
            n = len(notes)
            listings._checked(shape, f, lkey, raw, M, None, notes)
            for t in notes[n:]:
                assert listings.is_entry_note(t), t
                assert f in listings.dropped_fields([listings.findings_evidence([t])])


def test_docs_of_the_signals():
    assert set(drift.LISTING_SIGNALS) <= set(drift.SEVERITY)
    assert "expiry" in json.dumps(triage.rules_doc())


# ---------------------------------------------------------------- cut lists and another model's entry

def test_m2_a_successors_entry_is_never_this_models(lz):
    api = Router(entry(expiration_date="2099-01-08"))
    p, _ = probe(lz, api)
    nxt = entry("vendor/next", context_length=9000, architecture={"tokenizer": "Llama3"})
    api.entries, api.served = [nxt], "vendor/next"
    for _ in range(3):                                            # the stored list no longer names it: history does
        r = dr(lz, p, api)
        assert not [c for c in r.changes if c["signal"] in drift.LISTING_SIGNALS]
        assert lz.get(p.id).get("deployment.context_length") == 128000
    _, d = probe(lz, api)
    assert not [c for c in d.get("drift") or [] if c["signal"] in drift.LISTING_SIGNALS]
    assert not listings.entry_items(lz.get(p.id).evidence)
    api.entries, api.served = [entry(expiration_date="2099-01-08")], M
    assert not [c for c in dr(lz, p, api).changes if c["signal"] in drift.LISTING_SIGNALS]


def test_m2_an_alias_the_list_never_named_still_uses_the_served_entry(lz):
    api = Router(entry("vendor/dated"))
    api.served = "vendor/dated"
    p, _ = lz.probe(URL, "vendor/latest", transport=api, guardrails=False)
    api.entries = [entry("vendor/dated", context_length=64000)]
    assert one(dr(lz, p, api).changes, "listed context")["to"] == "64000"


def _client(transport, style="anthropic"):
    from modellens.detectors import endpoint as ep
    return ep.ChatClient("https://api.example.com/v1", M, style, KEY, transport)


def test_m1_a_cut_anthropic_listing_is_capped(monkeypatch):
    from modellens.detectors import endpoint as ep
    page = {"data": [{"id": "a"}], "has_more": True, "last_id": "a"}
    c = _client(lambda *a, **k: (200, {}, page))                  # the same page again: nothing new, more listed
    assert c.list_models() == ["a"] and c.models_status == "capped"
    c = _client(None)
    replies = iter([(200, {}, page)])

    def http(*a, **k):
        for r in replies:
            return r
        raise ep.SharedListingFailed("x")
    monkeypatch.setattr(c, "_http", http)
    assert c.list_models() == ["a"] and c.models_status == "capped"


def test_m1_gemini_pages_left_unread_are_capped():
    from modellens import families
    n = iter(range(99))

    def pages(method, url, headers, body=None, **k):
        i = next(n)
        return 200, {}, {"models": [{"name": f"models/m{i}"}], "nextPageToken": f"t{i}"}
    c = _client(pages, "gemini")
    assert len(c.list_models()) == families.get("gemini").max_pages and c.models_status == "capped"


def test_m1_m2_user_findings_stay_and_size_notes_go():
    from modellens.detectors import endpoint as ep
    new = [Evidence(field="deployment.context_length", value=1, confidence=0.6, source="listing:openrouter")]
    mine = Evidence(field="deployment.listing_findings", value=["mine"], confidence=1.0, source="user")
    old = [listings.findings_evidence([ep.LISTING_TOO_LARGE, ep.LISTING_ENTRY_PAST_CAP, "routing: x"]), mine]
    out = [(e.source, e.value) for e in listings.refresh(old, new) if e.field == "deployment.listing_findings"]
    assert [v for _, v in out] == [["routing: x"], ["mine"]] and out[-1][0] == "user"


def test_m3_a_hit_of_an_untimed_list_keeps_a_date(lz):
    p = prof("m", (["a"], KEYED, NEW, False), (WITH, "catalogue:/api/tags", None, False), at=LATER)
    (row,) = wl.endpoint_rows([p], wl.load(user=False)[0])
    assert row["date"] == row["items"][0]["date"] == LATER[:10]
