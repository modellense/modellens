#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Run ModelLens's test suites: one pytest process per suite (core, then each plugin), never merged (v0.33.1).

    uv run python scripts/run_suites.py [SUITE ...] [--serial] [--jobs N] [--workers W] [--max-procs P]
                                        [--fail-fast] [--run-dir DIR] [--suite-timeout S]

Default (pytest-xdist importable): suites run concurrently (at most --jobs at once; core and mll-gui first, with
--workers xdist workers, `--dist loadfile`) in a normal stage `-m "not quiet"`, then every quiet test runs alone,
serially, nothing else running (`-m quiet`). Processes = sum over running suites (W + 1 for an xdist suite, else 1)
<= --max-procs. `--serial` (also the default without xdist) runs each suite unfiltered, one after another.

Each suite gets its own cwd, its own temporary MODELLENS_HOME (removed afterwards), MODELLENS_PLUGINS_STRICT=1 for a
plugin (MODELLENS_PLUGINS and MODELLENS_DB never passed on), MLL_GUI_REQUIRE_NODE=1 for mll-gui, `-p no:cacheprovider`,
a JUnit file and a log labelled with the suite. A suite passes only when every stage exits 0, its JUnit file parses
and lists exactly the IDs its own `--collect-only` (same -m) listed, `-m "not quiet"` and `-m quiet` partition the
unfiltered collection, its skips equal `tests/expected_skips.txt`, and no modellens.db{,-wal,-shm,-journal} in the
checkout root or plugins/* changed. A suite stage (one pytest process) running past --suite-timeout S seconds
(default 1800, 0 = off; v0.54.0) gets SIGTERM, then SIGKILL 10 s later, to its process group and is reported "timed out
after S s", a failure. Ctrl-C (or a failure with --fail-fast) stops every child process group
(SIGINT -> SIGTERM -> SIGKILL, bounded waits) and removes the temporary homes.

After a complete passing run the runner writes a record (fingerprint of the tree, index, environment, interpreter and
settings) under `git rev-parse --git-path mll-suites-record.json`; a release tool may reuse it only under the rules
in `reusable()`. Exit: 0 pass, 1 a suite failed, 2 usage or refused, 130 interrupted.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import queue
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = "core"
LONG = ("core", "mll-gui")                 # started first; the only suites that get xdist workers
XDIST_SUITES = LONG
# then the longest plugin suites (mll-stix about 75 s), the rest
START_ORDER = (*LONG, "mll-stix")
DB_NAMES = ("modellens.db", "modellens.db-wal", "modellens.db-shm", "modellens.db-journal")
EXPECTED_SKIPS = "tests/expected_skips.txt"
RECORD_NAME = "mll-suites-record.json"
RECORD_VERSION = 1
MAX_AGE = 24 * 3600
# Provisional defaults (11 cores / 36 GiB); measures and may change them.
DEFAULT_JOBS = 4
DEFAULT_WORKERS = 4
DEFAULT_MAX_PROCS = 11
STOP_DELAYS = (10.0, 5.0, 5.0)              # wait after SIGINT, after SIGTERM, after SIGKILL
DEFAULT_SUITE_TIMEOUT = 1800.0              # v0.54.0 S0: seconds per suite stage; 0 = off
KILL_DELAY = 10.0                           # v0.54.0 S0: wait after SIGTERM before SIGKILL on a timed-out stage
# M4c: environment names left out of the fingerprint (volatile per shell, never read by a test)
ENV_DENY = frozenset({"_", "PWD", "OLDPWD", "SHLVL", "MODELLENS_HOME", "TERM_SESSION_ID", "ITERM_SESSION_ID",
                      "SECURITYSESSIONID", "SSH_AUTH_SOCK", "SSH_AGENT_PID", "WINDOWID"})
SECRET_NAME = re.compile(r"(_API_KEY$|SECRET|TOKEN|PASSWORD|PASSWD)", re.I)


class Refused(Exception):
    """The runner will not run here (code identity, usage)."""


# ---------------------------------------------------------------------------------------------- suites and state
def all_suites(root: Path = ROOT) -> list[str]:
    plugins = root / "plugins"
    names = sorted(p.name for p in plugins.iterdir() if (p / "tests").is_dir()) if plugins.is_dir() else []
    return [CORE, *names]


def suite_dir(root: Path, name: str) -> Path:
    return root if name == CORE else root / "plugins" / name


def db_state(root: Path = ROOT) -> dict[str, tuple | None]:
    """The same watch as tests/mll_checkout_guard.py: path -> (size, mtime_ns, inode) or None."""
    out: dict[str, tuple | None] = {}
    plugins = root / "plugins"
    dirs = [root, *sorted(p for p in plugins.iterdir() if p.is_dir())] if plugins.is_dir() else [root]
    for d in dirs:
        for n in DB_NAMES:
            try:
                st = os.lstat(d / n)
            except FileNotFoundError:
                out[str(d / n)] = None
            else:
                out[str(d / n)] = (st.st_size, st.st_mtime_ns, st.st_ino)
    return out


def package_of(suite: str) -> str:
    return "modellens" if suite == CORE else suite.replace("-", "_")


def code_identity(root: Path, suites: list[str]) -> dict:
    """M3: the interpreter, its prefix and every package under test must live inside ROOT."""
    root = Path(os.path.realpath(root))
    # the venv's own python: its folder must be inside ROOT (the binary itself links to the base interpreter)
    exe = os.path.join(os.path.realpath(os.path.dirname(os.path.abspath(sys.executable))),
                       os.path.basename(sys.executable))
    ident = {"executable": exe, "executable_real": os.path.realpath(sys.executable),
             "prefix": os.path.realpath(sys.prefix), "version": sys.version, "packages": {}}
    bad = []
    for label, path in (("sys.executable", os.path.dirname(exe)), ("sys.prefix", ident["prefix"])):
        if not _inside(path, root):
            bad.append(f"{label} {path}")
    for s in suites:
        pkg = package_of(s)
        spec = importlib.util.find_spec(pkg)
        origin = os.path.realpath(spec.origin) if spec and spec.origin else None
        ident["packages"][pkg] = origin
        if origin is None or not _inside(origin, root):
            bad.append(f"{pkg} from {origin}")
    if bad:
        raise Refused(f"code under test is not this checkout's ({root}): " + "; ".join(bad)
                      + ". Give this checkout its own environment (in a clone: uv sync --offline with every extra)"
                      " and run it with that interpreter")
    return ident


def _inside(path: str, root: Path) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(root)
    except ValueError:
        return False
    return True


def xdist_available() -> bool:
    return importlib.util.find_spec("xdist") is not None


# ---------------------------------------------------------------------------------------------- collection and JUnit
# Collection output is forced to one node ID per line whatever a suite's addopts/ini say: the last
# --verbosity wins over any -q/-v in addopts, and -o resets a per-suite verbosity_test_cases.
COLLECT_ARGS = ["--collect-only", "--verbosity=-1", "-o", "verbosity_test_cases=auto"]
SUMMARY = re.compile(r"^(?:(\d+)/\d+|(\d+)|(no)) tests? collected\b", re.M)


def parse_summary(text: str) -> int | None:
    """The selected count from pytest's own summary line, or None when there is none."""
    found = SUMMARY.findall(text)
    if not found:
        return None
    sel, total, none = found[-1]
    return 0 if none else int(sel or total)


def parse_collect(text: str) -> list[str]:
    """Node IDs from `pytest --collect-only --verbosity=-1`: the lines before the first blank line."""
    ids = []
    for line in text.splitlines():
        if not line.strip():
            break
        if "::" in line:
            ids.append(line.rstrip("\n"))
    return ids


def mangle(nodeid: str) -> tuple[str, str]:
    """(classname, name) as pytest's junitxml writes them for a node ID."""
    from _pytest.junitxml import mangle_test_address
    names = mangle_test_address(nodeid)
    return ".".join(names[:-1]), names[-1]


def read_junit(path: Path) -> tuple[list[tuple[str, str]], list[tuple[str, str, str]]]:
    """(testcases as (classname, name), skips as (classname, name, message)); raises on a missing/malformed file."""
    tree = ET.parse(path)
    cases, skips = [], []
    for tc in tree.getroot().iter("testcase"):
        key = (tc.get("classname", ""), tc.get("name", ""))
        cases.append(key)
        for sk in tc.findall("skipped"):
            skips.append((*key, (sk.get("message") or "").strip()))
    return cases, skips


def read_expected_skips(sdir: Path) -> list[tuple[str, str]]:
    """M5: `node ID<TAB>reason` lines; `#` comments and blank lines ignored."""
    p = sdir / EXPECTED_SKIPS
    if not p.is_file():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        nodeid, _, reason = line.partition("\t")
        out.append((nodeid.strip(), reason.strip()))
    return out


# ---------------------------------------------------------------------------------------------- processes
@dataclass
class Task:
    suite: str
    kind: str                  # collect-all | collect-normal | collect-quiet | normal | quiet | all
    argv: list[str]
    cwd: Path
    env: dict
    log: Path
    junit: Path | None = None
    cost: int = 1
    proc: subprocess.Popen | None = None
    done: threading.Event = field(default_factory=threading.Event)
    code: int | None = None
    deadline: float | None = None      # v0.54.0: monotonic time past which the stage is stopped
    timed_out: bool = False


class Pool:
    """Children each in their own session (process group); one waiter thread per child reports to a queue, so the
    main thread blocks on the queue (interruptible) and never polls."""

    def __init__(self):
        self.running: list[Task] = []
        self.events: queue.Queue = queue.Queue()
        self.pgids: list[int] = []

    def start(self, t: Task) -> None:
        t.log.parent.mkdir(parents=True, exist_ok=True)
        with open(t.log, "wb") as fh:
            t.proc = subprocess.Popen(t.argv, cwd=t.cwd, env=t.env, stdin=subprocess.DEVNULL, stdout=fh,
                                      stderr=subprocess.STDOUT, start_new_session=True)
        self.pgids.append(t.proc.pid)
        self.running.append(t)
        threading.Thread(target=self._wait, args=(t,), daemon=True).start()

    def _wait(self, t: Task) -> None:
        t.code = t.proc.wait()
        t.done.set()
        self.events.put(t)

    def next_done(self, kill_delay: float = KILL_DELAY) -> Task:
        """The next finished task. Blocks on the queue only up to the nearest deadline (review m8); a task past
        its deadline gets SIGTERM, then SIGKILL after kill_delay, to its group, and is marked timed out (its waiter
        thread then reports it as finished)."""
        while True:
            deadlines = [t.deadline for t in self.running if t.deadline is not None and not t.timed_out]
            wait = None if not deadlines else max(0.0, min(deadlines) - time.monotonic())
            try:
                t = self.events.get(timeout=wait)
            except queue.Empty:
                now = time.monotonic()
                for late in [r for r in self.running if r.deadline is not None and not r.timed_out
                             and r.deadline <= now]:
                    self.time_out(late, kill_delay)
                continue
            self.running.remove(t)
            return t

    def time_out(self, t: Task, kill_delay: float = KILL_DELAY) -> None:
        t.timed_out = True
        _killpg(t.proc.pid, signal.SIGTERM)
        t.done.wait(kill_delay)
        _killpg(t.proc.pid, signal.SIGKILL)                  # the leader if still there, and any straggler

    def stop_all(self, delays=STOP_DELAYS) -> None:
        """SIGINT -> SIGTERM -> SIGKILL to every running child's process group, bounded waits on each waiter."""
        live = list(self.running)
        for sig, delay in zip((signal.SIGINT, signal.SIGTERM, signal.SIGKILL), delays):
            for t in live:
                if not t.done.is_set() or _group_alive(t.proc.pid):
                    _killpg(t.proc.pid, sig)
            deadline = time.monotonic() + delay
            for t in live:
                t.done.wait(max(0.0, deadline - time.monotonic()))
            if all(t.done.is_set() and not _group_alive(t.proc.pid) for t in live):
                break
        for t in live:                                       # stragglers in a reaped leader's group
            _killpg(t.proc.pid, signal.SIGKILL)
        self.running.clear()


def _killpg(pgid: int, sig) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ---------------------------------------------------------------------------------------------- the run
@dataclass
class Settings:
    suites: list[str]
    serial: bool = False
    jobs: int = DEFAULT_JOBS
    workers: int = DEFAULT_WORKERS
    max_procs: int = DEFAULT_MAX_PROCS
    fail_fast: bool = False
    suite_timeout: float = DEFAULT_SUITE_TIMEOUT      # v0.54.0; not in key(): it never changes what a pass means

    def key(self) -> dict:
        return {"suites": self.suites, "serial": self.serial, "jobs": self.jobs, "workers": self.workers,
                "max_procs": self.max_procs, "fail_fast": self.fail_fast}

    def workers_for(self, suite: str) -> int:
        return 0 if self.serial or suite not in XDIST_SUITES else self.workers

    def cost(self, suite: str) -> int:
        w = self.workers_for(suite)
        return w + 1 if w else 1


@dataclass
class SuiteResult:
    suite: str
    problems: list[str] = field(default_factory=list)
    collected: list[str] = field(default_factory=list)
    quiet: list[str] = field(default_factory=list)
    skips: list[tuple[str, str]] = field(default_factory=list)
    tests: int = 0
    seconds: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.problems


class Runner:
    def __init__(self, root: Path, settings: Settings, run_dir: Path, python: list[str] | None = None,
                 out=None, delays=STOP_DELAYS, kill_delay: float = KILL_DELAY):
        self.root = Path(root)
        self.s = settings
        self.run_dir = Path(run_dir)
        self.python = python or [sys.executable]
        self.out = out or sys.stdout
        self.delays = delays
        self.kill_delay = kill_delay
        self.pool = Pool()
        self.homes: list[str] = []
        self.results = {name: SuiteResult(name) for name in settings.suites}
        self.started: dict[str, float] = {}
        self.peak = 0                      # the most processes the budget counted at once (M6 test)

    def say(self, text: str) -> None:
        print(text, file=self.out, flush=True)

    # -- building tasks
    def env_for(self, suite: str) -> dict:
        home = tempfile.mkdtemp(prefix=f"mll-suite-{suite}-home-")
        self.homes.append(home)
        env = {**os.environ, "MODELLENS_HOME": home}
        env.pop("MODELLENS_DB", None)
        bindir = os.path.dirname(os.path.abspath(sys.executable))   # as `uv run` does: `python3`/`mll` = this env's
        if env.get("PATH", "").split(os.pathsep)[0] != bindir:
            env["PATH"] = os.pathsep.join([bindir, *[p for p in env.get("PATH", "").split(os.pathsep) if p]])
        if suite == CORE:
            env.pop("MODELLENS_PLUGINS_STRICT", None)
        else:
            env["MODELLENS_PLUGINS_STRICT"] = "1"
            env.pop("MODELLENS_PLUGINS", None)
        if suite == "mll-gui":
            env["MLL_GUI_REQUIRE_NODE"] = "1"
        return env

    def task(self, suite: str, kind: str) -> Task:
        base = [*self.python, "-m", "pytest", "-p", "no:cacheprovider"]
        mark = {"collect-normal": "not quiet", "collect-quiet": "quiet", "normal": "not quiet", "quiet": "quiet"}
        argv = list(base)
        if kind.startswith("collect"):
            argv += COLLECT_ARGS
        else:
            argv += ["-q", "-rs"]
        if kind in mark:
            argv += ["-m", mark[kind]]
        junit = None
        cost = 1
        if not kind.startswith("collect"):
            junit = self.run_dir / f"{suite}.{kind}.xml"
            argv += [f"--junitxml={junit}", "-o", "junit_family=xunit1"]
            w = self.s.workers_for(suite) if kind == "normal" else 0
            if w:
                argv += ["-n", str(w), "--dist", "loadfile"]
                cost = w + 1
        return Task(suite, kind, argv, suite_dir(self.root, suite), self.env_for(suite),
                    self.run_dir / f"{suite}.{kind}.log", junit, cost)

    # -- scheduling
    def run_tasks(self, tasks: list[Task], jobs: int, max_procs: int, on_done) -> bool:
        """Start tasks in order while the job count and the process budget allow; False when stopped (fail-fast)."""
        pending = list(tasks)
        while pending or self.pool.running:
            while pending:
                t = pending[0]
                used = sum(r.cost for r in self.pool.running)
                if len(self.pool.running) >= jobs or (self.pool.running and used + t.cost > max_procs):
                    break
                pending.pop(0)
                self.started[f"{t.suite}.{t.kind}"] = time.monotonic()
                if self.s.suite_timeout:
                    t.deadline = time.monotonic() + self.s.suite_timeout
                self.pool.start(t)
                self.peak = max(self.peak, sum(r.cost for r in self.pool.running))
            t = self.pool.next_done(self.kill_delay)
            keep_going = on_done(t)
            if not keep_going:
                self.pool.stop_all(self.delays)
                return False
        return True

    def check_db(self, before: dict, label: str) -> None:
        after = db_state(self.root)
        changed = [p for p in sorted(set(before) | set(after)) if before.get(p) != after.get(p)]
        if changed:
            running = ", ".join(sorted({t.suite for t in self.pool.running} | {label}))
            for name in {label} | {t.suite for t in self.pool.running}:
                if name in self.results:
                    self.results[name].problems.append(
                        f"a modellens.db in the checkout changed while {running} ran: " + ", ".join(changed))
            before.clear()
            before.update(after)

    def run(self) -> int:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        try:
            return self._run()
        except KeyboardInterrupt:
            self.say("interrupted: stopping every suite")
            self.pool.stop_all(self.delays)
            return 130
        finally:
            for h in self.homes:
                shutil.rmtree(h, ignore_errors=True)

    def order(self, names: list[str]) -> list[str]:
        return sorted(names, key=lambda n: START_ORDER.index(n) if n in START_ORDER else len(START_ORDER))

    def _run(self) -> int:
        s = self.s
        names = self.order(s.suites)
        for n in names:
            if not (suite_dir(self.root, n) / "tests").is_dir():
                self.results[n].problems.append(f"no test folder {suite_dir(self.root, n) / 'tests'}")
        names = [n for n in names if self.results[n].ok]
        jobs = 1 if s.serial else s.jobs
        budget = 1 if s.serial else s.max_procs
        db = db_state(self.root)
        collects: dict[tuple[str, str], list[str]] = {}

        def collected(t: Task) -> bool:
            text = t.log.read_text(errors="replace")
            ids = parse_collect(text)
            ok_empty = t.code == 5 and not ids
            r = self.results[t.suite]
            if t.timed_out:
                r.problems.append(f"{t.kind} {self.timed_out_text()} (log {t.log})")
                self.check_db(db, t.suite)
                return not s.fail_fast
            if t.code != 0 and not (ok_empty and t.kind != "collect-all"):
                r.problems.append(f"{t.kind} exited {t.code} (log {t.log})")
            elif t.kind == "collect-all" and not ids:
                r.problems.append(f"{t.kind} collected no test (log {t.log})")
            else:
                count = parse_summary(text)
                if count is None:
                    r.problems.append(f"{t.kind}: no collection summary from pytest (log {t.log})")
                elif count != len(ids):
                    r.problems.append(f"{t.kind}: read {len(ids)} ID(s) but pytest's summary says {count} "
                                      f"(log {t.log})")
            collects[(t.suite, t.kind)] = ids
            self.check_db(db, t.suite)
            return not (s.fail_fast and not self.results[t.suite].ok)

        self.say(f"collecting {len(names)} suite(s)...")
        ctasks = [self.task(n, k) for n in names for k in ("collect-all", "collect-normal", "collect-quiet")]
        if not self.run_tasks(ctasks, max(jobs, 1) if s.serial else max(budget, 1), budget, collected):
            return self.finish(stopped=True)
        for n in names:
            r = self.results[n]
            full = collects.get((n, "collect-all"), [])
            normal, quiet = collects.get((n, "collect-normal"), []), collects.get((n, "collect-quiet"), [])
            r.collected, r.quiet = full, quiet
            if len(set(full)) != len(full):
                r.problems.append("the collection lists an ID twice")
            if set(normal) & set(quiet):
                r.problems.append(f"{len(set(normal) & set(quiet))} ID(s) in both stages")
            if sorted(normal + quiet) != sorted(full):
                r.problems.append(f"stages do not partition the collection ({len(normal)} + {len(quiet)} != "
                                  f"{len(full)})")
        names = [n for n in names if self.results[n].ok]

        def finished(t: Task) -> bool:
            r = self.results[t.suite]
            r.seconds += time.monotonic() - self.started.get(f"{t.suite}.{t.kind}", time.monotonic())
            want = {"all": r.collected, "normal": [i for i in r.collected if i not in set(r.quiet)],
                    "quiet": r.quiet}[t.kind]
            if t.timed_out:
                r.problems.append(f"{t.kind} stage {self.timed_out_text()} (log {t.log})")
                self.check_db(db, t.suite)
                self.say(f"  {t.suite} {t.kind}: {self.timed_out_text()}")
                return not s.fail_fast
            if t.code != 0:
                r.problems.append(f"{t.kind} stage exited {t.code} (log {t.log})")
            try:
                cases, skips = read_junit(t.junit)
            except (OSError, ET.ParseError) as exc:
                r.problems.append(f"{t.kind} stage: JUnit file unreadable ({exc})")
            else:
                if sorted(cases) != sorted(mangle(i) for i in want):
                    r.problems.append(f"{t.kind} stage: JUnit lists {len(cases)} test(s), collection {len(want)}")
                r.tests += len(cases)
                r.skips += [(f"{c}::{nm}", msg) for c, nm, msg in skips]
            self.check_db(db, t.suite)
            self.say(f"  {t.suite} {t.kind}: exit {t.code}")
            return not (s.fail_fast and not r.ok)

        if s.serial:
            stages = [[self.task(n, "all") for n in names]]
        else:
            stages = [[self.task(n, "normal") for n in names if set(self.results[n].collected) - set(self.results[n].quiet)],
                      [self.task(n, "quiet") for n in names if self.results[n].quiet]]
        for i, tasks in enumerate(stages):
            if not tasks:
                continue
            quiet = not s.serial and i == 1
            self.say(("quiet stage (alone, serial): " if quiet else "running: ") + ", ".join(t.suite for t in tasks))
            ok = self.run_tasks(tasks, 1 if (quiet or s.serial) else jobs, 1 if (quiet or s.serial) else budget,
                                finished)
            if not ok:
                return self.finish(stopped=True)
        for n in names:
            self.check_skips(n)
        return self.finish()

    def timed_out_text(self) -> str:
        return f"timed out after {self.s.suite_timeout:g} s"

    def check_skips(self, n: str) -> None:
        r = self.results[n]
        expected = {(mangle(i), reason) for i, reason in read_expected_skips(suite_dir(self.root, n))}
        got = set()
        for key, msg in r.skips:
            c, _, nm = key.partition("::")
            got.add(((c, nm), _skip_reason(msg)))
        exp = {(k, _skip_reason(reason)) for k, reason in expected}
        if got != exp:
            extra = sorted(f"{k[0]}::{k[1]} ({why})" for k, why in got - exp)
            missing = sorted(f"{k[0]}::{k[1]} ({why})" for k, why in exp - got)
            r.problems.append("skips differ from " + EXPECTED_SKIPS + (f"; unexpected: {extra}" if extra else "")
                              + (f"; missing: {missing}" if missing else ""))

    def finish(self, stopped: bool = False) -> int:
        self.say("")
        for n in self.s.suites:
            r = self.results[n]
            skips = f", {len(r.skips)} skipped" if r.skips else ""
            state = "PASS" if r.ok and not stopped else ("FAIL" if r.problems else "NOT RUN")
            self.say(f"{state} {n}: {r.tests} tests{skips}, {r.seconds:.0f} s")
            for k, msg in r.skips:
                self.say(f"    skipped {k}: {msg}")
            for p in r.problems:
                self.say(f"    {p}")
        self.say(f"logs: {self.run_dir}")
        if stopped:
            return 1
        return 0 if all(self.results[n].ok for n in self.s.suites) else 1


def _skip_reason(msg: str) -> str:
    """JUnit writes a skipif reason as-is; drop pytest's 'Skipped: ' prefix for a pytest.skip() call."""
    return msg[len("Skipped: "):] if msg.startswith("Skipped: ") else msg


# ---------------------------------------------------------------------------------------------- fingerprint and record
def _git(root: Path, *args: str, binary: bool = False):
    r = subprocess.run(["git", *args], cwd=root, capture_output=True, check=True)
    return r.stdout if binary else r.stdout.decode().strip()


def record_path(root: Path = ROOT) -> Path:
    p = Path(_git(root, "rev-parse", "--git-path", RECORD_NAME))
    return p if p.is_absolute() else root / p


def _file_entry(root: Path, rel: str) -> list:
    p = root / rel
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return [rel, "missing"]
    if stat.S_ISLNK(st.st_mode):
        return [rel, oct(st.st_mode), "link:" + os.readlink(p)]
    if stat.S_ISDIR(st.st_mode):                              # a submodule or a directory in place of a file
        return [rel, oct(st.st_mode), "dir"]
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return [rel, oct(st.st_mode), h.hexdigest()]


def _secret_value(name: str, value: str) -> bool:
    if SECRET_NAME.search(name):
        return True
    try:
        sys.path.insert(0, str(ROOT))
        from modellens.secrets import scrub
    except Exception:                                         # noqa: BLE001 - no scrubber: treat names only
        return False
    finally:
        if sys.path and sys.path[0] == str(ROOT):
            sys.path.pop(0)
    return scrub(value) != value


def _tokcheck_listing() -> str:
    d = Path(os.environ.get("MODELLENS_TOKCHECK_DIR") or Path.home() / ".cache" / "mll-tokcheck")
    h = hashlib.sha256(str(d).encode())
    if d.is_dir():
        for p in sorted(d.rglob("*")):
            try:
                st = os.lstat(p)
            except OSError:
                continue
            h.update(f"{p.relative_to(d)}\0{st.st_size}\0{st.st_mtime_ns}\0{stat.S_IFMT(st.st_mode)}\n".encode())
    return h.hexdigest()


def _node() -> list:
    exe = shutil.which("node")
    if not exe:
        return [None, None]
    try:
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        v = None
    return [os.path.realpath(exe), v]


def fingerprint(root: Path, settings: Settings, release_args, ident: dict) -> dict:
    """M4: every input that can change a result. Returns {"sha256": ..., "parts": {...}} (parts are digests)."""
    tracked = [x for x in _git(root, "ls-files", "-z", binary=True).decode().split("\0") if x]
    others = [x for x in _git(root, "ls-files", "-z", "--others", "--exclude-standard", binary=True).decode()
              .split("\0") if x]
    files = sorted(set(tracked) | set(others) | ({"uv.lock"} if (root / "uv.lock").exists() else set()))
    tree = [_file_entry(root, f) for f in files]
    dists = sorted(
        [d.metadata["Name"] or "", d.version or "", d.read_text("direct_url.json") or ""]
        for d in importlib.metadata.distributions())
    env = {}
    for k, v in sorted(os.environ.items()):
        if k in ENV_DENY:
            continue
        env[k] = "<present>" if _secret_value(k, v) else v
    parts = {
        "tree": tree,
        "index": _git(root, "write-tree"),
        "head": _git(root, "rev-parse", "HEAD"),
        "distributions": dists,
        "identity": ident,
        "node": _node(),
        "tokcheck": _tokcheck_listing(),
        "env": env,
        "settings": settings.key(),
        "release_args": release_args,
    }
    digests = {k: hashlib.sha256(json.dumps(v, sort_keys=True).encode()).hexdigest() for k, v in parts.items()}
    total = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    return {"sha256": total, "parts": digests}


def write_record(root: Path, record: dict) -> Path:
    """M4d: atomic, 0600, under the git dir (never committed)."""
    path = record_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".mll-suites-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(record, fh, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


def reusable(root: Path, settings: Settings, release_args, allowed_staged=(), now: float | None = None,
             identity=None) -> tuple[bool, str]:
    """O2: (True, why) only for a complete passing record of a --dry-run with the same arguments, <= 24 h old, whose
    fingerprint equals the current one, with the index equal to HEAD (apart from the release tool's own files) and the code
    under test inside ROOT."""
    now = time.time() if now is None else now
    try:
        path = record_path(root)
        rec = json.loads(path.read_text())
    except FileNotFoundError:
        return False, "no record of a passing dry run"
    except (OSError, ValueError) as exc:
        return False, f"the record is unreadable ({exc})"
    if not isinstance(rec, dict) or rec.get("version") != RECORD_VERSION:
        return False, "the record is malformed"
    if not (rec.get("complete") is True and rec.get("passed") is True):
        return False, "the record is not of a complete passing run"
    if rec.get("dry_run") is not True:
        return False, "the record is not of a release --dry-run"
    if rec.get("release_args") != release_args:
        return False, "the record's release arguments differ"
    if rec.get("suites") != settings.suites:
        return False, "the record's suites differ"
    t = rec.get("finished_at")
    if not isinstance(t, (int, float)) or not (0 <= now - t <= MAX_AGE):
        return False, "the record is older than 24 h (or from the future)"
    staged = [x for x in _git(root, "diff", "--cached", "--name-only", "-z", "HEAD", binary=True).decode().split("\0")
              if x]
    if set(staged) - set(allowed_staged):
        return False, "the index differs from HEAD: " + ", ".join(sorted(set(staged) - set(allowed_staged)))
    try:
        ident = (identity or code_identity)(root, settings.suites)
    except Refused as exc:
        return False, str(exc)
    fp = fingerprint(root, settings, release_args, ident)
    if fp["sha256"] != rec.get("fingerprint"):
        changed = sorted(k for k, v in fp["parts"].items() if (rec.get("parts") or {}).get(k) != v)
        return False, "the fingerprint differs (" + ", ".join(changed or ["unknown"]) + ")"
    return True, f"reusing the passing dry run recorded at {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t))}"


def run_and_record(root: Path, settings: Settings, run_dir: Path, *, release_args=None, dry_run: bool = False,
                   out=None, identity=None, python=None) -> int:
    """Run the suites (code identity checked first); after a complete pass, write the record if the fingerprint
    taken before the run equals the one taken after it (M4a)."""
    out = out or sys.stdout
    try:
        ident = (identity or code_identity)(root, settings.suites)
    except Refused as exc:
        print(f"run_suites: refused: {exc}", file=out)
        return 2
    before = fingerprint(root, settings, release_args, ident)
    runner = Runner(root, settings, run_dir, out=out, python=python)
    code = runner.run()
    if code == 0:
        after = fingerprint(root, settings, release_args, ident)
        if after["sha256"] != before["sha256"]:
            changed = sorted(k for k in after["parts"] if after["parts"][k] != before["parts"].get(k))
            print("run_suites: inputs changed during the run (" + ", ".join(changed) + "): no record written",
                  file=out)
        else:
            write_record(root, {"version": RECORD_VERSION, "complete": True, "passed": True, "dry_run": dry_run,
                                "release_args": release_args, "suites": settings.suites,
                                "fingerprint": after["sha256"], "parts": after["parts"],
                                "finished_at": time.time(), "settings": settings.key(),
                                "tests": {n: runner.results[n].tests for n in settings.suites}})
    elif code != 0:
        try:
            record_path(root).unlink(missing_ok=True)       # a failed run never leaves an older pass behind
        except (OSError, subprocess.CalledProcessError):
            pass
    return code


def settings_from(a) -> Settings:
    serial = a.serial or not xdist_available()
    return Settings(suites=a.suites, serial=serial, jobs=a.jobs, workers=a.workers, max_procs=a.max_procs,
                    fail_fast=a.fail_fast, suite_timeout=getattr(a, "suite_timeout", DEFAULT_SUITE_TIMEOUT))


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="run_suites.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("suites", nargs="*", help="suite names (core, mll-gui, ...); default all")
    ap.add_argument("--serial", action="store_true", help="one suite at a time, unfiltered, no xdist")
    ap.add_argument("--jobs", type=int, default=DEFAULT_JOBS, help=f"suites at once (default {DEFAULT_JOBS})")
    ap.add_argument("--workers", type=int, default=DEFAULT_WORKERS,
                    help=f"xdist workers for core and mll-gui (default {DEFAULT_WORKERS}; 0 = none)")
    ap.add_argument("--max-procs", type=int, default=DEFAULT_MAX_PROCS,
                    help=f"process budget: sum of (W+1 per xdist suite, else 1) (default {DEFAULT_MAX_PROCS})")
    ap.add_argument("--fail-fast", action="store_true", help="stop every suite at the first failure")
    ap.add_argument("--run-dir", help="logs and JUnit files (default: a new temporary folder)")
    ap.add_argument("--suite-timeout", type=float, default=DEFAULT_SUITE_TIMEOUT, metavar="S",
                    help=f"seconds per suite stage before it is stopped and failed (default {DEFAULT_SUITE_TIMEOUT:g};"
                         " 0 = off)")
    return ap


def validate(a, root: Path) -> None:
    known = all_suites(root)
    a.suites = a.suites or known
    unknown = [n for n in a.suites if n not in known]
    if unknown:
        raise Refused(f"unknown suite(s) {', '.join(unknown)} (known: {', '.join(known)})")
    if len(set(a.suites)) != len(a.suites):
        raise Refused("a suite is named twice")
    a.suites = [n for n in known if n in a.suites]        # canonical order
    if a.jobs < 1 or a.workers < 0 or a.max_procs < 1:
        raise Refused("--jobs and --max-procs must be >= 1, --workers >= 0")
    st = getattr(a, "suite_timeout", DEFAULT_SUITE_TIMEOUT)
    if not (st == st and 0 <= st < float("inf")):
        raise Refused("--suite-timeout must be a number of seconds >= 0 (0 = off)")
    s = settings_from(a)
    worst = max((s.cost(n) for n in a.suites), default=1)
    if worst > a.max_procs:
        raise Refused(f"--max-procs {a.max_procs} is below one xdist suite's need ({worst} = workers + 1)")


def main(argv=None, root: Path = ROOT, *, release_args=None, dry_run: bool = False) -> int:
    a = build_parser().parse_args(argv)
    try:
        validate(a, root)
    except Refused as exc:
        print(f"run_suites: {exc}", file=sys.stderr)
        return 2
    s = settings_from(a)
    if s.serial and not a.serial:
        print("run_suites: pytest-xdist is not installed: running serially")
    run_dir = Path(a.run_dir) if a.run_dir else Path(tempfile.mkdtemp(prefix="mll-suites-"))
    signal.signal(signal.SIGTERM, signal.default_int_handler)   # a SIGTERM stops the children like Ctrl-C
    return run_and_record(root, s, run_dir, release_args=release_args, dry_run=dry_run)


if __name__ == "__main__":
    sys.exit(main())
