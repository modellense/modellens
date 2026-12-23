# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.67.0: settings a plugin declares as data, and the user's values for them."""
import json
import os
import stat

import pytest

from modellens import plugin_api, plugin_settings as ps, plugins
from modellens.plugin_api import Setting, SettingError


class P:
    name, version, api = "p", "1", 2

    def __init__(self, got):
        self.got = got

    def settings(self):
        if isinstance(self.got, Exception):
            raise self.got
        return self.got


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    monkeypatch.setenv("MODELLENS_HOME", str(h))
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.settings")
    plugins.discover(use_entry_points=False)
    yield h
    monkeypatch.setenv("MODELLENS_PLUGINS", "none")
    plugins.discover(use_entry_points=False)


BAD = [("not a list", "must return a list"), ([1], "not a plugin_api.Setting"), (RuntimeError("x"), "settings() failed"),
       ([Setting("Bad", "x", "switch", True)], "invalid key"), ([Setting("a", "", "switch", True)], "label"),
       ([Setting("a", "two\nlines", "switch", True)], "label"), ([Setting("a", "x", "switch", True, help="h" * 401)], "help"),
       ([Setting("a", "x", "colour", "red")], "kind must be"), ([Setting("a", "x", "switch", 1)], "true or false"),
       ([Setting("a", "x", "choice", "z", choices=("y",))], "one of"), ([Setting("a", "x", "choice", "z")], "choices"),
       ([Setting("a", "x", "choice", "z", choices=("z", "z"))], "twice"), ([Setting("a", "x", "choice", "z", choices=(1,))], "each choice"),
       ([Setting("a", "x", "number", True)], "must be a number"), ([Setting("a", "x", "number", 9, max=5)], "at most 5"),
       ([Setting("a", "x", "number", float("nan"))], "must be a number"), ([Setting("a", "x", "number", 1, min="0")], "min and max"),
       ([Setting("a", "x", "text", "t", max=5)], "min and max"), ([Setting("a", "x", "text", "a\tb")], "one line"),
       ([Setting("a", "x", "switch", True)] * 2, "twice"), ([Setting(f"k{i}", "x", "switch", True) for i in range(41)], "at most 40")]


@pytest.mark.parametrize("got,why", BAD)
def test_a_bad_declaration_is_refused_with_its_reason(got, why):
    ok, reason = ps.validated(P(got))
    assert ok == [] and why in reason


def test_discovery_accepts_every_kind_and_refuses_the_plugin_for_a_bad_one(home, monkeypatch):
    assert [s.key for s in plugins.settings_of("toyset")] == ["loud", "lang", "times", "ratio", "name"]
    from toyplugins import settings as toy
    assert toy.AT_IMPORT == {}                                  # asked while being imported: nothing, and no second discovery
    monkeypatch.setattr(toy.Toy, "settings", lambda self: [Setting("X", "x", "switch", True)])
    monkeypatch.setenv("MODELLENS_PLUGINS", "toyplugins.settings,")
    assert plugins.discover(use_entry_points=False) == []
    assert plugins.info_for("toyset").status == "refused" and "invalid key" in plugins.info_for("toyset").reason
    assert plugin_api.plugin_settings("toyset") == {}


def test_values_round_trip_and_only_changes_are_kept(home):
    assert plugin_api.plugin_settings("toyset") == {"loud": False, "lang": "en", "times": 1, "ratio": 0.5, "name": "world"}
    assert not home.exists()                                    # reading creates nothing
    plugin_api.plugin_settings_doc()
    assert not home.exists()
    assert plugin_api.set_plugin_setting("toyset", "loud", True) is True
    assert plugin_api.set_plugin_setting("toyset", "times", 3.0) == 3
    f = home / ps.FILE
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    assert json.loads(f.read_text()) == {"version": 1, "plugins": {"toyset": {"loud": True, "times": 3}}}
    assert type(plugin_api.plugin_settings("toyset")["times"]) is int
    assert plugin_api.reset_plugin_setting("toyset", "loud") is False
    plugin_api.set_plugin_setting("toyset", "times", 1)          # the default again: not kept
    assert json.loads(f.read_text())["plugins"] == {}
    assert not [p for p in os.listdir(home) if p.endswith(".tmp")]


@pytest.mark.parametrize("key,value,why", [
    ("loud", "yes", "true or false"), ("loud", 1, "true or false"), ("lang", "de", "one of"), ("lang", None, "one of"),
    ("times", 9, "1 to 5"), ("times", 1.5, "whole"), ("times", True, "number"), ("times", 10 ** 400, "number"), ("ratio", float("inf"), "number"),
    ("ratio", float("nan"), "number"), ("name", "a\nb", "one line"), ("name", "x" * 201, "one line"), ("name", 3, "one line"),
    ("name", "sk-ant-api03-" + "A1b2C3d4" * 10, "secret"), ("nope", 1, "no loaded plugin")])
def test_a_value_that_does_not_fit_is_refused_and_nothing_is_written(home, key, value, why):
    with pytest.raises(SettingError, match=why):
        plugin_api.set_plugin_setting("toyset", key, value)
    assert not (home / ps.FILE).exists()


def test_an_unknown_plugin_and_a_stale_value(home):
    with pytest.raises(SettingError):
        plugin_api.set_plugin_setting("ghost", "loud", True)
    assert plugin_api.plugin_settings("ghost") == {}
    home.mkdir()
    f = home / ps.FILE
    f.write_text(json.dumps({"version": 1, "plugins": {"toyset": {"lang": "de", "times": 2, "gone": 1}, "absent": {"k": "v"}}}))
    assert plugin_api.plugin_settings("toyset")["lang"] == "en" and plugin_api.plugin_settings("toyset")["times"] == 2
    plugin_api.set_plugin_setting("toyset", "loud", True)
    assert json.loads(f.read_text())["plugins"]["absent"] == {"k": "v"}         # a plugin that is not loaded keeps its values


@pytest.mark.parametrize("text", ["{", "[]", '{"version": 2, "plugins": {}}', '{"version": 1, "plugins": {"toyset": 3}}', "[" * 100000,
                                  " " * (ps.MAX_BYTES + 1)])
def test_a_damaged_file_reads_as_defaults_says_so_and_is_never_overwritten(home, text):
    home.mkdir()
    f = home / ps.FILE
    f.write_text(text)
    assert plugin_api.plugin_settings("toyset")["times"] == 1
    doc = plugin_api.plugin_settings_doc()
    assert doc["problem"]["path"] == str(f) and doc["problem"]["reason"]
    for go in (lambda: plugin_api.set_plugin_setting("toyset", "times", 2), lambda: plugin_api.reset_plugin_setting("toyset", "times")):
        with pytest.raises(SettingError, match="nothing was saved"):
            go()
    assert f.read_text() == text


def test_a_symlink_is_not_followed(home, tmp_path):
    home.mkdir()
    other = tmp_path / "other.json"
    other.write_text('{"version": 1, "plugins": {}}')
    (home / ps.FILE).symlink_to(other)
    with pytest.raises(SettingError, match="symbolic link"):
        plugin_api.set_plugin_setting("toyset", "times", 2)
    assert other.read_text() == '{"version": 1, "plugins": {}}'


def test_the_page_document(home):
    plugin_api.set_plugin_setting("toyset", "lang", "pl")
    doc = plugin_api.plugin_settings_doc()
    assert doc["problem"] is None and [p["name"] for p in doc["plugins"]] == ["toyset"]
    p = doc["plugins"][0]
    assert p["version"] == "1.2.3"
    by = {s["key"]: s for s in p["settings"]}
    assert by["lang"]["value"] == "pl" and by["lang"]["changed"] is True and by["lang"]["default"] == "en"
    assert by["lang"]["choices"] == [{"value": "en", "label": "English"}, {"value": "pl", "label": "Polish"}]
    assert by["times"]["whole"] is True and by["ratio"]["whole"] is False and (by["times"]["min"], by["times"]["max"]) == (1, 5)
    json.dumps(doc)


def test_the_command_reads_what_was_chosen(home):
    from click.testing import CliRunner
    from toyplugins.settings import plugin
    cmd = plugin.commands()[0]
    assert CliRunner().invoke(cmd).output == "hello world\n"
    plugin_api.set_plugin_setting("toyset", "times", 2)
    plugin_api.set_plugin_setting("toyset", "loud", True)
    assert CliRunner().invoke(cmd).output == "HELLO WORLD\nHELLO WORLD\n"
