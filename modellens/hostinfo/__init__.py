# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""Host details for endpoints (v0.42.0, plan): DNS through the system resolver, RDAP
registration of each public address and of the domain, the registry (RDAP) country, kept in hostinfo.sqlite.

One choke point for DNS (`resolve`, review B1): it refuses under plan-only (`PlanOnlyBreach`) and local-only
(`LocalOnlyBreach`) before any lookup, bounds the system call (DNS_TIMEOUT, a worker thread joined once) and is the only
place `getaddrinfo` is called. Every bootstrap and RDAP GET goes through rdap.Client (ChatClient._http, keyless).
`MODELLENS_RESOLVER_OVERRIDE` (tests and trials only) is a JSON object {host: [addresses]}: while it is set the system
resolver is never called (a host it does not name fails) and the documentation ranges count as public addresses, so
fixtures never name a real address. `MODELLENS_RDAP_BOOTSTRAP_URL` (tests and trials only) replaces the IANA base for
the three bootstrap files; it must be http(s) to a loopback host, and while it is set loopback http bases are allowed.

The measured region is the registry country of the address holder, not where the servers are; a listed region is
compared through REGION_COUNTRIES only. Nothing rewrites an endpoints file and nothing becomes profile evidence.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from .. import hooks
from ..detectors import endpoint as ep
from . import rdap
from . import store as hstore

BOOTSTRAP_URL = "https://data.iana.org/rdap/"
BOOTSTRAP_ENV = "MODELLENS_RDAP_BOOTSTRAP_URL"
OVERRIDE_ENV = "MODELLENS_RESOLVER_OVERRIDE"
BOOTSTRAP_DAYS = 30
REUSE_DAYS = 7
MAX_ADDRESSES = 4
MAX_DOMAIN_GETS = 2
PER_GET = 1 + rdap.MAX_HOPS        # transport calls one GET may take, its redirects included (planned in the maximum)
DNS_TIMEOUT = 5.0
PACE = 1.0                         # seconds between two requests to one registry host
MAX_REQUESTS = 200
MAX_REQUESTS_CAP = 2000
NO_KEY_REASON = "RDAP needs none"
STAGE = "host details"             # the probe's stage (hooks.KEYLESS_STAGES)
STAGES = ("rdap bootstrap", "dns", "rdap ip", "rdap domain")
REGION_NOTE = "registry country of the address holder, not where the servers are"
DIFFERS = "differs from the listed region (evidence, not a verdict)"
NOT_ASKED = "not asked"                 # v0.47.0: an address the plan's requests did not reach (never stored)
DOMAIN_NOT_ASKED = "domain not asked (request limit)"
CITY_NOTE = "registry city of the address holder, not where the servers are"
DOC_NETS = tuple(ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24",
                                                   "2001:db8::/32"))
# the one table a listed region is compared through; `global`/`local` (and anything not here) never are
REGION_COUNTRIES = {"China": ("CN",), "China (Beijing)": ("CN",), "China (Hong Kong)": ("HK",), "Singapore": ("SG",),
                    "US": ("US",), "US (Virginia)": ("US",)}
NOT_COMPARED = ("global", "local")
# core 0.48.2: ISO gives Hong Kong and Macao their own codes; a measured member (HK, MO) counts as the
# same as a listed root (CN). One direction only (with the 's M1): a region sold as Hong Kong
# whose address holder is registered on the mainland stays `differs`. HK vs MO and every other pair stay apart.
COUNTRY_GROUPS = {"CN": ("CN", "HK", "MO")}
# tests replace these (a fake clock: pacing is checked without sleeping)
CLOCK = time.monotonic
SLEEP = time.sleep


class HostinfoUsage(ValueError):
    """A usage error of `endpoints lookup|show` (exit 2); nothing was sent."""


class ResolveError(RuntimeError):
    """The resolver gave no address for a host."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _age_days(at: str | None, now: str) -> float | None:
    try:
        a = datetime.fromisoformat(str(at))
        b = datetime.fromisoformat(now)
    except (TypeError, ValueError):
        return None
    if a.tzinfo is None:
        a = a.replace(tzinfo=timezone.utc)
    return (b - a) / timedelta(days=1)


def _current(row: dict | None) -> bool:
    """v0.47.0: an ip/domain row read by the current reader (a row of an older reader is asked again)."""
    r = (row or {}).get("reader")
    return isinstance(r, int) and not isinstance(r, bool) and r >= rdap.READER


def _fresh(at: str | None, now: str, days: float) -> bool:
    age = _age_days(at, now)
    return age is not None and -1 <= age < days


# ---------------------------------------------------------------- the resolver (one choke point, review B1)

TEST_ENVS = (OVERRIDE_ENV, BOOTSTRAP_ENV)
QUIET_ENV = "MODELLENS_HOSTINFO_TEST_QUIET"     # tests only: silences test_env_warning (doctor still names them)


def test_envs() -> list[str]:
    """The test-only variables that are set (fix round m5)."""
    return [v for v in TEST_ENVS if os.environ.get(v) is not None]


def test_env_warning() -> str | None:
    """One line for stderr, once per command, while a test-only variable is set (unless QUIET_ENV=1)."""
    names = test_envs()
    if not names or os.environ.get(QUIET_ENV) == "1":
        return None
    return (f"warning: {' and '.join(names)} set (tests and trials only): host details use "
            + ("the override's addresses, never the system resolver" if OVERRIDE_ENV in names else "")
            + (" and " if len(names) == 2 else "")
            + ("a loopback bootstrap, not IANA's" if BOOTSTRAP_ENV in names else ""))


def override_active() -> bool:
    return os.environ.get(OVERRIDE_ENV) is not None


def _override(raw: str, host: str) -> list[str]:
    try:
        doc = json.loads(raw)
    except ValueError:
        raise ResolveError(f"{OVERRIDE_ENV} is not a JSON object") from None
    if not isinstance(doc, dict) or len(doc) > 256:
        raise ResolveError(f"{OVERRIDE_ENV} is not a JSON object of at most 256 hosts")
    addrs = doc.get(host)
    if not isinstance(addrs, list):
        raise ResolveError(f"not in {OVERRIDE_ENV} (tests and trials only; the system resolver is not asked)")
    out = []
    for a in addrs[:16]:
        try:
            ipaddress.ip_address(str(a))
        except ValueError:
            raise ResolveError(f"{OVERRIDE_ENV}: {str(a)[:60]!r} is not an address") from None
        out.append(str(a))
    return out


def _system(host: str) -> list[str]:
    """`getaddrinfo` in a worker thread joined once for DNS_TIMEOUT (review m1); a timeout = this host fails."""
    box: dict = {}

    def run():
        try:
            box["r"] = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except (OSError, UnicodeError) as exc:
            box["e"] = exc
    t = threading.Thread(target=run, name="mll-resolve", daemon=True)
    t.start()
    t.join(DNS_TIMEOUT)
    if t.is_alive():
        raise ResolveError(f"no answer from the resolver within {DNS_TIMEOUT:g} s")
    if "e" in box:
        e = box["e"]
        raise ResolveError(f"resolver: {getattr(e, 'strerror', None) or type(e).__name__}")
    return [str(ai[4][0]) for ai in box.get("r") or [] if ai and len(ai) > 4 and ai[4]]


SYSTEM_RESOLVE = _system


def resolve(host: str) -> list[str]:
    """The only DNS call: refused under plan-only and local-only before anything is asked; at most MAX_ADDRESSES
    distinct addresses, IPv4 first."""
    if hooks.plan_only():
        raise hooks.PlanOnlyBreach(f"plan only: refused to resolve {ep.escape_control(host)[:80]}")
    hooks.check_local(f"resolve {ep.escape_control(host)[:80]}")
    raw = os.environ.get(OVERRIDE_ENV)
    addrs = _override(raw, host) if raw is not None else SYSTEM_RESOLVE(host)
    seen: list[str] = []
    for a in addrs:
        if a not in seen:
            seen.append(a)
    v4 = [a for a in seen if ":" not in a]
    return (v4 + [a for a in seen if ":" in a])[:MAX_ADDRESSES]


def classify(addr: str) -> str:
    """public | private | loopback, per address (review m2: `is_global`, the IPv4 of a mapped address)."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return "private"
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "loopback"
    if override_active() and any(ip.version == n.version and ip in n for n in DOC_NETS):
        return "public"
    return "public" if ip.is_global else "private"


# ---------------------------------------------------------------- arguments

def norm_host(host: str) -> str:
    return host.strip().strip("[]").rstrip(".").lower()


def literal(host: str) -> str | None:
    try:
        return str(ipaddress.ip_address(host))
    except ValueError:
        return None


def local_name(host: str) -> str | None:
    """loopback/private for names answered without DNS (`localhost`, `*.localhost`, `*.local`), else None."""
    if host == "localhost" or host.endswith(".localhost"):
        return "loopback"
    if host.endswith(".local") or "." not in host:
        return "private"
    return None


def url_host(url: str) -> str:
    """The hostname of a URL argument (review m4): user info, query and fragment refused (HostinfoUsage)."""
    if any(ord(c) < 33 or ord(c) == 127 for c in url) or len(url) > 2000:
        raise HostinfoUsage("a URL argument may not hold spaces or control characters")
    try:
        u = urlsplit(url)
        u.port
    except ValueError:
        raise HostinfoUsage("not a valid URL") from None
    if u.username is not None or u.password is not None or "@" in u.netloc:
        raise HostinfoUsage("a URL argument may not hold user info (only its hostname is used)")
    if u.query or u.fragment or "?" in url or "#" in url:
        raise HostinfoUsage("a URL argument may not hold a query or a fragment (only its hostname is used)")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise HostinfoUsage("a URL argument is http(s)://host[:port][/path]")
    return norm_host(u.hostname)


def host_of(base_url: str) -> str | None:
    try:
        h = urlsplit(base_url).hostname
    except ValueError:
        return None
    return norm_host(h) if h else None


def endpoint_for(url: str, host: str, eps: list):
    """The known endpoint a URL stands for (review m3, 0.42.1): the entry with the same base URL (trailing slashes
    ignored), else the first entry on the same host, else None."""
    want = url.rstrip("/")
    return next((e for e in eps if e.base_url.rstrip("/") == want), None) or \
        next((e for e in eps if host_of(e.base_url) == host), None)


@dataclass
class Target:
    label: str                         # the NAME or the URL's host as shown
    host: str
    endpoint: object = None


def targets_for(args: list[str], all_: bool) -> tuple[list[Target], list[str]]:
    """([Target], warnings) for `endpoints lookup|show` arguments; HostinfoUsage before anything is sent."""
    from .. import endpoints
    if all_ and args:
        raise HostinfoUsage("name endpoints or use --all, not both")
    if not all_ and not args:
        raise HostinfoUsage("name at least one endpoint (NAME or URL), or use --all")
    try:
        eps, warnings = endpoints.load()
    except endpoints.EndpointFileError as exc:
        raise HostinfoUsage(ep.escape_control(str(exc))) from None
    by_name = {e.name: e for e in eps}
    out: list[Target] = []
    if all_:
        out = [Target(e.name, host_of(e.base_url) or "", e) for e in eps if not e.local and host_of(e.base_url)]
    for a in args:
        if (what := ep.url_credential_problem(a)) is not None:       # v0.43.3: before anything is read
            raise HostinfoUsage(ep.url_problem_text(what))
        if "://" in a:
            h = url_host(a)
            out.append(Target(h, h, endpoint_for(a, h, eps)))
            continue
        e = by_name.get(a)
        if e is None:
            raise HostinfoUsage(f"unknown endpoint name {ep.escape_control(a)[:60]!r} (see `mll endpoints`; a URL "
                                "needs its scheme)")
        if e.local:
            raise HostinfoUsage(f"endpoint {e.name} is local: it has no host details")
        out.append(Target(e.name, host_of(e.base_url) or "", e))
    return out, warnings


def bootstrap_base() -> tuple[str, bool]:
    """(the bootstrap base URL, whether loopback http is allowed); HostinfoUsage for a non-loopback override."""
    raw = os.environ.get(BOOTSTRAP_ENV)
    if raw is None:
        return BOOTSTRAP_URL, False
    from ..detectors.endpoint import raw_url_problem
    if raw_url_problem(raw) or not rdap.url_allowed(raw, True) or not rdap.loopback_host(urlsplit(raw).hostname):
        raise HostinfoUsage(f"{BOOTSTRAP_ENV} is for tests and trials only: http(s) to a loopback host "
                            "(127.0.0.1, ::1, localhost); nothing was sent")
    return (raw if raw.endswith("/") else raw + "/"), True


# ---------------------------------------------------------------- plan (counts before anything is sent)

def _domain_candidates(host: str) -> list[str]:
    """review M2 (no public-suffix list): the last 2 labels, then the last 3; none for a single label or a literal."""
    if literal(host) or local_name(host):
        return []
    try:
        name = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return []
    labels = [x for x in name.split(".") if x]
    if len(labels) < 2:
        return []
    return [".".join(labels[-2:])] + ([".".join(labels[-3:])] if len(labels) >= 3 else [])


def _domain_usable(row: dict | None) -> str | None:
    """`ok` (settled), `next` (try the longer name), `stop`; None = not known."""
    if row is None:
        return None
    r = row.get("result")
    return "ok" if r == "ok" else "stop" if r == "no_service" else "next"


def spans(hosts: list[str], known: dict, *, refresh: bool, now: str, base: str | None = None
          ) -> dict[str, tuple[int, int]]:
    """Requests (DNS lookups included) per stage, (min, max), for these distinct hosts. `base`: the
    bootstrap base in use (m2: a stored file counts only for the URL it came from)."""
    return {k: (lo, sum(t)) for k, (lo, t) in _units(hosts, known, refresh=refresh, now=now, base=base).items()}


def tiers(hosts: list[str], known: dict, *, refresh: bool, now: str, base: str | None = None
          ) -> dict[str, tuple[int, int, int]]:
    """Each stage's maximum split in the order a `--max-requests` cut hands requests out (fix after a real run,
    F2): (1) what every host needs first: the bootstrap files, its DNS lookup, its first address, its first domain name;
    (2) the rest of the base requests: the other addresses, the longer domain names; (3) redirect hops. The three sum to
    `spans`'s maximum."""
    return {k: t for k, (_, t) in _units(hosts, known, refresh=refresh, now=now, base=base).items()}


def _units(hosts: list[str], known: dict, *, refresh: bool, now: str, base: str | None
           ) -> dict[str, tuple[int, tuple[int, int, int]]]:
    return _plan_units(hosts, known, refresh=refresh, now=now, base=base)[0]


def lookup_plan(hosts: list[str], known: dict, *, refresh: bool, now: str, base: str | None = None
         ) -> tuple[dict[str, tuple[int, int]], dict[str, tuple[int, int, int]], bool]:
    """`spans`, `tiers` and `dns_bootstrap` from one planning pass (v0.45.2, backlog 156: was computed three times)."""
    units, boot = _plan_units(hosts, known, refresh=refresh, now=now, base=base)
    return {k: (lo, sum(t)) for k, (lo, t) in units.items()}, {k: t for k, (_, t) in units.items()}, boot


def dns_bootstrap(hosts: list[str], known: dict, *, refresh: bool, now: str, base: str | None = None) -> bool:
    """v0.43.2 (A7, review M4): True when the plan's `rdap bootstrap` count includes `dns.json` (a domain request is
    planned and no fresh copy of the file is stored); `capped` drops it whenever the cut leaves no domain request."""
    return _plan_units(hosts, known, refresh=refresh, now=now, base=base)[1]


def _plan_units(hosts: list[str], known: dict, *, refresh: bool, now: str, base: str | None
                ) -> tuple[dict[str, tuple[int, tuple[int, int, int]]], bool]:
    if base is None:
        try:
            base = bootstrap_base()[0]
        except HostinfoUsage:
            base = BOOTSTRAP_URL
    names = [h for h in hosts if not literal(h) and not local_name(h)]
    lits = [lit for h in hosts if (lit := literal(h)) and classify(lit) == "public"]
    dom_rows = {} if refresh else {d: r for d, r in known.get("domain_rdap", {}).items()
                                   if _current(r) and _fresh(r.get("looked_at"), now, REUSE_DAYS)}
    planned: set[str] = set()
    firsts: set[str] = set()
    for h in names:
        first = True
        for c in _domain_candidates(h):
            use = _domain_usable(dom_rows.get(c))
            if use is None:
                planned.add(c)
                if first:
                    firsts.add(c)
                first = False
                continue
            if use in ("ok", "stop"):
                break
    # v0.43.2 (A7, review M4): `dns.json` only when a domain request is planned (none when every domain row is fresh)
    need = {"ipv4": bool(names) or any(":" not in a for a in lits), "ipv6": bool(names) or any(":" in a for a in lits),
            "dns": bool(planned)}
    boots = known.get("bootstrap", {})
    stale = {k: need[k] and (refresh or not _fresh((boots.get(base + f) or {}).get("fetched_at"), now, BOOTSTRAP_DAYS))
             for k, f in rdap.KINDS.items()}
    n_boot = sum(stale.values())
    n_dom, n_ip = len(planned), MAX_ADDRESSES * len(names) + len(lits)
    hops = PER_GET - 1
    return ({"rdap bootstrap": (0, (n_boot, 0, 0)), "dns": (len(names), (len(names), 0, 0)),
             "rdap ip": (0, (len(names) + len(lits), n_ip - len(names) - len(lits), hops * n_ip)),
             "rdap domain": (0, (len(firsts), n_dom - len(firsts), hops * n_dom))}, stale["dns"])


def capped(sp: dict[str, tuple[int, int]], limit: int | None, tiers_: dict | None = None, *,
           dns_boot: bool = False) -> tuple[list, str | None]:
    """The plan's stages, every maximum cut so the total stays within `limit`, and the note saying so. The cut hands
    requests out tier by tier (`tiers`; F2: base requests before redirect hops, one address and one domain per host
    first), each tier in stage order; without tiers, in stage order. v0.43.2 (A7, review M4): `dns_boot` (the bootstrap
    count includes `dns.json`, `dns_bootstrap`): that file is handed out together with the first domain request, so a
    cut that leaves no domain request plans no `dns.json` either."""
    total = sum(hi for _, hi in sp.values())
    left = total if limit is None else min(total, limit)
    stages = []
    cut = limit is not None and total > limit
    parts = {k: tuple(v) for k, v in (tiers_ or {name: (sp[name][1],) for name in STAGES}).items()}
    dns_boot = dns_boot and parts["rdap bootstrap"][0] > 0 and parts["rdap domain"][0] > 0
    if dns_boot:                          # the file moves to the domain stage's first tier (an atomic unit)
        b, d = parts["rdap bootstrap"], parts["rdap domain"]
        parts["rdap bootstrap"], parts["rdap domain"] = (b[0] - 1, *b[1:]), (d[0] + 1, *d[1:])
    alloc = dict.fromkeys(STAGES, 0)
    for i in range(max(len(t) for t in parts.values())):
        for name in STAGES:
            t = parts[name]
            take = min(t[i] if i < len(t) else 0, left)
            if dns_boot and name == "rdap domain" and (i > 0 and alloc[name] == 0 or i == 0 and take < 2):
                take = 0                  # no domain request fits beside dns.json: neither is planned
            alloc[name] += take
            left -= take
    if dns_boot and alloc["rdap domain"]:
        alloc["rdap bootstrap"] += 1
        alloc["rdap domain"] -= 1
    for name in STAGES:
        lo, hi = sp[name]
        hi2 = min(hi, alloc[name])
        stages.append(hooks.stage(name, 0 if cut else lo, hi2))     # M1: under a cut nothing is promised
    note = None if not cut else (f"at most {limit} requests (--max-requests): the stages are "
                                                         f"cut from {total} to fit")
    return stages, note


def probe_span(base_url: str, intensity: int) -> tuple[str, int, int] | None:
    """(host, min, max) of the probe's `host details` stage, or None (intensity < 2, a loopback/private literal or a
    local name). Reads hostinfo.sqlite read-only (creates nothing)."""
    if intensity < 2:
        return None
    host = host_of(base_url)
    if not host or local_name(host) or hooks.host_class(base_url) in ("loopback", "private"):
        return None
    if (lit := literal(host)) and classify(lit) != "public":
        return None
    sp = spans([host], _read_known(), refresh=False, now=now_iso())
    return host, sum(lo for lo, _ in sp.values()), sum(hi for _, hi in sp.values())


def _read_known() -> dict:
    try:
        return hstore.read()
    except Exception:  # noqa: BLE001 — a damaged file reads as empty (the lookup rewrites what it asks)
        return {t: {} for t in hstore.COLS}


# ---------------------------------------------------------------- the lookup

@dataclass
class Run:
    hosts: list[dict] = field(default_factory=list)
    rows: dict[str, list[dict]] = field(default_factory=lambda: {t: [] for t in hstore.COLS})
    sent: int = 0
    failed: bool = False
    stopped: str | None = None
    cut: bool = False                 # v0.47.0 (review M1): requests spent (never a failure on its own)

    def left(self) -> list[str]:
        """v0.47.0: hosts this run did not finish because its requests were spent."""
        return [h["host"] for h in self.hosts if h.get("status") == "not looked up"
                or any(a.get("result") == NOT_ASKED for a in h.get("addresses") or [])
                or DOMAIN_NOT_ASKED in str(h.get("note") or "")]


CONTINUE = "mll endpoints lookup --all --new"


def finished(host: str, known: dict) -> bool:
    """v0.47.0: the host has a lookup that needs nothing more: a host row (not `not looked up`, not `failed`),
    every public address with a current ip row of result ok/no_service, and, when it has a public address and domain
    candidates, a current domain row for one of them. Any age (a stale but finished host is not `--new`)."""
    row = known.get("host_lookup", {}).get(host)
    if not row or row.get("status") in ("not looked up", "failed"):
        return False
    pub = [a for a in row.get("addresses") or [] if isinstance(a, dict) and a.get("class") == "public"]
    for a in pub:
        r = known.get("ip_rdap", {}).get(a.get("address"))
        if not r or r.get("result") not in ("ok", "no_service") or not _current(r):
            return False
    if pub and row.get("domain") is None:
        cands = _domain_candidates(host)
        if cands and not any(_current(known.get("domain_rdap", {}).get(c)) for c in cands):
            return False
    return True


def order(hosts: list[str], known: dict) -> list[str]:
    """v0.47.0: never looked up first, then unfinished, then the oldest lookup (stable within each)."""
    def key(h):
        row = known.get("host_lookup", {}).get(h)
        if not row:
            return (0, "")
        return (1, "") if not finished(h, known) else (2, str(row.get("looked_at") or ""))
    return sorted(hosts, key=key)


class _Lookup:
    def __init__(self, client: rdap.Client, known: dict, *, refresh: bool, now: str, base: str, loopback_ok: bool,
                 run: Run):
        self.client, self.known, self.refresh, self.now = client, known, refresh, now
        self.base, self.loopback_ok, self.run = base, loopback_ok, run
        self.boot: dict[str, list | rdap.RdapError] = {}
        self.ips: dict[str, dict] = {}
        self.doms: dict[str, dict] = {}

    def bootstrap(self, kind: str) -> list:
        if kind in self.boot:
            got = self.boot[kind]
            if isinstance(got, rdap.RdapError):
                raise got
            return got
        f = rdap.KINDS[kind]
        url = self.base + f
        row = self.known.get("bootstrap", {}).get(url)          # m2: only a copy fetched from this very URL
        try:
            if row and not self.refresh and _fresh(row.get("fetched_at"), self.now, BOOTSTRAP_DAYS):
                svcs = rdap.parse_bootstrap({"services": [[[e], b] for e, b in _pairs(row.get("services"))]}, kind,
                                            self.loopback_ok)
            else:
                status, data = self.client.get(url, None, "rdap bootstrap")
                svcs = rdap.parse_bootstrap(rdap.body_object(status, data), kind, self.loopback_ok)
                self.run.rows["bootstrap"].append({"url": url, "file": f, "fetched_at": self.now,
                                                   "services": [[e, list(b)] for e, b in svcs]})
        except (rdap.Budget, rdap.StageSpent):      # v0.48.0 (backlog 195, review m13): a cut stage, never cached
            raise
        except rdap.RdapError as exc:
            err = rdap.RdapError(f"bootstrap {f}: {exc}")
            self.boot[kind] = err
            raise err from None
        self.boot[kind] = svcs
        return svcs

    def ip(self, addr: str) -> dict:
        if addr in self.ips:
            return self.ips[addr]
        old = self.known.get("ip_rdap", {}).get(addr)
        if old and not self.refresh and old.get("result") in ("ok", "no_service") and _current(old) \
                and _fresh(old.get("looked_at"), self.now, REUSE_DAYS):
            self.ips[addr] = {**old, "reused": True}
            return self.ips[addr]
        kind = "ipv6" if ":" in addr else "ipv4"
        try:
            svcs = self.bootstrap(kind)
            base = rdap.base_for_ip(svcs, addr)
            if base is None:
                row = {"address": addr, "result": "no_service", "note": "no RDAP service in the bootstrap",
                       "looked_at": self.now}
            else:
                bases = rdap.all_bases(svcs) + [b for k in ("ipv4", "ipv6") if k != kind and
                                                isinstance(self.boot.get(k), list) for b in rdap.all_bases(self.boot[k])]
                status, data = self.client.get(base + "ip/" + addr.split("%", 1)[0], bases, "rdap ip", base)
                answered = self.client.answered or base            # F3: the registry that answered, after a redirect
                row = {"address": addr, **rdap.read_ip(rdap.body_object(status, data), answered), "result": "ok",
                       "note": None, "looked_at": self.now}
            self.run.rows["ip_rdap"].append(row)
        except rdap.Budget:
            raise
        except rdap.StageSpent as exc:      # v0.47.0: the plan's requests are spent: not asked, not a failure
            row = {"address": addr, "result": NOT_ASKED, "note": str(exc), "looked_at": self.now}
        except rdap.RdapError as exc:
            self.run.failed = True
            row = {"address": addr, "result": "failed", "note": rdap.clean(str(exc)), "looked_at": self.now}
        self.ips[addr] = row
        return row

    def domain(self, host: str) -> tuple[str | None, str | None]:
        """(the domain settled on, a failure note)."""
        for c in _domain_candidates(host):
            row = self.doms.get(c)
            if row is None:
                old = self.known.get("domain_rdap", {}).get(c)
                if old and not self.refresh and _current(old) and _fresh(old.get("looked_at"), self.now, REUSE_DAYS):
                    row = {**old, "reused": True}
                else:
                    try:
                        row = self._ask_domain(c)
                    except rdap.Budget:
                        raise
                    except rdap.StageSpent:     # v0.47.0: not asked (the domain row is left as it was)
                        return None, DOMAIN_NOT_ASKED
                    except rdap.RdapError as exc:
                        self.run.failed = True
                        return None, f"domain {c}: {rdap.clean(str(exc))}"
                    self.run.rows["domain_rdap"].append(row)
                self.doms[c] = row
            use = _domain_usable(row)
            if use == "ok":
                return c, None
            if use == "stop":
                return None, None
        return None, None

    def _ask_domain(self, name: str) -> dict:
        self.client.check("rdap domain")    # v0.43.2 (A7): no `dns.json` for a domain request the plan cannot send
        svcs = self.bootstrap("dns")
        base = rdap.base_for_domain(svcs, name)
        if base is None:
            return {"domain": name, "result": "no_service", "note": "no RDAP service for this TLD in the bootstrap",
                    "looked_at": self.now}
        status, data = self.client.get(base + "domain/" + name, rdap.all_bases(svcs), "rdap domain", base)
        if status == 404:
            return {"domain": name, "result": "not_found", "note": None, "looked_at": self.now}
        f = rdap.read_domain(rdap.body_object(status, data))
        ok = f["ldh_name"] == name and bool(f["registrar"])      # review M2 re-check: else try the longer name
        return {"domain": name, **f, "result": "ok" if ok else "mismatch",
                "note": None if ok else "another name or no registrar in the reply", "looked_at": self.now}

    def host(self, host: str) -> dict:
        h = {"host": host, "looked_at": self.now, "addresses": [], "domain": None, "status": "ok", "note": None}
        lit, local = literal(host), local_name(host)
        if lit:
            addrs = [lit]
        elif local:
            h.update(status=local, note="a local name: no DNS, no RDAP query")
            return h
        else:
            try:
                self.client.spend("dns")
            except rdap.StageSpent as exc:      # M1: the plan's DNS lookups are spent; later hosts are not looked up
                h.update(status="not looked up", note=str(exc))   # v0.47.0: a cut, not a failure
                return h
            try:
                addrs = resolve(host)
            except ResolveError as exc:
                self.run.failed = True
                h.update(status="failed", note=rdap.clean(str(exc)))
                return h
            if not addrs:
                self.run.failed = True
                h.update(status="failed", note="the resolver gave no address")
                return h
        notes = []
        for a in addrs:
            cls = classify(a)
            item = {"address": a, "class": cls}
            if cls == "public":
                r = self.ip(a)
                item["result"] = r.get("result")
                if r.get("result") == "failed":
                    notes.append(f"{a}: {r.get('note')}")
            h["addresses"].append(item)
        skipped = sum(1 for x in h["addresses"] if x.get("result") == NOT_ASKED)
        if skipped:                             # v0.47.0
            notes.append(f"{skipped} address{'es' if skipped > 1 else ''} not asked (request limit)")
        if any(x["class"] == "public" for x in h["addresses"]):
            h["domain"], dnote = self.domain(host)
            if dnote:
                notes.append(dnote)
        else:
            h["note"] = "no public address: no RDAP query"
        if notes:
            h.update(status="partial", note="; ".join(notes)[:500])
        # a DNS answer is kept (a failed one returned above, so it never replaces an earlier row); an IP-literal host
        # gets its row too (addresses = the literal, no DNS counted), so show, the list and `measured` read it
        self.run.rows["host_lookup"].append({k: h[k] for k in ("host", "looked_at", "addresses", "domain",
                                                               "status", "note")})
        return h


def _pairs(v) -> list:
    """A stored service table back into [(entry, [bases])] (anything malformed is left out)."""
    return [(x[0], [b for b in x[1] if isinstance(b, str)]) for x in (v if isinstance(v, list) else [])
            if isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) and isinstance(x[1], list)]


def lookup(hosts: list[str], *, transport=None, progress=None, refresh: bool = False, limit: int, now: str | None = None,
           known: dict | None = None, stage_limits: dict | None = None) -> Run:
    """Look the distinct `hosts` up (DNS, then RDAP per public address, then the domain), within `limit` requests; the
    rows to store are in `Run.rows` (`save` writes them; the caller's thread). Must run inside a request scope."""
    from ..drift import HostPacer
    now = now or now_iso()
    base, loopback_ok = bootstrap_base()
    run = Run()
    pacer = HostPacer(PACE, clock=CLOCK, sleep=SLEEP)
    client = rdap.Client(transport, progress, limit=limit, pacer=pacer, loopback_ok=loopback_ok,
                         stage_limits=stage_limits)
    lk = _Lookup(client, _read_known() if known is None else known, refresh=refresh, now=now, base=base,
                 loopback_ok=loopback_ok, run=run)
    todo = list(dict.fromkeys(hosts))
    try:
        for i, host in enumerate(todo):
            if progress is not None:
                progress.stage(f"host details: {ep.escape_control(host)[:80]}")
            try:
                run.hosts.append(lk.host(host))
            except rdap.Budget:                 # v0.47.0: a cut, not a failure
                run.cut = True
                run.stopped = f"--max-requests reached after {client.sent} requests"
                run.hosts += [{"host": h, "status": "not looked up", "addresses": [], "domain": None,
                               "note": run.stopped} for h in todo[i:]]
                break
    finally:
        run.sent = client.sent
    if client.cut:
        run.cut = True
    if client.cut and run.stopped is None:   # v0.47.0: a cut, not a failure
        run.stopped = f"--max-requests: the plan's {', '.join(s for s in STAGES if s in client.cut)} requests were spent"
    return run


def save(run: Run) -> None:
    hstore.write(run.rows)


def run_command(args: list[str], all_: bool, *, refresh: bool = False, limit: int = MAX_REQUESTS, transport=None,
                progress=None, now: str | None = None, note=None, only_new: bool = False) -> Run:
    """`mll endpoints lookup`: arguments checked (HostinfoUsage), one plan (stages `rdap bootstrap`, `dns`, `rdap ip`,
    `rdap domain`; credentials none), the lookup inside the command's scope, then the store. v0.47.0:
    `only_new` keeps the hosts not `finished`; `--all` orders them (`order`)."""
    if not 1 <= int(limit) <= MAX_REQUESTS_CAP:
        raise HostinfoUsage(f"--max-requests is 1-{MAX_REQUESTS_CAP}")
    if only_new and refresh:
        raise HostinfoUsage("--new and --refresh do not go together (--refresh asks again about every host)")
    targets, warnings = targets_for(list(args), all_)
    for w in warnings:
        (note or (lambda s: None))(f"warning: {ep.escape_control(w)}")
    base, _ = bootstrap_base()
    hosts = list(dict.fromkeys(t.host for t in targets))
    now = now or now_iso()
    known = _read_known()
    if only_new:
        hosts = [h for h in hosts if not finished(h, known)]
        targets = [t for t in targets if t.host in set(hosts)]
    if all_:
        hosts = order(hosts, known)
    if (w := test_env_warning()) is not None:
        (note or (lambda s: None))(w)
    sp, ti, boot = lookup_plan(hosts, known, refresh=refresh, now=now, base=base)
    stages, cut = capped(sp, int(limit), ti, dns_boot=boot)
    request_plan = hooks.make_plan("endpoints lookup", base, rdap.PROVIDER, None, None, stages, no_key=NO_KEY_REASON)
    with hooks.command("endpoints lookup", request_plan, notes=(cut,) if cut else ()):
        run = lookup(hosts, transport=transport, progress=progress, refresh=refresh, limit=int(limit), now=now,
                     known=known, stage_limits={st.name: st.requests_max for st in stages})
    save(run)
    labels: dict[str, list[str]] = {}
    for t in targets:
        labels.setdefault(t.host, []).append(t.label)
    for h in run.hosts:
        h["names"] = labels.get(h["host"], [])
    return run


def probe_lookup(hosts: list[str], *, transport=None, progress=None) -> dict:
    """The probe's `host details` stage (inside the probe's request scope, on the caller's thread; review M4: a
    multi-target probe calls it once after its workers, hosts and addresses de-duplicated). A failed lookup never fails
    the probe: the summary carries a note. Plan-only and local-only refusals pass through."""
    hosts = list(dict.fromkeys(h for h in hosts if h))
    if not hosts:
        return {}
    try:
        now = now_iso()
        known = _read_known()
        sp = spans(hosts, known, refresh=False, now=now)
        run = lookup(hosts, transport=transport, progress=progress, limit=max(sum(hi for _, hi in sp.values()), 1),
                     now=now, known=known, stage_limits={k: hi for k, (_, hi) in sp.items()})
        save(run)
    except (hooks.PlanOnly, hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
        raise
    except Exception as exc:  # noqa: BLE001 — host details never fail a probe
        return {"status": "failed", "hosts": hosts, "requests": None,
                "note": rdap.clean(f"{type(exc).__name__}: {exc}") or type(exc).__name__}
    bad = [h for h in run.hosts if h.get("status") in ("failed", "partial", "not looked up")]
    # v0.47.1 (backlog 193): a host left only because the stage's requests were spent ("not asked") is `cut`, not
    # `failed`; any real failure in the run (`run.failed`) still makes it `failed`
    status = "failed" if run.failed else "cut" if bad else "ok"
    return {"status": status, "hosts": hosts, "requests": run.sent,
            "note": "; ".join(f"{h['host']}: {h.get('note')}" for h in bad)[:500] or None}


# ---------------------------------------------------------------- views (no request)

def view(host: str, known: dict | None = None) -> dict | None:
    """What the store holds for a host: addresses with their RDAP rows, the domain row, the measured countries."""
    known = _read_known() if known is None else known
    row = known.get("host_lookup", {}).get(host)
    if row is None:
        return None
    addrs = []
    for a in row.get("addresses") or []:
        if not isinstance(a, dict):
            continue
        r = known.get("ip_rdap", {}).get(a.get("address")) if a.get("class") == "public" else None
        addrs.append({"address": a.get("address"), "class": a.get("class"), "rdap": _public_ip(r)})
    countries = sorted({x["rdap"]["country"] for x in addrs if x["rdap"] and x["rdap"].get("country")})
    dom = known.get("domain_rdap", {}).get(row.get("domain")) if row.get("domain") else None
    return {"host": host, "looked_at": row.get("looked_at"), "status": row.get("status"), "note": row.get("note"),
            "addresses": addrs, "domain": _public_dom(dom), "countries": countries}


def show_doc(target: Target, known: dict | None = None) -> dict:
    """`mll endpoints show --json`'s document for one target (0.42.1: also `plugin_api.host_details`)."""
    known = _read_known() if known is None else known
    e = target.endpoint
    region = getattr(e, "region", None)
    return {"endpoint": e.row() if e is not None else None, "host": target.host, "details": view(target.host, known),
            "measured": measured(target.host, region, known), "note": REGION_NOTE}


def _known_endpoints() -> list:
    """The known endpoints (shipped + the user's); a broken user endpoints.yaml falls back to the shipped entries."""
    from .. import endpoints
    try:
        return endpoints.load()[0]
    except Exception:  # noqa: BLE001 — a broken user file: the shipped entries only
        return endpoints.load(user=False)[0]


def _named(name, eps):
    """The known endpoint with exactly this name (case kept), or None."""
    return next((x for x in eps if x.name == name), None)


def kind(name) -> str | None:
    """0.44.2 (part 3): "local" or "remote" for a known endpoint name (the name match and fallback of
    `details`), None for anything else; never raises, reads no store."""
    try:
        if not isinstance(name, str) or not name or "://" in name:
            return None
        e = _named(name, _known_endpoints())
        return None if e is None else ("local" if e.local else "remote")
    except Exception:  # noqa: BLE001 — a reader for the GUI: never an exception
        return None


def details(location) -> dict | None:
    """The document of `details_status`, None for a read error too (see below)."""
    return details_status(location)[0]


def details_status(location) -> tuple[dict | None, bool]:
    """0.46.1 (backlog 172): (document or None, unreadable). `unreadable` is True only when reading the store failed
    (locked past READ_TIMEOUT, a hot journal, damage), so a caller can tell "not looked up" from "cannot read now".
    0.42.1 (review M1/M2): `show_doc` for a URL or a known endpoint name, never raising. A URL's
    host is taken leniently (`host_of`, as `mll show`'s host line: a query or user info still yields it); a broken user
    endpoints.yaml falls back to the shipped entries. None for a local path, a local endpoint, an unknown name, a host
    with no row, or any read error."""
    try:
        if not isinstance(location, str) or not location.strip():
            return None, False
        eps = _known_endpoints()
        if "://" in location:
            host = host_of(location)
            if not host:
                return None, False
            e = endpoint_for(location, host, eps)
        else:
            e = _named(location, eps)
            host = host_of(e.base_url) if e is not None else None
            if not host:
                return None, False
        if e is not None and e.local:
            return None, False
    except Exception:  # noqa: BLE001 — a reader for the GUI: never an exception
        return None, False
    try:
        known = hstore.read()                 # raises on a locked or damaged store (_read_known would hide it)
        if view(host, known) is None:
            return None, False
        return show_doc(Target(location, host, e), known), False
    except Exception:  # noqa: BLE001 — the store could not be read now: never "not looked up"
        return None, True


def stamp() -> tuple:
    """0.42.1 (review M3): ((name, (inode, size, mtime_ns) or None), …) of hostinfo.sqlite, its -wal and -journal, and
    the user's endpoints.yaml; `os.stat` only, nothing opened or created."""
    from .. import endpoints
    db = hstore.home_path()
    out = []
    for name, p in ((hstore.FILE, db), (hstore.FILE + "-wal", db.with_name(db.name + "-wal")),
                    (hstore.FILE + "-journal", db.with_name(db.name + "-journal")),
                    ("endpoints.yaml", endpoints.user_path())):
        try:
            st = os.stat(p)
            out.append((name, (st.st_ino, st.st_size, st.st_mtime_ns)))
        except OSError:
            out.append((name, None))
    return tuple(out)


def _public_ip(r: dict | None) -> dict | None:
    if not r or r.get("result") != "ok":
        return None
    return {k: r.get(k) for k in ("cidr", "name", "holder", "country", "country_source", "registry", "registered",
                                  "last_changed", "looked_at", "city", "city_region", "asns", "contacts")}


def _public_dom(r: dict | None) -> dict | None:
    if not r:
        return None
    return {k: r.get(k) for k in ("domain", "registrar", "created", "expires", "nameservers", "status", "looked_at",
                                  "contacts")}


REGION_ALIASES = {"us": "US", "usa": "US", "uk": "GB", "united states": "US", "great britain": "GB"}


def region_codes(region) -> list[str]:
    """v0.47.0: the ISO alpha-2 codes a listed region names: REGION_COUNTRIES first, else the text before a
    ` (` qualifier through `rdap.COUNTRY_NAMES`, REGION_ALIASES or an alpha-2 code as written; `global`, `local` and
    anything unknown → []. Never raises."""
    if not isinstance(region, str) or not region.strip() or len(region) > 120 or region in NOT_COMPARED:
        return []
    if region in REGION_COUNTRIES:
        return list(REGION_COUNTRIES[region])
    base = " ".join(region.split(" (", 1)[0].casefold().split()).rstrip(".")
    if base in REGION_ALIASES:
        return [REGION_ALIASES[base]]
    if base in rdap.COUNTRY_NAMES:
        return [rdap.COUNTRY_NAMES[base]]
    raw = region.split(" (", 1)[0].strip()
    return [raw] if len(raw) == 2 and raw.isascii() and raw.isupper() and raw.isalpha() else []


def compare(region: str | None, countries: list[str]) -> str | None:
    """`same`, `differs` or None (not compared: no listed region, `global`/`local`, a region `region_codes` does not
    know (v0.47.0: was REGION_COUNTRIES only), or no measured country)."""
    codes = region_codes(region)
    if not codes or not countries:
        return None
    return "same" if all(any(_same_country(c, m) for c in codes) for m in countries) else "differs"


def _same_country(listed: str, measured_cc: str) -> bool:
    """Equal codes, or the listed code is a COUNTRY_GROUPS root and the measured one a member of its group."""
    return listed == measured_cc or measured_cc in COUNTRY_GROUPS.get(listed, ())


def measured(host: str | None, region: str | None, known: dict) -> dict | None:
    """`endpoints --json` `measured`: null when the host was never looked up."""
    v = view(host, known) if host else None
    if v is None:
        return None
    return {"countries": v["countries"], "looked_at": v["looked_at"], "compared": compare(region, v["countries"]),
            "note": REGION_NOTE}


def host_line(host: str | None) -> str | None:
    """`mll show`'s one line (m5: only when the store has a row for the host)."""
    if not host:
        return None
    v = view(host)
    if v is None:
        return None
    esc = ep.escape_control
    addrs = ", ".join(esc(str(a["address"])) for a in v["addresses"]) or "no address"
    first = next((a["rdap"] for a in v["addresses"] if a["rdap"]), None)
    who = esc(first.get("holder") or first.get("name") or "holder not given") if first else "no RDAP record"
    cc = ", ".join(v["countries"])
    who += f" ({cc}, registry country)" if cc else ""
    return f"  host: {addrs} · {who} · addresses the resolver gave on {esc(str(v['looked_at'] or '?'))[:10]}"


ASN_SHOWN = 3


def _asns(values) -> list[str]:
    """v0.56.0 (note): stored AS numbers re-checked on print: integers 1-4294967295 only, at most ASN_SHOWN."""
    out = []
    for x in values if isinstance(values, list) else []:
        if isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 4294967295:
            out.append(f"AS{x}")
        if len(out) == ASN_SHOWN:
            break
    return out


def summary_line(host: str | None) -> str | None:
    """v0.56.0 (review M2; roadmap 229): `mll show`'s host line in the first look: `host_line`'s text with
    the address holder's network (AS numbers, then the network name) before the date. Display only: never stored,
    exported, planned or sent to REST; the probe's own output keeps `host_line`."""
    if not host:
        return None
    v = view(host)
    if v is None:
        return None
    base = host_line(host)
    first = next((a["rdap"] for a in v["addresses"] if a["rdap"]), None)
    if base is None or not first:
        return base
    esc = ep.escape_control
    asns = _asns(first.get("asns"))
    raw = first.get("name") if isinstance(first.get("name"), str) and first.get("name") else None
    name = esc(raw[:60]) if raw else None              # cut before escaping
    if name and name in base:                          # host_line already names it when there is no holder (n1)
        name = None
    if not asns and not name:
        return base
    net = "network " + " ".join(x for x in (", ".join(asns), name) if x)
    head, sep, tail = base.rpartition(" · addresses the resolver gave on ")
    return f"{head} · {net}{sep}{tail}" if sep else f"{base} · {net}"


# ---------------------------------------------------------------- v0.47.0 statistics (review M5)

STATS_CAP = 500        # v0.69.0 (was 50): a safety bound per list; the known endpoints alone share more than 50 values


def _count(pairs) -> tuple[list[dict], bool]:
    """[{value, endpoints}] most endpoints first (then value), at most STATS_CAP, and whether it was cut."""
    acc: dict = {}
    for value, name in pairs:
        if value not in (None, ""):
            acc.setdefault(value, set()).add(name)
    rows = sorted(({"value": v, "endpoints": sorted(n)} for v, n in acc.items()),
                  key=lambda r: (-len(r["endpoints"]), str(r["value"])))
    return rows[:STATS_CAP], len(rows) > STATS_CAP


def stats_doc(known: dict | None = None, eps: list | None = None) -> dict:
    """`mll endpoints stats --json` (also `plugin_api.endpoint_stats_status`): per endpoint the facts the store holds,
    counts by country/city/holder/ASN/registry/registrar, listed vs measured, shared infrastructure, role contacts.
    No request, no write."""
    known = _read_known() if known is None else known
    eps = _known_endpoints() if eps is None else eps
    per: dict[str, dict] = {}
    pairs: dict[str, list] = {k: [] for k in ("country", "city", "holder", "asn", "registry", "registrar")}
    shared: dict[str, list] = {k: [] for k in ("address", "network", "holder", "nameservers")}
    contacts: list = []
    regions = {"same": 0, "differs": 0, "not_compared": 0, "not_looked_up": 0, "local": 0}
    for e in eps:
        listed = region_codes(e.region)
        if e.local:
            per[e.name] = {"host": None, "local": True, "listed_countries": listed}
            regions["local"] += 1
            continue
        host = host_of(e.base_url)
        v = view(host, known) if host else None
        if v is None:
            per[e.name] = {"host": host, "local": False, "looked_at": None, "listed_countries": listed}
            regions["not_looked_up"] += 1
            continue
        rd = [a["rdap"] for a in v["addresses"] if a.get("rdap")]
        dom = v.get("domain") or {}
        cities = sorted({", ".join(x for x in (r.get("city"), r.get("city_region")) if x) for r in rd
                         if r.get("city") or r.get("city_region")})
        cts = [c for r in rd for c in (r.get("contacts") or [])] + list(dom.get("contacts") or [])
        uniq = list({(c.get("role"), c.get("email")): c for c in cts if isinstance(c, dict)}.values())
        cmp_ = compare(e.region, v["countries"])
        regions[cmp_ or "not_compared"] += 1
        row = {"host": host, "local": False, "looked_at": v["looked_at"], "status": v.get("status"),
               "addresses": [a["address"] for a in v["addresses"]], "countries": v["countries"],
               "listed_countries": listed, "compared": cmp_, "cities": cities,
               "holders": sorted({r["holder"] for r in rd if r.get("holder")}),
               "networks": sorted({r["cidr"] for r in rd if r.get("cidr")}),
               "asns": sorted({n for r in rd for n in (r.get("asns") or [])}),
               "registries": sorted({r["registry"] for r in rd if r.get("registry")}),
               "domain": dom.get("domain"), "registrar": dom.get("registrar"),
               "nameservers": list(dom.get("nameservers") or []), "contacts": uniq}
        per[e.name] = row
        n = e.name
        pairs["country"] += [(c, n) for c in row["countries"]]
        pairs["city"] += [(c, n) for c in cities]
        pairs["holder"] += [(h, n) for h in row["holders"]]
        pairs["asn"] += [(a, n) for a in row["asns"]]
        pairs["registry"] += [(r, n) for r in row["registries"]]
        pairs["registrar"] += [(row["registrar"], n)]
        shared["address"] += [(a, n) for a, c in ((x["address"], x["class"]) for x in v["addresses"]) if c == "public"]
        shared["network"] += [(c, n) for c in row["networks"]]
        shared["holder"] += [(h, n) for h in row["holders"]]
        if row["nameservers"]:
            shared["nameservers"].append((", ".join(sorted(row["nameservers"])), n))
        contacts += [((c["role"], c["email"]), n) for c in uniq]
    doc: dict = {"endpoints": per, "regions": regions, "note": REGION_NOTE, "city_note": CITY_NOTE, "truncated": {}}
    for k, ps in pairs.items():
        doc["by_" + k], cut = _count(ps)
        if cut:
            doc["truncated"]["by_" + k] = True
    groups = []
    for kind_, ps in shared.items():
        rows, _ = _count(ps)
        groups += [{"kind": kind_, "value": r["value"], "endpoints": r["endpoints"]} for r in rows if len(r["endpoints"]) > 1]
    groups.sort(key=lambda g: (-len(g["endpoints"]), ("address", "network", "nameservers", "holder").index(g["kind"]),
                               str(g["value"])))
    doc["shared"] = groups[:STATS_CAP]
    if len(groups) > STATS_CAP:
        doc["truncated"]["shared"] = True
    crow, cut = _count(contacts)
    doc["contacts"] = [{"role": r["value"][0], "email": r["value"][1], "endpoints": r["endpoints"]} for r in crow]
    if cut:
        doc["truncated"]["contacts"] = True
    return doc


def stats_status() -> tuple[dict | None, bool]:
    """(document, unreadable): the strict store read (review M5: an unreadable store is never an empty document)."""
    try:
        known = hstore.read()
    except Exception:  # noqa: BLE001 — locked past READ_TIMEOUT, a hot journal, damage
        return None, True
    try:
        return stats_doc(known), False
    except Exception:  # noqa: BLE001 — a reader for the GUI: never an exception
        return None, False
