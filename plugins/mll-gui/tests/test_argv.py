# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""§4.4 option injection + revision M3: argv is built only from known params of the command; options as one
`--opt=value` item, positionals last after `--`; NUL/CR/LF, length and count refused; choices and numbers checked;
flow-owned flags never from the client; hand-typed ID prefixes replaced by full IDs (M4)."""
import shlex
import sys

import pytest


@pytest.fixture(scope="module")
def tree():
    import gfix
    return gfix.real_tree()


def cmd(tree, *path):
    from mll_gui import introspect
    c = introspect.find(tree, list(path))
    assert c is not None, path
    return c


def build(tree, path, values, resolve=None):
    from mll_gui import argv
    return argv.build(cmd(tree, *path), values, resolve_id=resolve)


def test_options_are_single_items_and_positionals_after_separator(tree):
    b = build(tree, ["probe"], {"base_url": "https://h/v1", "model": "--yes", "style": "openai",
                                "intensity": "3"})
    args = b.args()
    assert args[0] == "probe"
    assert "--model=--yes" in args and "--style=openai" in args and "--intensity=3" in args
    assert args[-2:] == ["--", "https://h/v1"]
    assert args.index("--") > max(i for i, a in enumerate(args) if a.startswith("--") and a != "--")


def test_positional_that_looks_like_an_option_stays_positional(tree):
    b = build(tree, ["show"], {"pid": "--db=/etc/passwd"})
    assert b.args() == ["show", "--", "--db=/etc/passwd"]


def test_extra_flow_flags_go_before_separator(tree):
    b = build(tree, ["drift"], {"pid": "abcdef012345", "as_json": True})
    assert b.args(extra=["--plan-only"]) == ["drift", "--json", "--plan-only", "--", "abcdef012345"]


def test_group_path_and_full_argv(tree):
    from mll_gui import argv
    b = build(tree, ["free", "list"], {"source": "tiers"})
    assert b.args()[:2] == ["free", "list"]
    full = argv.full(b.args())
    assert full[:3] == [sys.executable, "-c", "from modellens.cli import main; main(prog_name='mll')"]
    assert argv.cmdline(b.args()) == "mll " + shlex.join(b.args())


def test_multiple_and_nargs(tree):
    b = build(tree, ["refine"], {"pid": "abcdef012345", "sets": ["x=1", "y=2"]})
    assert b.args().count("--set=x=1") == 1 and "--set=y=2" in b.args()
    from mll_gui import argv
    rm = argv.build(cmd(tree, "remove"), {"model_ids": ["aaaa11112222", "bbbb11112222"]}, owned_ok=True)
    assert rm.args()[-3:] == ["--", "aaaa11112222", "bbbb11112222"]


def test_blank_values_are_absent(tree):
    b = build(tree, ["probe"], {"base_url": "https://h/v1", "model": "", "style": None, "no_key": False})
    assert b.args() == ["probe", "--", "https://h/v1"]


@pytest.mark.parametrize("bad", ["a\x00b", "a\nb", "a\rb", "x" * 4097])
def test_bad_values_refused(tree, bad):
    from mll_gui import argv
    with pytest.raises(argv.ArgvError) as e:
        build(tree, ["probe"], {"base_url": "https://h/v1", "model": bad})
    assert e.value.status == 400
    with pytest.raises(argv.ArgvError):
        build(tree, ["refine"], {"pid": "abcdef012345", "sets": ["ok", bad]})
    with pytest.raises(argv.ArgvError):
        build(tree, ["show"], {"pid": bad})


def test_value_count_limit(tree):
    from mll_gui import argv
    build(tree, ["refine"], {"pid": "abcdef012345", "sets": [f"k{i}=v" for i in range(63)]})
    with pytest.raises(argv.ArgvError):
        build(tree, ["refine"], {"pid": "abcdef012345", "sets": [f"k{i}=v" for i in range(64)]})


def test_length_limit_exact(tree):
    build(tree, ["probe"], {"base_url": "https://h/v1", "model": "x" * 4096})


def test_choices_and_numbers(tree):
    from mll_gui import argv
    for values in ({"style": "bogus"}, {"auth_header": "basic"}, {"intensity": "ten"}, {"intensity": "10"},
                   {"intensity": "-1"}, {"intensity": "1.5"}, {"intensity": True}, {"no_key": "yes"},
                   {"model": ["a"]}, {"model": {"a": 1}}):
        with pytest.raises(argv.ArgvError):
            build(tree, ["probe"], {"base_url": "https://h/v1", **values})
    with pytest.raises(argv.ArgvError):
        build(tree, ["evaluate"], {"target": "abcdef012345", "temperature": "nan-ish"})
    b = build(tree, ["evaluate"], {"target": "abcdef012345", "temperature": "0.5"})     # refine has no float since 2026-11-29
    assert "--temperature=0.5" in b.args()
    b = build(tree, ["probe"], {"base_url": "https://h/v1", "intensity": 9})
    assert "--intensity=9" in b.args()


def test_float_refuses_non_finite(tree):
    from mll_gui import argv
    for v in ("nan", "inf", "-inf", "1e999"):
        with pytest.raises(argv.ArgvError):
            build(tree, ["evaluate"], {"target": "abcdef012345", "temperature": v})


def test_unknown_param_refused(tree):
    from mll_gui import argv
    with pytest.raises(argv.ArgvError) as e:
        build(tree, ["probe"], {"base_url": "https://h/v1", "db": "/tmp/x"})
    assert "db" in str(e.value)


@pytest.mark.parametrize("path,name", [(["remove"], "yes"), (["remove"], "force"), (["remove"], "dry_run"),
                                       (["probe"], "plan_only"), (["probe"], "plan_json"), (["evaluate"], "plan_json")])
def test_flow_owned_flags_refused(tree, path, name):
    from mll_gui import argv
    with pytest.raises(argv.ArgvError) as e:
        argv.build(cmd(tree, *path), {name: True})
    assert e.value.status == 400 and "flow" in str(e.value)


def test_drift_own_json_is_an_ordinary_field(tree):
    b = build(tree, ["drift"], {"pid": "abcdef012345", "as_json": True})
    assert "--json" in b.args()


def test_values_must_be_an_object(tree):
    from mll_gui import argv
    with pytest.raises(argv.ArgvError):
        argv.build(cmd(tree, "probe"), ["https://h"])


def test_prefix_resolution_called_for_model_id_params(tree):
    seen = []

    def resolve(value, metavar):
        seen.append((value, metavar))
        return "abcdef012345" if value == "abcd" else value
    b = build(tree, ["show"], {"pid": "abcd"}, resolve)
    assert b.args()[-1] == "abcdef012345"
    b = build(tree, ["diff"], {"a": "abcd", "b": "abcd"}, resolve)
    assert b.args()[-2:] == ["abcdef012345", "abcdef012345"]
    b = build(tree, ["probe"], {"base_url": "abcd"}, resolve)
    assert b.args()[-1] == "abcd"                       # URL|NAME is not a MODEL_ID
    assert ("abcd", "URL|NAME") not in seen
