# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.8.0 contracts between the core and plugins (review #5, #14)."""
import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import modellens
from modellens import plugin_api

CORE = Path(modellens.__file__).parent
HEAVY = {"torch", "transformers", "peft", "bitsandbytes", "safetensors", "optimum", "gptqmodel", "awq",
         "datasets", "accelerate", "mll_modify", "mll_cost", "mll_packs"}   # 0.19.0: + the plugin packages
# (file, enclosing function) pairs allowed to import a heavy library: they run in the worker process only
ALLOWED_HEAVY = {("workers.py", "hf_generate")}

PLUGIN_API_V1 = ["PLUGIN_API", "deps", "forensics", "paths", "procs", "quantformat", "refine", "tensorio",
                 "train_data", "endpoint", "files", "evaluators", "runner", "scoring", "suites", "Cancelled",
                 "Context", "run_streaming", "run_worker", "rebuild", "Evidence", "ModelProfile", "Target",
                 "ModelLens", "NotFound", "redact", "Store", "require_ext"]


def _imports(tree):
    """(top-level module, enclosing function or None, line) for every absolute import, function bodies included."""
    out = []

    def visit(node, fn):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(child, fn or child.name)
                continue
            if isinstance(child, ast.Import):
                out.extend((a.name.split(".")[0], fn, child.lineno) for a in child.names)
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                out.append((child.module.split(".")[0], fn, child.lineno))
            visit(child, fn)
    visit(tree, None)
    return out


def test_core_never_imports_the_plugin_or_heavy_libraries():
    bad = []
    for f in sorted(CORE.rglob("*.py")):
        rel = f.relative_to(CORE).as_posix()
        for mod, fn, line in _imports(ast.parse(f.read_text())):
            if mod in HEAVY and (rel, fn) not in ALLOWED_HEAVY:
                bad.append(f"{rel}:{line} imports {mod} (in {fn or 'module scope'})")
    assert not bad, "\n".join(bad)


BLOCKER = r'''
import sys, importlib.abc
class Block(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name.split(".")[0] in {"torch", "transformers", "peft", "bitsandbytes", "mll_modify", "mll_cost",
                                     "mll_packs", "mll_gui", "mll_canary", "mll_proxy"}:
            # 0.18.0: + mll_cost; 0.19.0: + mll_packs; 0.23.0: + mll_gui; 0.28.0: + mll_canary; 0.45.0: + mll_proxy
            raise ImportError(f"blocked: {name}")
        return None
sys.meta_path.insert(0, Block())
'''


def test_core_runs_with_torch_transformers_and_the_plugin_blocked(tmp_path):
    from modellens.testing import make_hf_folder
    d = make_hf_folder(tmp_path / "m")
    script = BLOCKER + f'''
from click.testing import CliRunner
from modellens.cli import main
r = CliRunner().invoke(main, ["--help"])
assert r.exit_code == 0, r.output
cmds = sorted(main.commands)
r2 = CliRunner().invoke(main, ["--db", {str(tmp_path / "t.db")!r}, "scan", {str(d)!r}])
assert r2.exit_code == 0, r2.output
r3 = CliRunner().invoke(main, ["--db", {str(tmp_path / "t.db")!r}, "modify", "x", "quantize"])
print(json.dumps({{"cmds": cmds, "scan": r2.output, "modify": r3.output, "loaded": sorted(sys.modules)}}))
'''
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_PLUGINS")}  # entry points on
    r = subprocess.run([sys.executable, "-c", "import json\n" + script], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["cmds"] == ["alerts", "chat", "check-data", "diff", "doctor", "drift", "endpoints", "evaluate",
                           "free", "import", "inspect", "key", "keys", "list", "notify", "probe", "prompts", "provider",
                           "refdata", "refine", "remove", "route", "scan", "serve",
                           "shell", "show", "triage", "watchlist"]   # 0.9.0 shell, 0.37.0 watchlist, 0.53.0 alerts/notify,
    # 0.17.0 drift, 0.21.0 endpoints, 0.22.0 remove, 0.27.0 provider and route, 0.30.0 triage, 0.33.0 free,
    # 0.31.0 refdata
    assert "llama" in out["scan"]
    assert "mll-modify plugin" in out["modify"]
    assert not {m for m in out["loaded"] if m.split(".")[0] in {"torch", "transformers", "mll_modify"}}


PLUGIN_API_V2_ADDED = ["SUPPORTED_APIS", "RequestPlan", "PlannedStage", "RequestRecord", "Veto", "guard", "mll_home",
                       "request_scope",   # v0.18.0: an addition (PLUGIN_API stays 2)
                       # v0.19.0: additions, PLUGIN_API stays 2
                       "data_dir", "PluginDataError", "signature_families",
                       # v0.23.0: additions, PLUGIN_API stays 2
                       "PlanOnly", "plan_only", "stop_if_plan_only", "command_tree", "in_shell", "scrub",
                       # v0.24.0: the exporter hook, additions, PLUGIN_API stays 2
                       "Exporter", "ExportContext",
                       # v0.25.0: the core version, PLUGIN_API stays 2
                       "core_version",
                       # v0.28.0: additions, PLUGIN_API stays 2
                       "routing", "cap_request_option", "add_exposure",
                       # v0.30.1: read-only pick-list values, PLUGIN_API stays 2
                       "known_values",
                       # v0.31.0: reference data sources, additions, PLUGIN_API stays 2
                       "RefSource", "RefRows",
                       # v0.35.1 (review M2): the read-only free providers list, PLUGIN_API stays 2
                       "free_providers",
                       # v0.38.0: the watchlist inputs' stat stamp, PLUGIN_API stays 2
                       "watchlist_stamp",
                       "watchlist_rules", "watchlist_items", "special_context",   # v0.40.0 (read-only, for mll-gui)
                       # v0.41.1: the media sniffer and limits, read-only, PLUGIN_API stays 2
                       "media_sniff", "MEDIA_MAX_FILE", "MEDIA_MAX_ATTACH", "MEDIA_KINDS",
                       "host_details", "host_stamp", "HOST_REGION_NOTE",   # v0.42.1
                       "host_details_status",   # v0.46.1
                       "endpoint_stats_status",   # v0.47.0
                       "KEYLESS_AUTH_NOT_LEARNED",   # v0.47.1
                       "prompt_set_names",   # v0.44.0
                       "endpoint_kind",   # v0.44.2
                       "passive_record", "usage_fields", "key_alias",   # v0.45.0
                       "profile_verdicts",   # v0.50.0 (review m2)
                       "profile_inputs", "special_categories", "endpoint_saved_counts", "location_key",     # v0.54.0
                       "host_groups",        # v0.66.0
                       # v0.67.0: a plugin's declared settings, PLUGIN_API stays 2
                       "Setting", "SettingError", "plugin_settings", "plugin_settings_doc", "set_plugin_setting",
                       "reset_plugin_setting",
                       # v0.68.0: the one key rule for plugin commands, PLUGIN_API stays 2
                       "stored_key", "key_scope", "withheld_key_note"]


def test_plugin_api_surface_is_stable():
    """Removing or renaming any of these needs PLUGIN_API raised (and this list updated). v0.16.0: version 2 adds names
    only, so every v1 name is still there and api-1 plugins still load."""
    assert plugin_api.PLUGIN_API == 2 and plugin_api.SUPPORTED_APIS == (1, 2)
    assert sorted(plugin_api.__all__) == sorted(PLUGIN_API_V1 + PLUGIN_API_V2_ADDED)
    for name in PLUGIN_API_V1 + PLUGIN_API_V2_ADDED:
        assert getattr(plugin_api, name) is not None, name
    for m in ("upsert", "attach_forensics", "lineage_datasets", "get", "diff", "evaluator_for", "store", "jobs",
              "output_dir", "path_guard", "ext"):
        assert hasattr(plugin_api.ModelLens, m) or m in ("store", "jobs", "output_dir", "path_guard", "ext"), m
    for m in ("ensure_schema", "execute", "get_job", "create_job", "list"):
        assert callable(getattr(plugin_api.Store, m)), m


# Parameter names of the plugin_api callables mll-modify relies on (review m10). Changing one breaks plugins:
# raise PLUGIN_API and update this snapshot in the same change.
SIGNATURES_V1 = {
    'run_worker': ['task', 'config', 'ctx', 'timeout', 'module'],
    'run_streaming': ['cmd', 'ctx', 'parse', 'cwd', 'env', 'timeout'],
    'require_ext': ['lens', 'name'],
    'rebuild': ['profile'],
    'redact': ['params'],
    'Context.__init__': ['self', 'progress', 'log', 'cancelled', 'lens'],
    'Context.progress': ['self', 'fraction', 'message'],
    'Context.add_progress_listener': ['self', 'fn'],
    'Context.log': ['self', 'message'],
    'Context.check': ['self'],
    'Store.ensure_schema': ['self', 'ddl'],
    'Store.execute': ['self', 'sql', 'params'],
    'Store.get': ['self', 'pid'],
    'Store.save': ['self', 'p', 'expect_updated_at'],     # v0.44.3 (H1): keyword-only, defaulted (additive)
    'Store.list': ['self', 'family'],
    'Store.create_job': ['self', 'profile_id', 'modifier', 'params', 'status', 'result'],
    'Store.get_job': ['self', 'jid', 'with_log'],
    'ModelLens.get': ['self', 'pid'],
    'ModelLens.upsert': ['self', 'target', 'evidence'],
    'ModelLens.attach_forensics': ['self', 'prof_b', 'compared_to', 's'],
    'ModelLens.lineage_datasets': ['self', 'p'],
    'ModelLens.diff': ['self', 'a', 'b', 'parent', 'attach'],
    'ModelLens.evaluator_for': ['self', 'p', 'transport'],
    # v0.16.0, plugin_api 2
    'guard': ['plan'],
    'request_scope': ['command_name', 'base_url', 'provider', 'model', 'api_key', 'stages', 'more',
                      'profiles'],     # v0.23.0: profiles, keyword-only with a default
    'mll_home': [],
    'Veto.__init__': ['self', 'args', 'kwargs'],
    'PlannedStage.__init__': ['self', 'name', 'requests_min', 'requests_max', 'prompts', 'max_output_tokens', 'n',
                              'media'],                               # v0.39.0: an addition with a default (C11)
    'RequestPlan.__init__': ['self', 'command', 'provider', 'model', 'host_class', 'key_alias', 'stages', 'options',
                             'confirm', 'part', 'listed_price',      # v0.21.0: an addition with a default
                             'plan_only'],                            # v0.23.0: an addition with a default
    'RequestRecord.__init__': ['self', 'command', 'provider', 'model', 'key_alias', 'method', 'path', 'status', 'outcome',
                               'input_tokens', 'output_tokens', 'cache_read_tokens', 'cache_write_tokens', 'max_tokens',
                               'n', 'error', 'host_class'],          # v0.45.0: an addition with a default
    'ModelLens.add_evidence': ['self', 'pid', 'evidence', 'plugin', 'replace'],   # 0.19.0: + replace (keyword, M1)
    # v0.19.0
    'data_dir': ['name', 'create'],   # create: keyword
    'signature_families': [],
    # v0.23.0
    'plan_only': [],
    'stop_if_plan_only': ['command'],
    'command_tree': [],
    'in_shell': [],
    'scrub': ['text', 'keys'],
    'PlanOnly.__init__': ['self', 'record'],
}


def test_plugin_api_signatures_are_stable():
    import inspect

    def obj(name):
        o = plugin_api
        for part in name.split("."):
            o = getattr(o, part)
        return o
    got = {n: list(inspect.signature(obj(n)).parameters) for n in SIGNATURES_V1}
    assert got == SIGNATURES_V1
