# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""mll-proxy: a local proxy between an agent framework and its LLM API that measures what passes through (core). Standard library only; imports only `modellens.plugin_api` (core 0.45.0: `passive_record`).

`mll proxy run --upstream NAME|URL` listens on 127.0.0.1 only and forwards to that one upstream with the agent's own key
(mll never adds its key). It never changes a request or a reply. It keeps hashes and counts only (no prompt, reply,
argument, query or key) in `MODELLENS_HOME/plugins/proxy/proxy.sqlite`; `mll proxy sessions|report` read it."""
from __future__ import annotations

import datetime as _dt
import json
import re
import sys

import click

__version__ = "0.1.8"
PLUGIN_API = 2

SESSION_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")


def _session_value(ctx, param, value):
    if value is not None and not SESSION_RE.fullmatch(value):
        raise click.BadParameter("must match [a-z0-9][a-z0-9_-]{0,39}")
    return value


def proxy_group():
    @click.group("proxy")
    def proxy():
        """[mll-proxy] A local proxy between an agent and its LLM API that measures what passes through.

        Listens on 127.0.0.1 only and forwards the agent's requests unchanged to one upstream with the agent's own key and measures tokens, cache, timing, reply models,
        tool calls and loops. Keeps hashes and counts only."""

    @proxy.command("run", epilog=("\b\n"
        "Reads: known endpoints (NAME); the agent's requests\n"
        "Writes: $MODELLENS_HOME/plugins/proxy/proxy.sqlite (hashes and counts only, never prompts, "
        "replies or keys); with mll-cost also its ledger\n"
        "Network: listens on 127.0.0.1; forwards each request unchanged to the upstream with the agent's "
        "own key (mll adds none)\n"
        "Example: mll proxy run --upstream openai --port 8787"))
    @click.option("--upstream", required=True, metavar="NAME|URL",
                  help="a known endpoint name (mll endpoints) or the upstream base URL (https; http only on loopback)")
    @click.option("--style", type=click.Choice(["openai", "anthropic"]), default=None,
                  help="API style (default: the endpoint's; required for a URL)")
    @click.option("--port", type=click.IntRange(0, 65535), default=0, show_default=True,
                  help="port on 127.0.0.1 (0 = a free one); the address is always 127.0.0.1")
    @click.option("--session", default=None, callback=_session_value,
                  help="session name (default: p<UTC date>-<time>); a request's X-MLL-Session header overrides it")
    @click.option("--events", is_flag=True, hidden=True,
                  help="0.1.4 (for mll-gui): one stdout line `mll proxy: event <n> session <sid>` per recorded request")
    @click.option("--stop-on-stdin-eof", "stop_on_eof", is_flag=True, hidden=True,
                  help="0.1.4 (for mll-gui): stop as on Ctrl-C when stdin reaches end of file")
    @click.pass_obj
    def run(lens, upstream, style, port, session, events, stop_on_eof):
        """[mll-proxy] Run the proxy on 127.0.0.1 and forward to one upstream until Ctrl-C (exit 130).

        Give the printed base URL to the agent. Single-user machines only: any local process can send through it with its own key while it
        runs."""
        from modellens.plugin_api import in_shell
        if in_shell():
            raise click.UsageError("`proxy run` is not available inside the shell")
        from . import server, store
        if "://" in upstream:
            base, entry = upstream, None
            if style is None:
                raise click.UsageError("--style is required for a URL upstream (openai or anthropic)")
        else:
            try:
                base, entry = lens.resolve_endpoint_name(upstream, note=lambda s: click.echo(s, err=True))
            except Exception as exc:  # noqa: BLE001 — EndpointNameError (a usage error: exit 2)
                raise click.UsageError(str(exc)) from None
            style = style or entry.api_style
        try:
            up = server.upstream_for(base, style)
        except server.UpstreamError as exc:
            raise click.UsageError(str(exc)) from None
        sid = session or _dt.datetime.now(_dt.timezone.utc).strftime("p%Y%m%d-%H%M%S")
        try:
            st = store.Store()
        except Exception as exc:  # noqa: BLE001
            raise click.ClickException(f"the proxy store cannot be opened ({type(exc).__name__}: {exc})") from None
        try:
            code = server.run(up, st, sid, port, out=lambda s: (click.echo(s), sys.stdout.flush()),
                              err=lambda s: click.echo(s, err=True), events=sys.stdout if events else None,
                              stdin=sys.stdin.buffer if stop_on_eof else None)
        except server.UpstreamError as exc:
            raise click.ClickException(str(exc)) from None
        finally:
            st.close()
        raise SystemExit(code)

    @proxy.command("sessions", epilog=("\b\n"
        "Reads: $MODELLENS_HOME/plugins/proxy/proxy.sqlite\n"
        "Writes: nothing\n"
        "Network: none\n"
        "Example: mll proxy sessions --json"))
    @click.option("--json", "as_json", is_flag=True, help="one JSON document")
    def sessions(as_json):
        """[mll-proxy] List the recorded proxy sessions (sends no request; reads the store only)."""
        from . import store
        con = _open(store)
        rows = store.sessions(con) if con else []
        if con:
            con.close()
        if as_json:
            click.echo(json.dumps({"sessions": rows}, indent=2))
            return
        if not rows:
            click.echo("no proxy sessions recorded")
            return
        for r in rows:
            click.echo(f"{r['id']}  {r['style']:9}  {r['requests']:6} requests  {r['started_at']}  "
                       f"{r['ended_at'] or '(open)'}  {r['upstream']}")

    @proxy.command("report", epilog=("\b\n"
        "Reads: $MODELLENS_HOME/plugins/proxy/proxy.sqlite; with mll-cost its price table\n"
        "Writes: nothing\n"
        "Network: none\n"
        "Example: mll proxy report p20261201-101500"))
    @click.argument("session")
    @click.option("--json", "as_json", is_flag=True, help="one JSON document")
    @click.pass_obj
    def report_cmd(lens, session, as_json):
        """[mll-proxy] Show one session's numbers: requests, tokens, cache share, timing and tool calls.

        Also reply models, repeats, loop spans and cost (with mll-cost). Evidence, not a verdict."""
        from . import report, store
        if not SESSION_RE.fullmatch(session):
            raise click.UsageError("SESSION must match [a-z0-9][a-z0-9_-]{0,39}")
        con = _open(store)
        doc = report.build(con, session, report.cost_api(lens)) if con else None
        if con:
            con.close()
        if doc is None:
            raise click.ClickException(f"no proxy session {session} (see mll proxy sessions)")
        if as_json:
            click.echo(json.dumps(doc, indent=2))
            return
        for line in report.text(doc):
            click.echo(line)

    @proxy.command("remove", epilog=("\b\n"
        "Reads: $MODELLENS_HOME/plugins/proxy/proxy.sqlite\n"
        "Writes: deletes those sessions' rows from $MODELLENS_HOME/plugins/proxy/proxy.sqlite and "
        "compacts it (nothing with --dry-run)\n"
        "Network: none\n"
        "Example: mll proxy remove p20261201-101500 --dry-run"))
    @click.argument("session_ids", nargs=-1, metavar="[SESSION]...")
    @click.option("--all", "all_", is_flag=True, help="every recorded session (instead of naming them)")
    @click.option("--force", is_flag=True, help="also sessions with no end time (a proxy may still be writing them)")
    @click.option("--dry-run", is_flag=True, help="list what would go; remove nothing")
    @click.option("--yes", is_flag=True, help="no question (needed without a terminal and inside the shell)")
    @click.option("--json", "as_json", is_flag=True, help="one JSON document")
    def remove(session_ids, all_, force, dry_run, yes, as_json):
        """[mll-proxy] Remove recorded proxy sessions and their request and tool-call rows.

        Sends no request. Name the sessions or give --all; a session with no end time needs --force (stop its proxy first). The file is compacted
        afterwards. mll-cost's ledger rows stay (they carry no session). Exit 0 removed, 1 nothing removed, 2 usage."""
        from . import store
        if bool(session_ids) == all_:
            raise click.UsageError("name one or more sessions, or give --all (not both)")
        for sid in session_ids:
            if not SESSION_RE.fullmatch(sid):
                raise click.UsageError("SESSION must match [a-z0-9][a-z0-9_-]{0,39}")
        doc = {"dry_run": dry_run, "removed": [], "refused": [], "unknown": [], "stopped": None}
        err = lambda t: click.echo(t, err=True)            # noqa: E731
        code = 1
        try:
            code = _remove(store, list(dict.fromkeys(session_ids)), all_, force, dry_run, yes, as_json, doc, err)
        finally:
            if as_json:
                click.echo(json.dumps(doc, indent=2))
        raise SystemExit(code)

    return proxy


def _can_ask() -> bool:
    """A person can answer only when stdin and stderr are terminals and TERM is not dumb (as core `remove`)."""
    import os
    try:
        return sys.stdin.isatty() and sys.stderr.isatty() and os.environ.get("TERM") != "dumb"
    except (AttributeError, ValueError):
        return False


def _remove(store, names, all_, force, dry_run, yes, as_json, doc, err) -> int:
    from modellens.plugin_api import in_shell
    say = err if as_json else click.echo
    try:
        con = store.open_rw()
    except Exception as exc:  # noqa: BLE001
        err(f"Error: the proxy store cannot be opened ({type(exc).__name__}: {exc})")
        doc["stopped"] = "error"
        return 1
    if con is None:
        if all_:
            say("no proxy sessions recorded")
            return 0
        doc["unknown"], doc["stopped"] = names, "unknown"
        for sid in names:
            err(f"Error: no proxy session {sid}")
        err("nothing removed")
        return 1
    try:
        if all_:
            names = [r["id"] for r in store.sessions(con)]
            if not names:
                say("no proxy sessions recorded")
                return 0
        infos = [store.removal_info(con, sid) for sid in names]
        unknown = [sid for sid, i in zip(names, infos) if i is None]
        if unknown:
            doc["unknown"], doc["stopped"] = unknown, "unknown"
            for sid in unknown:
                err(f"Error: no proxy session {sid} (see mll proxy sessions)")
            err("nothing removed")
            return 1
        show = say if dry_run else err          # a real run's list goes with the question (stderr), as core remove
        for i in infos:
            show(f"{'would remove' if dry_run else 'remove'} {i['id']}  {i['requests']} requests  "
                f"{i['tool_calls']} tool calls  {i['started_at']}  {i['ended_at'] or '(open)'}")
        open_ = [i["id"] for i in infos if not i["ended_at"]]
        if open_ and not force:
            doc["refused"] = [{"id": sid, "reason": "no end time"} for sid in open_]
            doc["stopped"] = "refused"
            for sid in open_:
                err(f"refused: session {sid} has no end time: a proxy may still be writing it (stop it first, or --force)")
            err("dry run: remove would exit 1 (nothing would be removed)" if dry_run else "nothing removed")
            return 1
        if dry_run:
            doc["removed"] = infos
            say("dry run: nothing removed")
            return 0
        if not yes:
            if in_shell() or not _can_ask():
                doc["stopped"] = "no terminal"
                err("Error: proxy remove needs --yes " + ("inside the shell" if in_shell()
                                                         else "when there is no terminal to confirm on")
                    + "; nothing removed")
                return 1
            n = len(infos)
            try:
                ok = click.confirm(f"Remove {n} proxy session{'' if n == 1 else 's'}?", default=False, err=True)
            except (click.Abort, EOFError):
                ok = False
            if not ok:
                doc["stopped"] = "not confirmed"
                err("nothing removed")
                return 1
        try:
            gone = set(store.remove(con, names, force))
        except Exception as exc:  # noqa: BLE001 — sqlite busy/locked: rolled back
            doc["stopped"] = "error"
            err(f"Error: nothing removed ({type(exc).__name__}: {exc})")
            return 1
        compacted = store.compact(con)
        for i in infos:
            if i["id"] in gone:
                doc["removed"].append(i)
                say(f"removed {i['id']}")
            else:
                err(f"not removed {i['id']}: gone, or reopened by a running proxy meanwhile")
        if not compacted:
            err("warning: the store could not be compacted now (another mll proxy holds it); the rows are removed, but "
                "old copies may stay in the file until a later compaction")
        return 0 if doc["removed"] else 1
    finally:
        con.close()


def _open(store):
    try:
        return store.open_ro()
    except Exception as exc:  # noqa: BLE001
        raise click.ClickException(f"the proxy store cannot be read ({type(exc).__name__}: {exc})") from None


class ProxyState(dict):
    """0.1.4 (mll-gui 0.20.0): `lens.ext["proxy"]`, with `read_api` (read-only, as mll-cost's)."""

    def read_api(self):
        from . import read_api
        return read_api


class ProxyPlugin:
    name = "proxy"
    version = __version__
    api = PLUGIN_API

    def setup(self, lens):
        return ProxyState(ready=True)

    def commands(self):
        return [proxy_group()]


plugin = ProxyPlugin()
