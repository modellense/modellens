# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.47.0 (plan, review M1-M6): a lookup that continues after its request limit, role
mailboxes, the holder's city, origin ASNs, listed regions as country codes, `mll endpoints stats`.

Offline as test_v0420_hostinfo: the resolver override, scripts/test_server.py's RDAP_MODES (SYNTHETIC) through an
in-process transport, a fake clock.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from modellens import endpoints, hostinfo, plugin_api
from modellens.hostinfo import rdap
from modellens.hostinfo import store as hstore
from test_v0420_hostinfo import ORIGIN, PERSON, TS, Net, env, invoke, run_lookup, store_bytes, user_endpoints  # noqa: F401

DROPPED = (TS.RDAP_GROUP_PERSONAL, TS.RDAP_PERSON_ABUSE, TS.RDAP_STREET, TS.RDAP_POSTCODE, TS.RDAP_PHONE, "Suite 9",
           *PERSON)
KEPT = (TS.RDAP_ROLE_ABUSE, TS.RDAP_ROLE_NOC, TS.RDAP_REG_ABUSE)


def _entity(roles, email, kind="group"):
    card = [["version", {}, "text", "4.0"], ["fn", {}, "text", "X"], ["email", {}, "text", email]]
    if kind:
        card.insert(1, ["kind", {}, "text", kind])
    return {"roles": roles, "vcardArray": ["vcard", card]}


# ---------------------------------------------------------------- H4 (review M4): role mailboxes only
@pytest.mark.parametrize("ent,kept", [
    (_entity(["abuse"], "abuse@net.example"), True),
    (_entity(["noc"], "NOC-Team@Net.Example", "org"), True),
    (_entity(["technical"], "ripe.abuse@net.example"), True),
    (_entity(["abuse"], "abuse@registrar.example", None), True),           # kind-less: role abuse only
    (_entity(["technical"], "hostmaster@net.example", None), False),       # kind-less, not abuse
    (_entity(["technical"], "jane.q.person@net.example"), False),          # a group with a personal mailbox
    (_entity(["abuse"], "abuse@person.example", "individual"), False),     # a person
    (_entity(["registrant"], "abuse@net.example"), False),                 # not a contact role
    (_entity(["abuse"], "abuse @net.example"), False),
    (_entity(["abuse"], "abuse@localhost"), False),
    (_entity(["abuse"], "a@b@net.example"), False),
    (_entity(["abuse"], "abuse@net.example\n"), True),                     # stripped, as written
    (_entity(["abuse"], "abuse\x1b@net.example"), False),
])
def test_h4_contacts_rule(ent, kept):
    got = rdap.read_contacts({"entities": [{"roles": ["registrant"], "entities": [ent]}]})
    assert bool(got) is kept, got


def test_h4_contacts_merge_roles_and_cap():
    ents = [_entity(["abuse"], "abuse@n.example"), _entity(["technical"], "abuse@n.example")]
    ents += [_entity(["noc"], f"noc-{i}@n.example") for i in range(20)]
    got = rdap.read_contacts({"entities": ents})
    assert got[0] == {"role": "abuse,technical", "email": "abuse@n.example"} and len(got) == rdap.CONTACTS_MAX


# ---------------------------------------------------------------- H5/H6: city and ASN
def test_h5_city_structured_only_h6_asn_from_reply():
    holder = {"roles": ["registrant"], "vcardArray": ["vcard", [
        ["kind", {}, "text", "org"], ["fn", {}, "text", "Holder"],
        ["adr", {"label": "1 St\nTown\nXX"}, "text", ["", "Suite", "1 St", "Town", "Region", "12345", "Canada"]]]]}
    r = rdap.read_ip({"entities": [holder], "arin_originas0_originautnums": [64501, 64500, True, 0, "x"]},
                     "https://r.example/")
    assert (r["city"], r["city_region"], r["asns"], r["reader"]) == ("Town", "Region", [64500, 64501], rdap.READER)
    assert not any(x in json.dumps(r) for x in ("1 St", "12345", "Suite"))
    holder["vcardArray"][1][2] = ["adr", {"label": "1 St\nTown\nCanada"}, "text", ["", "", "", "", "", "", ""]]
    r = rdap.read_ip({"entities": [holder]}, "https://r.example/")
    assert r["city"] is None and r["city_region"] is None and r["asns"] is None


# ---------------------------------------------------------------- /3: end to end on rdap-contacts
def test_a2_contacts_end_to_end_and_surfaces(env):
    user_endpoints(env["home"], ("exapi", "https://api.example.com/v1", "US"), ("exchat", "https://chat.example.net", None))
    run = run_lookup(["api.example.com", "chat.example.net"], Net("rdap-contacts"))
    assert not run.failed
    raw = store_bytes(env["home"])
    assert all(x.encode() in raw for x in KEPT) and not any(x.encode() in raw for x in DROPPED)
    ip = hstore.read()["ip_rdap"]["192.0.2.10"]
    assert (ip["city"], ip["city_region"], ip["asns"]) == (*TS.RDAP_CITY, TS.RDAP_ASNS)
    show = invoke(env["tmp"], "endpoints", "show", "exapi").stdout
    stats = invoke(env["tmp"], "endpoints", "stats").stdout
    sj = json.loads(invoke(env["tmp"], "endpoints", "stats", "--json").stdout)
    for out in (show, stats, json.dumps(sj)):
        assert TS.RDAP_ROLE_ABUSE in out and not any(x in out for x in DROPPED)
    assert TS.RDAP_CITY[0] in show and "AS64500" in show and "listed region: US [US]" in show
    # review M6: never in the list, the lookup document or a plan
    lst = invoke(env["tmp"], "endpoints").stdout + invoke(env["tmp"], "endpoints", "--json").stdout
    assert not any(x in lst for x in (*KEPT, TS.RDAP_CITY[0]))
    plan = invoke(env["tmp"], "endpoints", "lookup", "exapi", "--plan-only", "--json").stdout
    assert not any(x in plan for x in (*KEPT, TS.RDAP_CITY[0]))
    assert hostinfo.host_line("api.example.com") and TS.RDAP_ROLE_ABUSE not in hostinfo.host_line("api.example.com")
    # stats: counts and the shared address (both hosts resolve to 192.0.2.10)
    assert sj["by_asn"][0]["value"] == 64500 and sj["by_city"][0]["value"] == ", ".join(TS.RDAP_CITY)
    assert {"kind": "address", "value": "192.0.2.10", "endpoints": ["exapi", "exchat"]} in sj["shared"]
    assert {c["email"] for c in sj["contacts"]} >= set(KEPT)
    assert plugin_api.endpoint_stats_status() == {"doc": sj, "unreadable": False}


# ---------------------------------------------------------------- H1/H2, review M1/M2
def test_a1_cut_exits_0_and_new_continues(env, monkeypatch):
    user_endpoints(env["home"], ("ex1", "https://two.example.net/v1", None), ("ex2", "https://chat.example.net/v1", None),
                   ("ex3", "https://a.example.co.uk/v1", None))
    names = ["ex1", "ex2", "ex3"]
    net = Net()
    r = invoke(env["tmp"], "endpoints", "lookup", *names, "--max-requests", "6", "--json", net=net, monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    doc = json.loads(r.stdout)
    assert doc["left"] and doc["continue"] == "mll endpoints lookup --new ex1 ex2 ex3"
    t = invoke(env["tmp"], "endpoints", "lookup", *names, "--new", "--max-requests", "200", net=net, monkeypatch=monkeypatch)
    assert t.exit_code == 0 and "request limit reached" not in t.output
    known = hstore.read()
    hosts = ["two.example.net", "chat.example.net", "a.example.co.uk"]
    assert all(hostinfo.finished(h, known) for h in hosts)
    before = len(net.log)
    again = invoke(env["tmp"], "endpoints", "lookup", *names, "--new", net=net, monkeypatch=monkeypatch)
    assert again.exit_code == 0 and "nothing new" in again.output and len(net.log) == before
    assert invoke(env["tmp"], "endpoints", "lookup", "ex1", "--new", "--refresh").exit_code == 2


def test_a1_cut_text_line_and_all_order(env, monkeypatch):
    user_endpoints(env["home"], ("ex1", "https://two.example.net/v1", None), ("ex2", "https://chat.example.net/v1", None))
    known = {"host_lookup": {"chat.example.net": {"status": "ok", "addresses": [], "looked_at": "2026-01-01"},
                             "two.example.net": {"status": "partial", "addresses": [{"address": "192.0.2.10",
                                                                                     "class": "public"}]}}}
    assert hostinfo.order(["chat.example.net", "two.example.net", "new.example.net"], known) == \
        ["new.example.net", "two.example.net", "chat.example.net"]
    r = invoke(env["tmp"], "endpoints", "lookup", "ex1", "ex2", "--max-requests", "4", net=Net(), monkeypatch=monkeypatch)
    assert r.exit_code == 0 and "request limit reached" in r.output and "--new ex1 ex2` continues" in r.output


def test_a1_real_failure_still_exits_1(env, monkeypatch):
    r = invoke(env["tmp"], "endpoints", "lookup", "https://chat.example.net", net=Net("rdap-429"), monkeypatch=monkeypatch)
    assert r.exit_code == 1


# ---------------------------------------------------------------- H3, review M3
def test_a4_old_store_upgraded_rows_asked_again(env, monkeypatch):
    p = env["home"] / hstore.FILE
    con = sqlite3.connect(p)
    old = hstore.SCHEMA.replace(" country_source TEXT,", "")
    con.executescript(old)
    con.execute("INSERT INTO ip_rdap(address, holder, country, looked_at, result) VALUES "
                "('192.0.2.10', 'Old Holder', 'US', ?, 'ok')", (hostinfo.now_iso(),))
    con.execute("INSERT INTO domain_rdap(domain, registrar, looked_at, result) VALUES ('example.net', 'Old', ?, 'ok')",
                (hostinfo.now_iso(),))
    con.commit()
    con.close()
    user_endpoints(env["home"], ("exchat", "https://chat.example.net", None))
    plan = json.loads(invoke(env["tmp"], "endpoints", "lookup", "exchat", "--plan-only", "--json").stdout)
    st = {s["name"]: s["requests_max"] for s in plan["targets"][0]["stages"]}
    net = Net("rdap-contacts")
    r = invoke(env["tmp"], "endpoints", "lookup", "exchat", net=net, monkeypatch=monkeypatch)
    assert r.exit_code == 0, r.output
    paths = net.rdap()
    assert sum("/ip/" in x for x in paths) == 1 and sum("/domain/" in x for x in paths) == 1
    assert sum("/ip/" in x for x in paths) <= st["rdap ip"] and sum("/domain/" in x for x in paths) <= st["rdap domain"]
    k = hstore.read()
    assert k["ip_rdap"]["192.0.2.10"]["reader"] == rdap.READER and k["domain_rdap"]["example.net"]["reader"] == rdap.READER


# ---------------------------------------------------------------- H7
def test_a5_region_codes():
    assert [hostinfo.region_codes(r) for r in ("China", "China (Beijing)", "China (Hong Kong)", "Singapore", "US",
                                               "US (Virginia)", "global", "local", "Germany (Frankfurt)", "DE", "Atlantis",
                                               None, "", "united kingdom")] == \
        [["CN"], ["CN"], ["HK"], ["SG"], ["US"], ["US"], [], [], ["DE"], ["DE"], [], [], [], ["GB"]]
    eps, _ = endpoints.load(user=False)
    for e in eps:
        if e.region not in (None, "global", "local"):
            assert hostinfo.region_codes(e.region), e.region
    assert hostinfo.compare("China", ["CN"]) == "same" and hostinfo.compare("Germany", ["US"]) == "differs"


# ---------------------------------------------------------------- review M5
def test_m5_stats_unreadable_and_never_raises(env, monkeypatch):
    def boom():
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(hstore, "read", boom)
    assert plugin_api.endpoint_stats_status() == {"doc": None, "unreadable": True}
    r = invoke(env["tmp"], "endpoints", "stats")
    assert r.exit_code == 1 and "cannot be read right now" in r.output


def test_m5_stats_empty_store_and_caps(env):
    doc = hostinfo.stats_doc()
    assert doc["regions"]["not_looked_up"] >= 1 and doc["shared"] == [] and doc["contacts"] == []
    rows, cut = hostinfo._count([(str(i), "e") for i in range(hostinfo.STATS_CAP + 5)])
    assert len(rows) == hostinfo.STATS_CAP and cut


# ---------------------------------------------------------------- core 0.48.2: the China group
@pytest.mark.parametrize("region,measured,want", [
    ("China", ["HK"], "same"), ("China", ["MO"], "same"), ("China (Beijing)", ["HK"], "same"),
    ("China (Hong Kong)", ["CN"], "differs"), ("China (Hong Kong)", ["HK"], "same"),   # one direction
    ("China", ["CN", "HK"], "same"), ("China", ["HK", "SG"], "differs"),
    ("Singapore", ["HK"], "differs"), ("China (Hong Kong)", ["MO"], "differs"), ("US", ["CN"], "differs"),
    ("Singapore", ["CN"], "differs"), ("global", ["HK"], None)])
def test_0482_china_group(region, measured, want):
    assert hostinfo.compare(region, measured) == want


def test_0482_group_table_is_narrow():
    assert hostinfo.COUNTRY_GROUPS == {"CN": ("CN", "HK", "MO")}
    assert hostinfo.region_codes("China") == ["CN"] and hostinfo.region_codes("China (Hong Kong)") == ["HK"]


def test_0482_stats_regions_follow_the_group(monkeypatch):
    class E:
        def __init__(self, name, region, host):
            self.name, self.region, self.local, self.base_url = name, region, False, "https://" + host + "/v1"
    views = {"a.example": ["HK"], "b.example": ["CN"], "c.example": ["HK"]}
    monkeypatch.setattr(hostinfo, "view", lambda host, known=None: {"countries": views[host], "addresses": [],
                                                                   "looked_at": "2026-12-05", "status": "ok"})
    doc = hostinfo.stats_doc(known={}, eps=[E("a", "China", "a.example"), E("b", "China (Hong Kong)", "b.example"),
                                            E("c", "Singapore", "c.example")])
    assert doc["regions"]["same"] == 1 and doc["regions"]["differs"] == 2
    assert doc["endpoints"]["a"]["compared"] == "same" and doc["endpoints"]["b"]["compared"] == "differs"
    assert doc["endpoints"]["c"]["compared"] == "differs"
