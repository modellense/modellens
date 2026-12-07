# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.52.0: TLS certificate details read from the connection a request already opens.

`TLSAdapter` mounts on a requests `Session`: its HTTPS pool's connection class records the facts of each new connection
in a thread-local right after `connect` (no second connection, no extra request, verification unchanged). Proxied
requests use urllib3's default pools and record nothing. Reading a fact never fails a request (m6)."""
from __future__ import annotations

import hashlib
import threading
from datetime import datetime, timezone
from typing import Any

FIELD = "deployment.tls"
SOURCE = "measure:tls"
CONFIDENCE = 0.5
TEXT_MAX = 200
SAN_MAX = 16

_TLS = threading.local()


def clear() -> None:
    _TLS.last = None


def last() -> dict | None:
    """The facts of the last TLS connection this thread opened since `clear()`, or None."""
    return getattr(_TLS, "last", None)


def clean(v: Any) -> str | None:
    """Server-supplied text: scrub whole, escape, cut (the API-text rule)."""
    if v is None:
        return None
    from . import secrets
    from .detectors.endpoint import escape_control
    return escape_control(secrets.scrub(str(v)))[:TEXT_MAX]


def _names(rdn_seq: Any) -> dict:
    out: dict[str, str | None] = {"cn": None, "o": None}
    try:
        for rdn in rdn_seq or ():
            for k, v in rdn:
                if k == "commonName" and out["cn"] is None:
                    out["cn"] = clean(v)
                elif k == "organizationName" and out["o"] is None:
                    out["o"] = clean(v)
    except Exception:          # a malformed shape: nothing from it
        return {"cn": None, "o": None}
    return out


def _date(v: Any) -> str | None:
    try:
        import ssl
        return datetime.fromtimestamp(ssl.cert_time_to_seconds(str(v)), timezone.utc).date().isoformat()
    except Exception:
        return None


def _try(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def facts(sock: Any, scheme: str = "https", host: str | None = None, port: int | None = None) -> dict:
    """T2: the facts of one TLS socket, each read on its own (a failing piece is None, never raised)."""
    cert = _try(lambda: sock.getpeercert()) or {}
    der = _try(lambda: sock.getpeercert(True))
    ciph = _try(lambda: sock.cipher()) or (None, None, None)
    chain = _try(lambda: sock.get_verified_chain()) if hasattr(sock, "get_verified_chain") else None
    sans_raw = cert.get("subjectAltName") if isinstance(cert, dict) else None
    sans = []
    if isinstance(sans_raw, (list, tuple)):
        for item in sans_raw:
            if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] in ("DNS", "IP Address"):
                sans.append(item[1])
    return {
        "scheme": scheme, "host": clean(host), "port": port,
        "version": clean(_try(lambda: sock.version())),
        "cipher": clean(ciph[0] if isinstance(ciph, tuple) and ciph else None),
        "bits": ciph[2] if isinstance(ciph, tuple) and len(ciph) > 2 and isinstance(ciph[2], int) else None,
        "subject": _names(cert.get("subject")) if isinstance(cert, dict) else {"cn": None, "o": None},
        "issuer": _names(cert.get("issuer")) if isinstance(cert, dict) else {"cn": None, "o": None},
        "san": [clean(s) for s in sans[:SAN_MAX]],
        "san_count": len(sans),
        "not_before": _date(cert.get("notBefore")) if isinstance(cert, dict) and cert.get("notBefore") else None,
        "not_after": _date(cert.get("notAfter")) if isinstance(cert, dict) and cert.get("notAfter") else None,
        "serial": clean(cert.get("serialNumber")) if isinstance(cert, dict) else None,
        "sha256": hashlib.sha256(der).hexdigest() if isinstance(der, (bytes, bytearray)) and der else None,
        "chain": len(chain) if isinstance(chain, (list, tuple)) else None,
    }


def _recording_classes():
    """(pool class) whose connections record facts, or None when urllib3's layout lacks the hooks (m2)."""
    try:
        from urllib3.connection import HTTPSConnection
        from urllib3.connectionpool import HTTPSConnectionPool
    except Exception:
        return None
    if not hasattr(HTTPSConnectionPool, "ConnectionCls") or not hasattr(HTTPSConnection, "connect"):
        return None

    class RecordingHTTPSConnection(HTTPSConnection):
        def connect(self):
            super().connect()                      # a connect failure propagates exactly as before (m6)
            try:
                _TLS.last = facts(self.sock, "https", getattr(self, "host", None), getattr(self, "port", None))
            except Exception:
                pass

    class RecordingHTTPSConnectionPool(HTTPSConnectionPool):
        ConnectionCls = RecordingHTTPSConnection

    return RecordingHTTPSConnectionPool


def adapter():
    """A requests HTTPAdapter recording TLS facts (its own pool manager only, never urllib3's module dict: m1), or a
    plain HTTPAdapter when the hooks are missing."""
    from requests.adapters import HTTPAdapter
    pool = _recording_classes()

    class TLSAdapter(HTTPAdapter):
        def init_poolmanager(self, *a, **kw):
            super().init_poolmanager(*a, **kw)
            pm = getattr(self, "poolmanager", None)
            classes = getattr(pm, "pool_classes_by_scheme", None)
            if pool is not None and isinstance(classes, dict):
                pm.pool_classes_by_scheme = {**classes, "https": pool}
    return TLSAdapter()


def session():
    import requests
    s = requests.Session()
    s.mount("https://", adapter())
    return s


def evidence(value: dict, measured_at: str):
    from .schemas import Evidence
    v = {k: val for k, val in value.items() if k not in ("scheme", "host", "port")}
    v["measured_at"] = measured_at
    return Evidence(field=FIELD, value=v, confidence=CONFIDENCE, source=SOURCE,
                    note="read from the TLS handshake of the probe's own requests (evidence only)")


def line(value: Any, evidence_mode: bool = False) -> list[str]:
    """`show`'s line (T5), or [] for a profile without the field."""
    if not isinstance(value, dict):
        return []
    from .detectors.endpoint import escape_control as esc

    def s(x):
        return esc(str(x)) if x is not None else "?"

    def who(d):
        d = d if isinstance(d, dict) else {}
        out = f"CN={s(d.get('cn'))}"
        return out + (f" (O={s(d.get('o'))})" if d.get("o") else "")
    parts = [s(value.get("version")), s(value.get("cipher")),
             f"cert {who(value.get('subject'))} by {who(value.get('issuer'))}",
             f"valid {s(value.get('not_before'))} to {s(value.get('not_after'))}"]
    if value.get("sha256"):
        parts.append(f"sha256 {s(value.get('sha256'))[:16]}…")
    na, at = value.get("not_after"), str(value.get("measured_at") or "")[:10]
    if isinstance(na, str) and at and na < at:
        parts.append("(expired when measured)")
    others = value.get("others")
    if isinstance(others, int) and others > 0:
        parts.append(f"{others} other certificate{'' if others == 1 else 's'} seen this run")
    lines = [f"  tls: {' · '.join(parts)} (evidence only, {s(at or None)})"]
    if evidence_mode:
        san = value.get("san") if isinstance(value.get("san"), list) else []
        n = value.get("san_count")
        more = f" (+{n - len(san)} more)" if isinstance(n, int) and n > len(san) else ""
        lines.append(f"    san: {', '.join(s(x) for x in san) or 'none'}{more}")
        lines.append(f"    chain: {s(value.get('chain'))} certificate(s) verified")
    return lines
