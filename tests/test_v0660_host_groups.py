# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""core 0.66.0 (plan): host groups (lab, cloud, inference, router). The shipped table, matching on
label boundaries, the user's file, and `plugin_api.host_groups`. Local files only: nothing is sent."""
from __future__ import annotations

from urllib.parse import urlsplit

import pytest
import yaml

from modellens import endpoints, hostgroups, plugin_api

# Known endpoints no row covers on purpose: what their host does was not clear from its page or its list (2026-12-22).
# A new endpoint fails the test below until it gets a row in host_groups.yaml or a place here.
UNCLASSIFIED = {
    "ai-maas.wair.ac.cn", "api.360.cn", "api.above.dev", "api.abliteration.ai", "api.bee.heossi.com", "api.cedarllm.com",
    "api.compactif.ai", "api.infersia.com", "api.klavo.ru", "api.lab.vispark.in", "api.llamagate.dev", "api.rayline.ai",
    "api.refuseless.com", "api.stima.tech", "api.synthetic.new", "api.tokenify.dev", "api.v0.dev", "api.zerogpu.ai",
    "cheapllm.shop", "gate.joingonka.ai", "gen.pollinations.ai", "hyper.charm.land", "kymaapi.com", "nokeep.ai",
    "api.openinfer.ai", "api.publicai.co", "api.inferenceapis.com", "router.hostinger.com", "router.sokkan.ch"}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    return h


def one(url):
    return plugin_api.host_groups([url])["hosts"][url]


def write(home, rows, **top):
    (home / "host_groups.yaml").write_text(yaml.safe_dump({"version": 1, "hosts": rows, **top}))


def row(**kw):
    return {"name": "Mine", "domains": ["llm.example.net"], "groups": ["cloud"], **kw}


# ---------------------------------------------------------------- AT1: the shipped table
@pytest.mark.parametrize("url,groups", [
    ("https://api.anthropic.com/v1", ["lab"]), ("https://generativelanguage.googleapis.com/v1beta/openai", ["lab"]),
    ("https://api.deepseek.com", ["lab"]), ("https://bedrock-runtime.us-east-1.amazonaws.com/openai/v1", ["cloud"]),
    ("https://oai.endpoints.kepler.ai.cloud.ovh.net/v1", ["cloud"]), ("https://api.deepinfra.com/v1/openai", ["inference"]),
    ("https://api.novita.ai/openai/v1", ["inference"]), ("https://openrouter.ai/api/v1", ["router"]),
    ("https://router.huggingface.co/v1", ["router"])])
def test_at1_the_owners_examples(url, groups):
    got = one(url)
    assert got["groups"] == groups and not got["local"] and got["source"] == "shipped" and got["why"]


def test_at1_every_known_endpoint_is_decided():
    eps = [e for e in endpoints.load(user=False)[0] if not e.local]
    got = plugin_api.host_groups([e.base_url for e in eps])["hosts"]
    none = {urlsplit(e.base_url).hostname for e in eps if not got[e.base_url]["groups"]}
    assert none == UNCLASSIFIED


def test_at1_the_four_groups_and_their_help():
    doc = plugin_api.host_groups([])
    assert [g["id"] for g in doc["groups"]] == ["lab", "cloud", "inference", "router"] and doc["warnings"] == []
    assert all(g["label"] and g["help"] for g in doc["groups"])


# ---------------------------------------------------------------- AT2: matching
@pytest.mark.parametrize("url", [
    "https://notopenai.com/v1", "https://openai.com.evil.test/v1", "https://evil.test/openai.com", "https://com/v1x.y"])
def test_at2_only_whole_labels_match(url):
    assert one(url)["groups"] == []


def test_at2_longest_match_case_port_and_trailing_dot():
    rows = hostgroups.validate({"version": 1, "hosts": [row(domains=["x.test"]), row(domains=["a.x.test"], groups=["lab"]),
                                                        row(domains=["*.x.test"], groups=["router"])]})
    assert [hostgroups.match(h, rows)["groups"] for h in ("x.test", "b.a.x.test", "b.x.test")] == [["cloud"], ["lab"], ["router"]]
    assert one("https://API.OpenAI.com.:8443/v1")["groups"] == ["lab"]


@pytest.mark.parametrize("host,groups", [                   # a cloud's customers are not the cloud
    ("ec2-3-4-5-6.compute-1.amazonaws.com", []), ("ab12.execute-api.us-east-1.amazonaws.com", []), ("vm.eastus.cloudapp.azure.com", []),
    ("my-bucket.oss-cn-beijing.aliyuncs.com", []), ("vps-1.vps.ovh.net", []), ("bedrock-data.s3.amazonaws.com", []), ("8.8.8.8", []), ("bedrock.amazonaws.com", []),
    ("bedrock-mantle.us-east-1.api.aws", ["cloud"]), ("bedrock.ap-southeast-2.amazonaws.com", ["cloud"]),
    ("us-central1-aiplatform.googleapis.com", ["lab", "cloud"]), ("my-res.openai.azure.com", ["cloud"]),
    ("cn-hongkong.dashscope.aliyuncs.com", ["lab", "cloud"]), ("dashscope-us.aliyuncs.com", ["lab", "cloud"])])
def test_at2_clouds_only_by_their_model_services(host, groups):
    assert one(f"https://{host}/v1")["groups"] == groups


def test_at2_a_star_never_crosses_a_label_or_covers_a_whole_domain():
    assert hostgroups._like("a*b*c", "a-b-c") and not hostgroups._like("ab*ba", "aba")
    for bad in ("*.com", "*", "a.*.com", "x.*"):
        with pytest.raises(hostgroups.HostGroupsError):
            hostgroups.validate({"version": 1, "hosts": [row(domains=[bad])]})


@pytest.mark.parametrize("url", ["http://127.0.0.1:11434/v1", "http://localhost:8000", "http://[::1]:8080/v1", "http://10.1.2.3/v1",
                                 "http://192.168.1.5:1234", "http://gpu-box:8000/v1", "http://box.local/v1", "http://0.0.0.0:8000",
                                 "http://100.64.1.2:8000/v1", "http://127.1/v1", "http://0x7f.0.0.1/v1", "http://2130706433/v1"])
def test_at2_local_hosts(url):
    assert one(url)["local"] is True and one(url)["groups"] == []


@pytest.mark.parametrize("junk", ["", "x", "/models/a.gguf", "http://", "http://[bad", None, 5, "https://" + "a." * 5000 + "com"])
def test_at2_junk_never_raises(junk):
    got = plugin_api.host_groups([junk])["hosts"][junk]
    assert got["groups"] == [] and got["local"] is False


# ---------------------------------------------------------------- AT3: the user's file
TAGGED = "version: 1\nhosts:\n- {name: A, domains: [a.example.com], groups: [lab], why: %s}\n"


def test_at3_a_user_row_wins_and_adds(home):
    before = plugin_api.host_groups([])["digest"]
    write(home, [row(), row(name="OR", domains=["openrouter.ai"], groups=["inference", "router"], why="mine")])
    doc = plugin_api.host_groups(["https://llm.example.net/v1", "https://openrouter.ai/api/v1", "https://api.openai.com/v1"])
    a, b, c = doc["hosts"].values()
    assert (a["groups"], a["source"]) == (["cloud"], "user")
    assert (b["groups"], b["why"], b["source"]) == (["inference", "router"], "mine", "user")
    assert c["source"] == "shipped" and doc["warnings"] == [] and doc["digest"] != before


def test_at3_a_users_shorter_domain_still_wins(home):
    write(home, [row(domains=["tencent.com"], groups=["router"])])
    assert one("https://api.hunyuan.cloud.tencent.com/v1")["groups"] == ["router"]


@pytest.mark.parametrize("text", [
    "nope", "version: 2\nhosts: []\n", "version: 1\nhosts: [&a {name: x}, *a]\n", "version: 1\nhosts: {}\n", "\xff\xfe", "[" * 5000, "version: 1\nhosts: " + "[" * 100_000,
    TAGGED % "!!timestamp abc", TAGGED % "!!int ''", TAGGED % "!!bool foo", TAGGED % "!!str ok",
    yaml.safe_dump({"version": 1, "hosts": [row(groups=["vendor"])]}), yaml.safe_dump({"version": 1, "hosts": [row(groups=[])]}),
    yaml.safe_dump({"version": 1, "hosts": [row(groups=["lab", "lab"])]}), yaml.safe_dump({"version": 1, "hosts": [row(colour="red")]}),
    yaml.safe_dump({"version": 1, "hosts": [row(domains=["https://x.example/v1"])]}),
    yaml.safe_dump({"version": 1, "hosts": [row(), row(name="Again")]}),
    yaml.safe_dump({"version": 1, "hosts": [row(why="sk-ant-api03-" + "a1B2" * 20)]}),
    yaml.safe_dump({"version": 1, "hosts": [row(why="w" * 121)]}), "#" * (300 * 1024)])
def test_at3_a_bad_user_file_is_one_warning(home, text):
    (home / "host_groups.yaml").write_text(text, encoding="latin-1")
    doc = plugin_api.host_groups(["https://openrouter.ai/api/v1"])
    assert len(doc["warnings"]) == 1 and "host_groups.yaml" in doc["warnings"][0] and "a1B2a1B2" not in doc["warnings"][0]
    assert doc["hosts"]["https://openrouter.ai/api/v1"]["groups"] == ["router"]


def test_at3_files_are_read_again_only_when_they_change(home, monkeypatch):
    plugin_api.host_groups([])
    reads = []
    real = hostgroups.read_file
    monkeypatch.setattr(hostgroups, "read_file", lambda p: reads.append(p) or real(p))
    plugin_api.host_groups([])
    assert reads == []
    write(home, [row()])
    assert one("https://llm.example.net/v1")["groups"] == ["cloud"] and len(reads) == 1


def test_a_public_address_in_hex_is_not_local():
    assert one("http://0x08080808/v1")["local"] is False
