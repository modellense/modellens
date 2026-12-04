# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""RDAP over HTTPS (v0.42.0): the IANA bootstrap (RFC 9224), the keyless client and the
allow-list readers of IP network and domain objects (RFC 9083).

Every GET goes through `ChatClient._http(..., follow=False, auth=False)` (plan-only, local-only, `after` records with
provider `rdap` and key alias `none`, progress), with no credential. A 3xx is followed only to a base listed in the same
bootstrap file kind (owner, M1: the one recorded exception to the redirect rule, for this keyless client only), at most
MAX_HOPS hops, each counted. Readers never raise on hostile input; they keep only 's allow-list: IP: network name,
CIDR, country, registration/last-changed dates and the holder (the `fn` of a `registrant` entity whose vCard `kind` is
`org`; when the network has no `country`, as at ARIN, the country of that same entity's vCard `adr`: its `cc` parameter,
else its country-name component or the last line of its `label` mapped through COUNTRY_NAMES, and nothing else of the
address); domain: the registrar entity's `fn`, dates, nameserver names and status. v0.47.0: role
mailboxes of org/group entities (`read_contacts`), the holder's city/region from the structured `adr` (`read_city`) and
origin AS numbers the reply carries (`read_asns`). Every string kept is scrubbed, escaped and cut to STR_MAX; lists to
LIST_MAX.
"""
from __future__ import annotations

import ipaddress
import os
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from .. import hooks
from ..detectors import endpoint as ep
from ..secrets import scrub

PROVIDER = "rdap"                 # review M5: what records and plans name instead of the endpoint's provider
KEY_ALIAS = "none"
MAX_HOPS = 3
MAX_REPLY = 512 * 1024
STR_MAX = 200
LIST_MAX = 16
ENTITY_DEPTH = 4                  # nested entities walked, at most
MAX_ENTITIES = 64
MAX_SERVICES = 4000               # bootstrap entries read, at most
REDIRECTS = (301, 302, 303, 307, 308)
KINDS = {"ipv4": "ipv4.json", "ipv6": "ipv6.json", "dns": "dns.json"}
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
CC_RE = re.compile(r"[A-Z]{2}")
# Fix after the owner's real run (F1): the country names a registry writes in an org's vCard `adr` (ARIN: the last
# component, or the last line of `label`), mapped to ISO 3166 alpha-2; matched after casefold and whitespace folding; any
# other name = no country (never guessed). ARIN's service region first, then a few common others.
COUNTRY_NAMES = {
    "united states": "US", "united states of america": "US", "usa": "US", "canada": "CA",
    "anguilla": "AI", "antigua and barbuda": "AG", "bahamas": "BS", "barbados": "BB", "bermuda": "BM",
    "cayman islands": "KY", "dominica": "DM", "grenada": "GD", "jamaica": "JM", "puerto rico": "PR",
    "saint kitts and nevis": "KN", "saint lucia": "LC", "saint vincent and the grenadines": "VC",
    "turks and caicos islands": "TC", "virgin islands, british": "VG", "british virgin islands": "VG",
    "virgin islands, u.s.": "VI", "u.s. virgin islands": "VI", "united states virgin islands": "VI",
    "saint pierre and miquelon": "PM", "united states minor outlying islands": "UM", "antarctica": "AQ",
    "heard island and mcdonald islands": "HM", "bouvet island": "BV",
    "united kingdom": "GB", "germany": "DE", "netherlands": "NL", "france": "FR", "ireland": "IE", "sweden": "SE",
    "switzerland": "CH", "japan": "JP", "singapore": "SG", "china": "CN", "hong kong": "HK", "australia": "AU",
    "india": "IN", "israel": "IL", "south korea": "KR", "korea, republic of": "KR", "taiwan": "TW", "brazil": "BR",
}
COUNTRY_SOURCES = ("network", "holder")
# v0.47.0: what the widened allow-list reads. READER is stored on every ip/domain row; a
# row of an older reader is not reused (its new fields were never read). v0.48.0 (backlog 194): 3, so rows stored by
# 0.47.0 (before 0.47.1's stricter mailbox and place-name rules) are asked again and rewritten on the next lookup.
READER = 3
CONTACT_ROLES = ("abuse", "administrative", "technical", "noc")
CONTACT_KINDS = ("org", "group")          # never `individual`; kind-less only for role `abuse` (review M4)
# review M4: a mailbox is a role mailbox only when a word of its local part (split on . - _ +) is one of these
ROLE_WORDS = frozenset({"abuse", "noc", "hostmaster", "security", "support", "admin", "ops", "network", "ipadmin", "dns",
                        "tech", "help", "info", "contact", "cert", "csirt", "soc", "peering", "domains", "registry",
                        "legal", "postmaster", "webmaster", "sysadmin", "netops", "ripe", "arin", "apnic", "lacnic",
                        "afrinic", "ncc"})
# v0.47.1 (backlog 191): words that may stand beside a role word without making the mailbox personal (`noc-team@`,
# `abuse-reports@`); every word of the local part must be a role word, one of these, or digits (`noc-2@`)
ROLE_FILLERS = frozenset({"team", "desk", "dept", "department", "center", "centre", "group", "mail", "mailbox",
                          "report", "reports", "request", "requests", "service", "services", "list", "dl", "ip",
                          "operations", "domain"})
# v0.47.1 (backlog 192): a city or region holding one of these words, a digit or a line break is street text, not kept
STREET_WORDS = frozenset({"street", "avenue", "ave", "suite", "floor", "building", "bldg", "boulevard", "blvd",
                          "strasse", "straße", "highway", "hwy"})   # never a word some place names hold
CONTACTS_MAX = 8
EMAIL_MAX = 254
CITY_MAX = 80
ASN_MAX = 8


class RdapError(RuntimeError):
    """One part of a lookup failed (its text is safe to print)."""


class RateLimited(RdapError):
    """A registry answered 429: its part of the run ends."""


class Referred(RdapError):
    """A redirect to a URL outside the bootstrap's bases (not followed)."""


class Budget(RdapError):
    """`--max-requests` (or the probe stage's maximum) is spent."""


class StageSpent(RdapError):
    """Fix round M1: the plan's maximum of one stage is spent; that part is not asked for the hosts left."""


def clean(v: Any, n: int = STR_MAX) -> str | None:
    """Scrub whole, then escape, then cut (the listing-paths rule); None for anything but a non-empty string."""
    if not isinstance(v, str) or not v.strip():
        return None
    return ep.escape_control(scrub(v.strip(), [os.environ.get("MODELLENS_API_KEY")]))[:n] or None


def _date(v: Any) -> str | None:
    if isinstance(v, str) and (m := DATE_RE.match(v.strip())):
        return m.group(0)
    return None


# ---------------------------------------------------------------- transport rules

def loopback_host(host: str | None) -> bool:
    h = (host or "").lower().rstrip(".")
    if h == "localhost":
        return True
    try:
        return ipaddress.ip_address(h.strip("[]")).is_loopback
    except ValueError:
        return False


def url_allowed(url: str, loopback_ok: bool) -> bool:
    """https without user info, query or fragment; http only to a loopback host while the test override is set (m3)."""
    try:
        u = urlsplit(url)
        u.port
    except ValueError:
        return False
    if u.username is not None or u.password is not None or not u.hostname or u.query or u.fragment:
        return False
    if u.scheme == "https":
        return True
    return u.scheme == "http" and loopback_ok and loopback_host(u.hostname)


# ---------------------------------------------------------------- bootstrap (RFC 9224)

def parse_bootstrap(doc: Any, kind: str, loopback_ok: bool) -> list[tuple[str, list[str]]]:
    """[(entry, [base URLs])] of a bootstrap file: entries are CIDRs (ipv4/ipv6) or lower-case labels (dns); bases
    that `url_allowed` refuses are dropped, each kept base ends with `/`. Raises RdapError on a malformed file."""
    if not isinstance(doc, dict) or not isinstance(doc.get("services"), list):
        raise RdapError(f"bootstrap {KINDS[kind]}: no services list")
    out = []
    for svc in doc["services"][:MAX_SERVICES]:
        if not (isinstance(svc, list) and len(svc) >= 2 and isinstance(svc[0], list) and isinstance(svc[1], list)):
            continue
        bases = [b if b.endswith("/") else b + "/" for b in svc[1][:LIST_MAX]
                 if isinstance(b, str) and len(b) <= 300 and url_allowed(b, loopback_ok)]
        if not bases:
            continue
        for e in svc[0][:MAX_SERVICES]:
            if not isinstance(e, str) or len(e) > 300:
                continue
            if kind == "dns":
                out.append((e.lower().strip(".").strip(), bases))
            else:
                try:
                    ipaddress.ip_network(e.strip(), strict=False)
                except ValueError:
                    continue
                out.append((e.strip(), bases))
    return out


def base_for_ip(services: list, addr: str) -> str | None:
    """The first base of the longest bootstrap prefix holding `addr`."""
    ip = ipaddress.ip_address(addr.split("%", 1)[0])
    best, best_len = None, -1
    for cidr, bases in services:
        net = ipaddress.ip_network(cidr, strict=False)
        if net.version == ip.version and ip in net and net.prefixlen > best_len:
            best, best_len = bases[0], net.prefixlen
    return best


def base_for_domain(services: list, name: str) -> str | None:
    """The first base of the longest label suffix of `name` the bootstrap lists."""
    labels = name.split(".")
    for i in range(len(labels)):
        suffix = ".".join(labels[i:])
        for entry, bases in services:
            if entry == suffix:
                return bases[0]
    return None


def all_bases(services: list) -> list[str]:
    return sorted({b for _, bases in services for b in bases})


def registry_of(base: str) -> str:
    """The registry a reply came from: its bootstrap base without the scheme (host, and path when there is one)."""
    u = urlsplit(base)
    return ((u.hostname or "").lower() + u.path.rstrip("/"))[:STR_MAX]


# ---------------------------------------------------------------- the client

class Client:
    """One keyless RDAP/bootstrap client for a lookup run: `get(url, bases, stage)` sends one GET (and follows at most
    MAX_HOPS redirects to a URL under one of `bases`), counted against `limit` and against the plan's maximum of its
    stage (`stage_limits`; fix round M1: a spent stage raises StageSpent, so that part is not asked for the hosts left and
    the run goes on); a registry that answered 429 is not asked again in this run, redirect hops included (m3). `pacer`
    wraps the transport (at least PACE seconds per registry host)."""

    def __init__(self, transport, progress, *, limit: int, pacer, loopback_ok: bool, stage_limits: dict | None = None):
        self.transport = pacer.wrap(transport or ep.requests_transport)
        self.progress, self.limit, self.loopback_ok = progress, int(limit), loopback_ok
        self.stage_limits = dict(stage_limits or {})
        self.sent = 0
        self.by_stage: dict[str, int] = {}
        self.limited: set[str] = set()
        self.cut: set[str] = set()           # stages that hit their planned maximum
        self.answered: str | None = None    # F3: the bootstrap base of the registry that gave the last reply

    def check(self, stage: str) -> None:
        """StageSpent when the plan's maximum of `stage` is spent (counts nothing; v0.43.2 A7: asked before a request
        that would need a bootstrap file first)."""
        cap = self.stage_limits.get(stage)
        if cap is not None and self.by_stage.get(stage, 0) >= cap:
            self.cut.add(stage)
            raise StageSpent(f"not asked: the plan's {stage} requests are spent (--max-requests)")

    def _count(self, stage: str) -> None:
        self.check(stage)
        if self.sent >= self.limit:
            raise Budget(f"at most {self.limit} requests")
        self.sent += 1
        self.by_stage[stage] = self.by_stage.get(stage, 0) + 1

    def spend(self, stage: str = "dns") -> None:
        """Count a non-HTTP unit (a DNS lookup) against the same budgets."""
        self._count(stage)

    def get(self, url: str, bases: list[str] | None, stage: str, registry: str | None = None) -> tuple[int, Any]:
        """`registry`: the bootstrap base the request is for (a 429 ends that registry's part of the run)."""
        hops = 0
        reg = registry_of(registry) if registry else None
        self.answered = registry
        while True:
            if reg is not None and reg in self.limited:
                raise RateLimited(f"{reg} answered 429 earlier in this run")
            if not url_allowed(url, self.loopback_ok):
                raise RdapError("refused: not an https URL" if hops == 0 else "referred outside the bootstrap")
            u = urlsplit(url)
            host = (u.hostname or "").lower()
            self._count(stage)
            c = ep.ChatClient(f"{u.scheme}://{u.netloc}", None, PROVIDER, None, self.transport, progress=self.progress)
            c._alias = KEY_ALIAS
            try:
                status, headers, data = c._http("GET", u.path or "/", None, stage, follow=False, url=url, auth=False,
                                                max_bytes=MAX_REPLY)
            except (hooks.PlanOnlyBreach, hooks.LocalOnlyBreach):
                raise
            except Exception as exc:  # noqa: BLE001 — a transport error fails this part only
                raise RdapError(f"transport: {type(exc).__name__}") from None
            if status == 429:
                self.limited.add(reg or host)
                raise RateLimited(f"{reg or host} answered 429 (its part of this run ends)")
            if status in REDIRECTS and bases is not None:
                loc = next((v for k, v in (headers or {}).items() if str(k).lower() == "location"), None)
                nxt = urljoin(url, loc) if isinstance(loc, str) and loc else None
                hop_base = next((b for b in bases if nxt and ep.prepared_under_base(b, nxt)), None)
                if hop_base is None:
                    raise Referred("referred outside the bootstrap")
                if hops >= MAX_HOPS:
                    raise Referred(f"more than {MAX_HOPS} redirects")
                url, hops, reg = nxt, hops + 1, registry_of(hop_base)     # m3: the hop's registry, checked above
                self.answered = hop_base
                continue
            if 300 <= status < 400:
                raise RdapError(f"HTTP {status}: redirect not followed")
            if isinstance(data, dict) and data.get("_truncated"):
                raise RdapError(f"reply over {MAX_REPLY // 1024} KiB")
            return status, data


def body_object(status: int, data: Any) -> dict:
    """A 200 JSON object, else RdapError."""
    if status != 200:
        raise RdapError(f"HTTP {status}")
    if not isinstance(data, dict) or "_text" in data:
        raise RdapError("not an RDAP JSON object (or nested too deeply)")
    return data


# ---------------------------------------------------------------- readers (allow-list only)

def _vcard(entity: dict) -> dict[str, str]:
    """`fn` and `kind` of an entity's vCard (nothing else is read)."""
    out: dict[str, str] = {}
    va = entity.get("vcardArray")
    if not (isinstance(va, list) and len(va) >= 2 and isinstance(va[1], list)):
        return out
    for prop in va[1][:64]:
        if isinstance(prop, list) and len(prop) >= 4 and prop[0] in ("fn", "kind") and isinstance(prop[3], str):
            out.setdefault(prop[0], prop[3])
    return out


def _country_name(v) -> str | None:
    """ISO alpha-2 for a country name of COUNTRY_NAMES, else None (the value itself is never kept)."""
    if not isinstance(v, str) or len(v) > 80:
        return None
    return COUNTRY_NAMES.get(" ".join(v.casefold().split()).rstrip("."))


def _adr_country(entity: dict) -> str | None:
    """F1: the country of an entity's vCard `adr` (jCard, RFC 7095): the `cc` parameter when it is ISO alpha-2, else the
    country-name component (the 7th), else the last line of the `label` parameter, each mapped through COUNTRY_NAMES.
    No other part of the address is read or kept."""
    va = entity.get("vcardArray")
    if not (isinstance(va, list) and len(va) >= 2 and isinstance(va[1], list)):
        return None
    for prop in va[1][:64]:
        if not (isinstance(prop, list) and len(prop) >= 4 and prop[0] == "adr"):
            continue
        params = prop[1] if isinstance(prop[1], dict) else {}
        cc = params.get("cc")
        if isinstance(cc, str) and CC_RE.fullmatch(cc.strip().upper()):
            return cc.strip().upper()
        val = prop[3]
        comp = val[6] if isinstance(val, list) and len(val) >= 7 else None
        if isinstance(comp, list):
            comp = next((x for x in reversed(comp[:8]) if isinstance(x, str) and x.strip()), None)
        if (code := _country_name(comp)) is not None:
            return code
        label = params.get("label")
        if isinstance(label, str) and len(label) <= 2000:
            last = next((ln for ln in reversed(label.splitlines()) if ln.strip()), None)
            if (code := _country_name(last)) is not None:
                return code
    return None


def _entities(obj: dict):
    """Every entity of `obj`, nested ones too, breadth-first, at most ENTITY_DEPTH deep and MAX_ENTITIES in all."""
    top = obj.get("entities")
    level, seen = [e for e in (top if isinstance(top, list) else [])[:MAX_ENTITIES] if isinstance(e, dict)], 0
    for _ in range(ENTITY_DEPTH):
        nxt = []
        for e in level:
            if seen >= MAX_ENTITIES:
                return
            seen += 1
            yield e
            nxt += [x for x in (e.get("entities") or [])[:MAX_ENTITIES] if isinstance(x, dict)] \
                if isinstance(e.get("entities"), list) else []
        level = nxt
        if not level:
            return


def _roles(e: dict) -> set[str]:
    r = e.get("roles")
    return {str(x).lower() for x in r[:16] if isinstance(x, str)} if isinstance(r, list) else set()


def _events(obj: dict) -> dict[str, str]:
    out: dict[str, str] = {}
    ev = obj.get("events")
    for e in (ev if isinstance(ev, list) else [])[:64]:
        if isinstance(e, dict) and isinstance(e.get("eventAction"), str):
            d = _date(e.get("eventDate"))
            if d:
                out.setdefault(e["eventAction"].lower(), d)
    return out


def _cidr(obj: dict) -> str | None:
    cidrs = obj.get("cidr0_cidrs")
    for c in (cidrs[:4] if isinstance(cidrs, list) else []):
        if isinstance(c, dict):
            pfx, n = c.get("v4prefix") or c.get("v6prefix"), c.get("length")
            if isinstance(pfx, str) and isinstance(n, int) and not isinstance(n, bool):
                try:
                    return str(ipaddress.ip_network(f"{pfx}/{n}", strict=False))
                except ValueError:
                    pass
    try:
        a, b = ipaddress.ip_address(str(obj.get("startAddress"))), ipaddress.ip_address(str(obj.get("endAddress")))
        return str(next(ipaddress.summarize_address_range(a, b)))
    except (ValueError, TypeError, StopIteration):
        return None


def read_ip(obj: dict, base: str) -> dict:
    """The allow-listed fields of an `ip network` object."""
    holder, holder_entity = None, None
    for e in _entities(obj):
        card = _vcard(e)
        if "registrant" in _roles(e) and str(card.get("kind", "")).lower() == "org":
            holder = clean(card.get("fn"))
            if holder:
                holder_entity = e
                break
    cc = obj.get("country")
    cc = cc.strip().upper() if isinstance(cc, str) else None
    cc = cc if cc and CC_RE.fullmatch(cc) else None
    source = "network" if cc else None
    if cc is None and holder_entity is not None:          # F1: ARIN puts the country only in the holder's address
        cc = _adr_country(holder_entity)
        source = "holder" if cc else None
    ev = _events(obj)
    city, city_region = read_city(holder_entity)
    return {"cidr": _cidr(obj), "name": clean(obj.get("name")), "holder": holder,
            "country": cc, "country_source": source, "registry": registry_of(base),
            "registered": ev.get("registration"), "last_changed": ev.get("last changed"),
            "city": city, "city_region": city_region, "asns": read_asns(obj), "contacts": read_contacts(obj),
            "reader": READER}


def _email(v: Any) -> str | None:
    """A role mailbox as written (lower-cased domain), or None: one `@`, a non-empty local part, a dot inside the domain,
    no whitespace or control character, at most EMAIL_MAX characters; a value `scrub` changes is dropped (never masked).
    Checked without a regex."""
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.lower().startswith("mailto:"):
        s = s[7:]
    if not s or len(s) > EMAIL_MAX or s.count("@") != 1 or any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F
                                                                for c in s):
        return None
    local, dom = s.split("@")
    if not local or "." not in dom.strip(".") or dom.startswith(".") or dom.endswith(".") or ".." in dom:
        return None
    s = f"{local}@{dom.lower()}"
    if scrub(s) != s:
        return None
    return ep.escape_control(s)


def role_mailbox(email: str) -> bool:
    """Review M4: a word of the local part is in ROLE_WORDS (`abuse@`, `noc-team@`, `ripe.abuse@`; never `jane.doe@`).
    v0.47.1 (backlog 191): and every other word is a ROLE_WORDS word, a ROLE_FILLERS word or digits, so a role word
    beside a name (`admin.jane@`, `jane-support@`) is not a role mailbox."""
    local = email.split("@", 1)[0].lower()
    for sep in ".-_+":
        local = local.replace(sep, " ")
    words = local.split()
    return (any(w in ROLE_WORDS for w in words)
            and all(w in ROLE_WORDS or w in ROLE_FILLERS or w.isdigit() for w in words))


def read_contacts(obj: dict) -> list[dict] | None:
    """v0.47.0 (review M4): role mailboxes: the `email` values of every entity (nested included) whose roles
    meet TACT_ROLES, whose vCard `kind` is TACT_KINDS (kind-less: role `abuse` only) and whose local part has a
    ROLE_WORDS word. [{role, email}] (one row per mailbox, its roles joined
    sorted), at most TACTS_MAX; None when there is none. Never a name, phone, address, remark or notice."""
    found: dict[str, set[str]] = {}
    for e in _entities(obj):
        roles = _roles(e) & set(CONTACT_ROLES)
        if not roles:
            continue
        va = e.get("vcardArray")
        if not (isinstance(va, list) and len(va) >= 2 and isinstance(va[1], list)):
            continue
        props = [p for p in va[1][:64] if isinstance(p, list) and len(p) >= 4]
        kind = next((p[3] for p in props if p[0] == "kind" and isinstance(p[3], str)), None)
        kind = kind.strip().lower() if isinstance(kind, str) else None
        if not (kind in CONTACT_KINDS or (kind is None and "abuse" in roles)):
            continue
        for p in props:
            if p[0] == "email" and (m := _email(p[3])) is not None and role_mailbox(m):
                found.setdefault(m, set()).update(roles)
    if not found:
        return None
    rows = [{"role": ",".join(sorted(r)), "email": m} for m, r in found.items()]
    rows.sort(key=lambda x: (CONTACT_ROLES.index(x["role"].split(",")[0]), x["email"]))
    return rows[:CONTACTS_MAX]


def read_city(entity: dict | None) -> tuple[str | None, str | None]:
    """v0.47.0: (city, region) of the address holder's vCard `adr`: structured components 3 (locality) and 4
    (region) only. Never the street (0-2), the postcode (5), the country component or the `label` parameter."""
    if not isinstance(entity, dict):
        return None, None
    va = entity.get("vcardArray")
    if not (isinstance(va, list) and len(va) >= 2 and isinstance(va[1], list)):
        return None, None
    for prop in va[1][:64]:
        if not (isinstance(prop, list) and len(prop) >= 4 and prop[0] == "adr" and isinstance(prop[3], list)):
            continue
        val = prop[3]

        def comp(i):
            x = val[i] if len(val) > i else None
            if isinstance(x, list):
                x = next((y for y in x[:4] if isinstance(y, str) and y.strip()), None)
            return clean(x.strip(), CITY_MAX) if isinstance(x, str) and x.strip() and place_name(x) else None
        city, region = comp(3), comp(4)
        if city or region:
            return city, region
    return None, None


def place_name(text: str) -> bool:
    """v0.47.1 (backlog 192): a locality/region component that looks like a place name: no digit, no line break or
    other control character, no STREET_WORDS word (words split on anything but letters), at most 6 words. Street text
    a registry put there is dropped whole (never cut down to a part)."""
    if any(c.isdigit() or ord(c) < 32 or 0x7f <= ord(c) < 0xa0 for c in text):
        return False
    words = "".join(c.lower() if c.isalpha() else " " for c in text).split()
    return bool(words) and len(words) <= 6 and not any(w in STREET_WORDS for w in words)


def read_asns(obj: dict) -> list[int] | None:
    """v0.47.0: origin AS numbers only when the reply carries them: a top-level key whose lower-case name ends
    with `originautnums` (ARIN `arin_originas0_originautnums`) holding integers 1-4294967295; sorted, at most ASN_MAX."""
    out: set[int] = set()
    for k, v in list(obj.items())[:256]:
        if isinstance(k, str) and k.lower().endswith("originautnums") and isinstance(v, list):
            out.update(x for x in v[:64] if isinstance(x, int) and not isinstance(x, bool) and 1 <= x <= 4294967295)
    return sorted(out)[:ASN_MAX] or None


def ldh(v: Any) -> str | None:
    return v.strip().rstrip(".").lower() if isinstance(v, str) and v.strip() else None


def read_domain(obj: dict) -> dict:
    """The allow-listed fields of a `domain` object (registrar `fn`; v0.47.0: role mailboxes, `read_contacts`; never a
    registrant/admin/tech person)."""
    registrar = None
    for e in _entities(obj):
        if "registrar" in _roles(e):
            registrar = clean(_vcard(e).get("fn"))
            if registrar:
                break
    ns = obj.get("nameservers")
    names = [clean(ldh(n.get("ldhName")), 253) for n in (ns if isinstance(ns, list) else [])[:LIST_MAX]
             if isinstance(n, dict)]
    st = obj.get("status")
    status = [clean(s, 60) for s in (st if isinstance(st, list) else [])[:LIST_MAX]]
    ev = _events(obj)
    return {"ldh_name": clean(ldh(obj.get("ldhName")), 253), "registrar": registrar, "created": ev.get("registration"),
            "expires": ev.get("expiration"), "nameservers": [n for n in names if n] or None,
            "status": [s for s in status if s] or None, "contacts": read_contacts(obj), "reader": READER}
