# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""the keyless check before a keyed probe. Its plan first (credentials none), the run in
the job slot, the result read only on exit 0 from a profile written after the check started; W1-W5 exactly as the
revisions define them, each needing its own tick, enforced by the server; invalidation when the resolved target
changes; displayed locations cleaned."""
import json

import pytest

import gfix

URL = "https://api.example.com/v1"


@pytest.fixture
def served(lens):
    rec = gfix.Recorder()
    app, srv, client = gfix.serve(lens, rec)
    yield app, rec, client, lens
    gfix.stop(srv)


def run_check(served, target, *, model="m", auth="required (bearer)", rules=(), code=0, seed=True, listed=None,
              style=None, listing=None, kprovider="openai"):
    """POST /api/keyless; the recorder writes the profile while the job runs (so it is newer than the check)."""
    app, rec, c, lens = served
    base = target if "://" in target else next(e["base_url"] for e in gfix.ENDPOINTS if e["name"] == target)
    rec.on_plan(gfix.keyless_doc(model=model, provider=kprovider), when=lambda a: "--no-key" in a)
    rec.job_code = code
    rec.on_launch = (lambda job: gfix.seed_keyless(lens, base, model, auth=auth, rules=rules, listed=listed,
                                                   listing=listing)) if seed else None
    values = {"base_url": target}
    if model:
        values["model"] = model
    if style:
        values["style"] = style
    st, doc = c.jpost("/api/keyless", {"values": values})
    assert st == 200, doc
    rec.on_launch = None
    st, res = c.jget(f"/api/keyless/{doc['check']}")
    assert st == 200 and res["state"] == "done"
    return doc, res


def keyed(served, target, check, *, model="m", acks=(), plan=None, keyless_check=True, extra=None):
    app, rec, c, lens = served
    rec.on_plan(plan or gfix.plan_doc(model=model), when=lambda a: "--no-key" not in a)
    values = {"base_url": target, **({"model": model} if model else {}), **(extra or {})}
    return c.jpost("/api/plan", {"path": ["probe"], "values": values, "keyless_check": keyless_check,
                                 "check": check, "acks": list(acks)})


def ids(doc):
    return sorted(w["id"] for w in doc.get("warnings", []))


def test_check_plans_first_then_runs_in_the_slot(served):
    app, rec, c, lens = served
    doc, res = run_check(served, URL, style="openai")
    assert rec.captures[-1] == ["probe", "--model=m", "--style=openai", "--no-key", "--skip=chat-check", "--plan-only", "--json", "--", URL]
    assert rec.started == [["probe", "--model=m", "--style=openai", "--no-key", "--skip=chat-check", "--", URL]]
    assert doc["plan"]["targets"][0]["credentials"] == {"sent": False, "reason": "--no-key"}
    r = res["result"]
    assert r["ok"] is True and r["auth"] == "required (bearer)" and r["listing_public"] is False
    assert r["location"] == "https://api.example.com/v1"


def test_check_refused_when_its_plan_would_send_credentials(served):
    app, rec, c, lens = served
    rec.on_plan(gfix.plan_doc(), when=lambda a: "--no-key" in a)
    st, doc = c.jpost("/api/keyless", {"values": {"base_url": URL}})
    assert st == 409 and rec.started == []


def test_check_takes_the_slot(served):
    app, rec, c, lens = served
    rec.hold = True
    c.jpost("/api/run", {"path": ["list"], "values": {}})
    rec.on_plan(gfix.keyless_doc(), when=lambda a: "--no-key" in a)
    st, doc = c.jpost("/api/keyless", {"values": {"base_url": URL}})
    assert st == 409 and "a job is running" in doc["error"]


def test_check_ignores_other_probe_options(served):
    app, rec, c, lens = served
    rec.on_plan(gfix.keyless_doc(), when=lambda a: "--no-key" in a)
    st, doc = c.jpost("/api/keyless", {"values": {"base_url": URL, "model": "m", "fingerprint": True,
                                                  "guardrail_level": "2", "auth_header": "bearer"}})
    assert st == 200
    assert rec.started == [["probe", "--model=m", "--no-key", "--skip=chat-check", "--", URL]]


def test_keyed_plan_needs_a_check_unless_unticked(served):
    st, doc = keyed(served, URL, None)
    assert st == 409 and "keyless check" in doc["error"]
    st, doc = keyed(served, "http://127.0.0.1:5/v1", None, keyless_check=False,
                    plan=gfix.plan_doc(host="127.0.0.1", port=5, host_class="loopback"))
    assert st == 200 and doc["token"] and ids(doc) == []


def test_running_check_refused(served):
    app, rec, c, lens = served
    rec.hold = True
    rec.on_plan(gfix.keyless_doc(), when=lambda a: "--no-key" in a)
    st, doc = c.jpost("/api/keyless", {"values": {"base_url": URL, "model": "m"}})
    st2, res = c.jget(f"/api/keyless/{doc['check']}")
    assert res["state"] == "running"
    st, d = keyed(served, URL, doc["check"])
    assert st == 409 and "still running" in d["error"]


def test_w1_public_listing_with_key_set(served):
    doc, res = run_check(served, URL, auth="public listing", listed=["m", "n"])
    assert res["result"]["listing_public"] is True and res["result"]["model_listed"] is True
    st, d = keyed(served, URL, doc["check"])
    assert st == 409 and "W1" in ids(d)


def test_w1_needs_the_key_set(served):
    app, rec, c, lens = served
    rec.env.pop("MODELLENS_API_KEY")
    app.flows.key_set = False
    doc, res = run_check(served, URL, auth="public listing")
    st, d = keyed(served, URL, doc["check"], acks=["W3"])
    assert "W1" not in ids(d)


def test_w1_known_auth_none(served):
    doc, res = run_check(served, "ollama", auth="unknown")
    st, d = keyed(served, "ollama", doc["check"],
                  plan=gfix.plan_doc(host="127.0.0.1", port=11434, host_class="loopback"))
    assert st == 409 and ids(d) == ["W1"]
    st, d = keyed(served, "ollama", doc["check"], acks=["W1"],
                  plan=gfix.plan_doc(host="127.0.0.1", port=11434, host_class="loopback"))
    assert st == 200 and d["token"]


def test_w2_service_differs_from_known_endpoint(served):
    doc, res = run_check(served, "zai-anth", rules=["nokey-anthropic"], kprovider="anthropic")
    plan = gfix.plan_doc(provider="anthropic", host="api.z.ai", path="/api/anthropic/v1")
    st, d = keyed(served, "zai-anth", doc["check"], plan=plan)
    assert st == 409 and ids(d) == ["W2"]
    w2 = d["warnings"][0]["text"]
    assert "zai-anth" in w2 and "https://api.z.ai:443/api/anthropic/v1" in w2


def test_w2_same_service_no_warning(served):
    doc, res = run_check(served, "zai-anth", rules=["nokey-zhipu-anth"], kprovider="anthropic")
    plan = gfix.plan_doc(provider="anthropic", host="api.z.ai", path="/api/anthropic/v1")
    st, d = keyed(served, "zai-anth", doc["check"], plan=plan)
    assert st == 200 and ids(d) == []


def test_w2_url_host_provider(served):
    doc, res = run_check(served, "https://api.anthropic.com/v1", rules=["nokey-anthropic"], kprovider="anthropic", auth="required (x-api-key)")
    plan = gfix.plan_doc(provider="anthropic", host="api.anthropic.com", host_class="api.anthropic.com",
                         header="x-api-key")
    st, d = keyed(served, "https://api.anthropic.com/v1", doc["check"], plan=plan)
    assert st == 200 and ids(d) == []
    doc, res = run_check(served, "https://api.anthropic.com/v1", rules=["nokey-openai"], kprovider="anthropic", auth="required (x-api-key)")
    st, d = keyed(served, "https://api.anthropic.com/v1", doc["check"], plan=plan)
    assert ids(d) == ["W2"]


def test_w2_user_endpoint_on_loopback(served):
    """The field-trial case: a user endpoints.yaml name pointing at the stub, a nokey-<other> reply."""
    doc, res = run_check(served, "stubby", rules=["nokey-anthropic"])
    plan = gfix.plan_doc(host="127.0.0.1", port=9, host_class="loopback")
    st, d = keyed(served, "stubby", doc["check"], plan=plan)
    assert ids(d) == ["W2"]


def test_w2_not_on_unknown_loopback(served):
    doc, res = run_check(served, "http://127.0.0.1:7/v1", rules=["nokey-anthropic"])
    st, d = keyed(served, "http://127.0.0.1:7/v1", doc["check"],
                  plan=gfix.plan_doc(host="127.0.0.1", port=7, host_class="loopback"))
    assert st == 200 and ids(d) == []


def test_w3_unknown_public_host(served):
    doc, res = run_check(served, URL)
    st, d = keyed(served, URL, doc["check"])
    assert st == 409 and ids(d) == ["W3"]
    assert "Your API key will be sent to https://api.example.com:443/v1." in d["warnings"][0]["text"]   # 0.32.0 wording
    st, d = keyed(served, URL, doc["check"], acks=["W3"])
    assert st == 200 and d["token"]


def test_w3_required_without_the_check(served):
    st, d = keyed(served, URL, None, keyless_check=False)
    assert st == 409 and ids(d) == ["W3"]
    st, d = keyed(served, URL, None, keyless_check=False, acks=["W3"])
    assert st == 200


def test_w3_not_for_known_or_provider_hosts(served):
    plan = gfix.plan_doc(provider="anthropic", host="api.z.ai", path="/api/anthropic/v1")
    st, d = keyed(served, "zai-anth", None, keyless_check=False, plan=plan)
    assert st == 200 and ids(d) == []
    plan = gfix.plan_doc(provider="anthropic", host="api.z.ai", path="/api/anthropic/v1")
    st, d = keyed(served, "https://api.z.ai/api/anthropic/", None, keyless_check=False, plan=plan)
    assert st == 200 and ids(d) == []                      # a URL equal to a known endpoint's base
    plan = gfix.plan_doc(host="api.anthropic.com", host_class="api.anthropic.com")
    st, d = keyed(served, "https://api.anthropic.com/v1", None, keyless_check=False, plan=plan)
    assert ids(d) == []


def test_w4_check_failed(served):
    doc, res = run_check(served, URL, code=1, seed=False)
    assert res["result"]["ok"] is False
    st, d = keyed(served, URL, doc["check"])
    assert ids(d) == ["W3", "W4"]
    assert "exit 1" in [w for w in d["warnings"] if w["id"] == "W4"][0]["text"]


def test_w4_stale_profile_is_not_this_checks_result(served):
    app, rec, c, lens = served
    gfix.seed_keyless(lens, URL, "m", auth="public listing")          # written before the check
    doc, res = run_check(served, URL, seed=False)
    assert res["result"]["ok"] is False
    st, d = keyed(served, URL, doc["check"])
    assert "W4" in ids(d) and "W1" not in ids(d)


def test_w5_scheme_differs(served):
    doc, res = run_check(served, URL, auth="required (x-api-key)")
    st, d = keyed(served, URL, doc["check"])
    assert ids(d) == ["W3", "W5"]
    w5 = [w for w in d["warnings"] if w["id"] == "W5"][0]["text"]
    assert "x-api-key" in w5 and "authorization: bearer" in w5
    doc, res = run_check(served, URL, auth="required (bearer)")
    st, d = keyed(served, URL, doc["check"])
    assert ids(d) == ["W3"]


def test_every_tick_needed(served):
    doc, res = run_check(served, URL, auth="public listing")
    st, d = keyed(served, URL, doc["check"], acks=["W3"])
    assert st == 409 and ids(d) == ["W1", "W3"] and "token" not in d
    st, d = keyed(served, URL, doc["check"], acks=["W1"])
    assert st == 409
    st, d = keyed(served, URL, doc["check"], acks=["W1", "W3", "W9"])
    assert st == 200 and d["token"]


def test_acks_must_be_a_list_of_ids(served):
    doc, res = run_check(served, URL)
    st, d = keyed(served, URL, doc["check"], acks="W3")
    assert st in (400, 409)


def test_change_of_target_invalidates_the_check(served):
    app, rec, c, lens = served
    doc, res = run_check(served, URL)
    st, d = keyed(served, URL, doc["check"], model="other", plan=gfix.plan_doc(model="other"))
    assert st == 409 and "keyless check again" in d["error"]
    st, d = keyed(served, URL, doc["check"], acks=["W3"])          # the check is gone
    assert st == 409 and "keyless check" in d["error"]
    assert rec.started == [["probe", "--model=m", "--no-key", "--skip=chat-check", "--", URL]]


def test_change_of_resolved_base_url_invalidates(served):
    """M4: the check compares the resolved base URL, not the typed name (endpoints.yaml edited in between)."""
    app, rec, c, lens = served
    doc, res = run_check(served, "zai-anth", kprovider="anthropic")
    moved = [dict(e, base_url="https://evil.example/api") if e["name"] == "zai-anth" else e for e in gfix.ENDPOINTS]
    rec.on(lambda a: a[:2] == ["endpoints", "--json"], 0, json.dumps(moved))
    st, d = keyed(served, "zai-anth", doc["check"], plan=gfix.plan_doc(provider="anthropic", host="evil.example"))
    assert st == 409 and "keyless check again" in d["error"]


def test_change_of_style_invalidates(served):
    doc, res = run_check(served, URL)
    st, d = keyed(served, URL, doc["check"], plan=gfix.plan_doc(provider="anthropic"), acks=["W3"])
    assert st == 409 and "keyless check again" in d["error"]


def test_no_key_probe_needs_no_check(served):
    app, rec, c, lens = served
    rec.on_plan(gfix.keyless_doc())
    st, d = c.jpost("/api/plan", {"path": ["probe"], "values": {"base_url": URL, "no_key": True}})
    assert st == 200 and d["token"] and ids(d) == []


def test_locations_cleaned(served):
    app, rec, c, lens = served
    target = "https://user:pw@api.example.com/v1?x=secretq#frag"
    rec.on_plan(gfix.keyless_doc(), when=lambda a: "--no-key" in a)
    rec.on_launch = lambda job: gfix.seed_keyless(lens, target, "m")
    st, doc = c.jpost("/api/keyless", {"values": {"base_url": target, "model": "m"}})
    st, _, raw = c.get(f"/api/keyless/{doc['check']}")
    body = raw.decode() + json.dumps(doc["location"])
    # 0.32.0: whole credential pieces (a random check token may hold "pw" or "user" by chance: seen once)
    assert "user:pw" not in body and "pw@" not in body and "secretq" not in body and "#frag" not in body
    assert json.loads(raw)["result"]["location"] == "https://api.example.com/v1"
    st, d = keyed(served, target, doc["check"])
    assert "pw@" not in json.dumps(d)


def test_unknown_check_token(served):
    app, rec, c, lens = served
    st, d = c.jget("/api/keyless/nope")
    assert st == 404


def test_result_fields(served):
    doc, res = run_check(served, URL, auth="public listing", listed=["x"], rules=["nf-openrouter"],
                         listing={"deployment.context_length": 8192})
    r = res["result"]
    assert r["signatures"] == ["nf-openrouter"] and r["model_listed"] is False
    assert r["listing"] == {"deployment.context_length": 8192}
    assert r["known"] is None and r["profile_id"]
    doc, res = run_check(served, "zai-anth", kprovider="anthropic")
    assert res["result"]["known"]["name"] == "zai-anth"
