# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""v0.52.0 (with its revisions): TLS certificate details read from the connections a probe already
opens. Loopback only: the stub serves TLS with a certificate generated here by the `openssl` CLI (required, never
skipped: expected_skips.txt stays exact)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import ssl
import subprocess
import sys
from pathlib import Path

import pytest
from click.testing import CliRunner

from modellens import cli, refine, schemas, tlsinfo
from modellens.detectors import endpoint as ep
from modellens.schemas import Evidence, Target

ROOT = Path(__file__).resolve().parent.parent
MODEL = "qwen2.5-0.5b-instruct"
CLEAR = ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE", "SSL_CERT_DIR", "HTTPS_PROXY", "https_proxy",
         "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy")


def make_cert(folder: Path, cn: str = "localhost", org: str = "MLL Test") -> tuple[Path, Path, str]:
    """A self-signed P-256 certificate with SAN DNS:localhost, IP:127.0.0.1; returns cert, key and the
    leaf DER's sha256."""
    openssl = shutil.which("openssl")
    assert openssl, "the openssl CLI is required by the v0.52.0 tests"
    folder.mkdir(parents=True, exist_ok=True)
    cert, key = folder / "c.pem", folder / "k.pem"
    subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                    "-keyout", str(key), "-out", str(cert), "-days", "30", "-subj", f"/CN={cn}/O={org}",
                    "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"],
                   check=True, capture_output=True, timeout=60)
    der = ssl.PEM_cert_to_DER_cert(cert.read_text())
    return cert, key, hashlib.sha256(der).hexdigest()


def start_stub(tmp: Path, cert: Path | None = None, key: Path | None = None):
    counts = tmp / f"counts-{os.urandom(4).hex()}.json"
    args = [sys.executable, str(ROOT / "scripts" / "test_server.py"), "--backend", "stub", "--count-file", str(counts)]
    if cert:
        args += ["--tls-cert", str(cert), "--tls-key", str(key)]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = p.stdout.readline()
    assert line.startswith("PORT "), line
    return p, int(line.split()[1]), counts


def stop(p):
    p.terminate()
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()


def env_for(tmp: Path, bundle: Path | None) -> dict:
    tmp.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("MODELLENS_") and k not in CLEAR}
    env.update({"MODELLENS_HOME": str(tmp / "home"), "MODELLENS_DB": str(tmp / "x.db"), "MODELLENS_PLUGINS": "none",
                "NO_PROXY": "*", "MODELLENS_REFDATA_SNAPSHOT": "", "HOME": str(tmp)})
    if bundle:
        env["REQUESTS_CA_BUNDLE"] = str(bundle)
    return env


def mll(env, *args, check=True):
    r = subprocess.run([sys.executable, "-m", "modellens.cli", *args], env=env, capture_output=True, text=True,
                       timeout=180)
    if check:
        assert r.returncode == 0, r.stderr[-2000:]
    return r


def probe(env, url):
    return mll(env, "probe", url, "--model", MODEL, "--no-guardrails", "-q", check=False)


def profile(env) -> dict:
    import sqlite3
    con = sqlite3.connect(env["MODELLENS_DB"])
    ((pid,),) = con.execute("SELECT id FROM profiles").fetchall()
    con.close()
    return json.loads(mll(env, "show", pid, "--format", "json").stdout), pid


# ---------------------------------------------------------------- AT1, AT2: the facts (pure)
class Sock:
    def __init__(self, cert=None, der=b"\x30\x03abc", chain=("a", "b"), version="TLSv1.3",
                 cipher=("TLS_AES_256_GCM_SHA384", "TLSv1.3", 256), broken=()):
        self._c, self._d, self._ch, self._v, self._ci, self._b = cert, der, chain, version, cipher, set(broken)

    def getpeercert(self, binary_form=False):
        if "cert" in self._b:
            raise ValueError("broken")
        return self._d if binary_form else self._c

    def version(self):
        if "version" in self._b:
            raise OSError("x")
        return self._v

    def cipher(self):
        return self._ci

    def get_verified_chain(self):
        if "chain" in self._b:
            raise ssl.SSLError("x")
        return list(self._ch)


CERT = {"subject": ((("commonName", "api.example.com"),), (("organizationName", "Example Inc"),)),
        "issuer": ((("commonName", "WE1"),), (("organizationName", "Google Trust Services"),)),
        "subjectAltName": (("DNS", "api.example.com"), ("DNS", "*.example.com"), ("IP Address", "1.2.3.4"),
                           ("email", "x@example.com")),
        "notBefore": "Nov  1 00:00:00 2026 GMT", "notAfter": "Jan 30 23:59:59 2027 GMT", "serialNumber": "0A1B"}


def test_at1_facts_shape():
    f = tlsinfo.facts(Sock(CERT), "https", "api.example.com", 443)
    assert f["version"] == "TLSv1.3" and f["cipher"] == "TLS_AES_256_GCM_SHA384" and f["bits"] == 256
    assert f["subject"] == {"cn": "api.example.com", "o": "Example Inc"}
    assert f["issuer"] == {"cn": "WE1", "o": "Google Trust Services"}
    assert f["san"] == ["api.example.com", "*.example.com", "1.2.3.4"] and f["san_count"] == 3   # email not taken
    assert (f["not_before"], f["not_after"], f["serial"]) == ("2026-11-01", "2027-01-30", "0A1B")
    assert f["sha256"] == hashlib.sha256(b"\x30\x03abc").hexdigest() and f["chain"] == 2
    assert (f["scheme"], f["host"], f["port"]) == ("https", "api.example.com", 443)


def test_at1_a_broken_piece_is_none_only_for_itself():
    f = tlsinfo.facts(Sock(CERT, broken={"version", "chain"}))
    assert f["version"] is None and f["chain"] is None and f["subject"]["cn"] == "api.example.com"
    g = tlsinfo.facts(Sock(None, der=None, cipher=None, broken={"cert"}))
    assert g["subject"] == {"cn": None, "o": None} and g["sha256"] is None and g["cipher"] is None
    assert g["san"] == [] and g["san_count"] == 0
    h = tlsinfo.facts(Sock({"subject": "garbage", "notAfter": "not a date"}))
    assert h["subject"] == {"cn": None, "o": None} and h["not_after"] is None
    no_chain = type("S", (), {"getpeercert": lambda s, b=False: {}, "version": lambda s: "TLSv1.2",
                              "cipher": lambda s: None})()                 # m2: no get_verified_chain (< 3.13)
    assert tlsinfo.facts(no_chain)["chain"] is None


def test_at2_adversarial_strings_escaped_scrubbed_cut():
    key = "sk-" + "A1b2C3d4" * 6
    bad = {"subject": ((("commonName", "\x1b[31mevil\x07\n" + "x" * 500),), (("organizationName", key),)),
           "subjectAltName": tuple(("DNS", f"h{i}." + "y" * 700) for i in range(500))}
    f = tlsinfo.facts(Sock(bad))
    cn = f["subject"]["cn"]
    assert "\x1b" not in cn and "\x07" not in cn and "\n" not in cn and len(cn) <= tlsinfo.TEXT_MAX
    assert key not in (f["subject"]["o"] or "")
    assert len(f["san"]) == tlsinfo.SAN_MAX and f["san_count"] == 500
    assert all(len(s) <= tlsinfo.TEXT_MAX for s in f["san"])


# ---------------------------------------------------------------- AT13: never another call's facts
def test_at13_stale_facts_never_reach_a_fake_probe():
    tlsinfo._TLS.last = {"scheme": "https", "host": "api.openai.com", "port": 443, "sha256": "ab" * 32}
    seen = []

    def fake(method, url, headers, body, **kw):
        seen.append(tlsinfo.last())
        return 200, {}, {"data": [{"id": "gpt-4o"}]}
    c = ep.ChatClient("https://api.openai.com/v1", "gpt-4o", "openai", None, fake)
    c._http("GET", "/models", None)
    assert seen == [None] and c.tls is None and c.tls_seen == set()


def test_at13_facts_kept_only_for_the_base_origin():
    def transport_with(f):
        def t(method, url, headers, body, **kw):
            tlsinfo._TLS.last = f
            return 200, {}, {"data": []}
        return t
    base = "https://api.example.com/v1"
    other = {"scheme": "https", "host": "elsewhere.example", "port": 443, "sha256": "cd" * 32}
    c = ep.ChatClient(base, "m", "openai", None, transport_with(other))
    c._http("GET", "/models", None)
    assert c.tls is None
    same = {"scheme": "https", "host": "API.example.com", "port": 443, "sha256": "ef" * 32}
    c = ep.ChatClient(base, "m", "openai", None, transport_with(same))
    c._http("GET", "/models", None)
    c._http("GET", "/models", None)
    assert c.tls["sha256"] == "ef" * 32 and c.tls_seen == {"ef" * 32}
    dot = {"scheme": "https", "host": "bücher.example", "port": 443, "sha256": "12" * 32}   # review m1
    c3 = ep.ChatClient("https://BÜCHER.example./v1", "m", "openai", None, transport_with(dot))
    c3._http("GET", "/models", None)
    assert c3.tls is not None
    c2 = ep.ChatClient("http://api.example.com/v1", "m", "openai", None, transport_with(same))
    c2._http("GET", "/models", None)
    assert c2.tls is None                                    # a plain http base keeps nothing


def test_m2_missing_hooks_fall_back_to_a_plain_adapter(monkeypatch):
    monkeypatch.setattr(tlsinfo, "_recording_classes", lambda: None)
    a = tlsinfo.adapter()
    a.init_poolmanager(1, 1)
    from urllib3.connectionpool import HTTPSConnectionPool
    assert a.poolmanager.pool_classes_by_scheme["https"] is HTTPSConnectionPool


def test_m1_urllib3_module_dict_untouched():
    import urllib3.poolmanager as pm
    before = dict(pm.pool_classes_by_scheme)
    s = tlsinfo.session()
    s.close()
    a = tlsinfo.adapter()
    assert pm.pool_classes_by_scheme == before
    assert a.poolmanager.pool_classes_by_scheme["https"] is not before["https"]


# ---------------------------------------------------------------- AT3-AT6, AT8: real loopback TLS
@pytest.fixture
def tls_stub(tmp_path):
    cert, key, digest = make_cert(tmp_path / "pki")
    p, port, counts = start_stub(tmp_path, cert, key)
    yield cert, key, digest, port, counts
    stop(p)


def test_at3_at4_probe_stores_tls_with_one_connection_per_request(tmp_path, tls_stub):
    cert, key, digest, port, counts = tls_stub
    env = env_for(tmp_path, cert)
    r = probe(env, f"https://localhost:{port}/v1")
    assert r.returncode == 0, r.stderr[-2000:]
    doc, pid = profile(env)
    t = doc["fields"]["deployment.tls"]["value"]
    assert t["version"] in ("TLSv1.3", "TLSv1.2") and t["cipher"] and t["sha256"] == digest
    assert t["subject"]["cn"] == "localhost" and t["issuer"]["o"] == "MLL Test" and "localhost" in t["san"]
    assert "scheme" not in t and "host" not in t and t["measured_at"]
    c = json.loads(counts.read_text())
    assert c["requests"] > 0 and c["connections"] == c["requests"]       # AT4: never a second connection
    out = mll(env, "show", pid).stdout
    line = [ln for ln in out.splitlines() if ln.startswith("  tls: ")]
    assert len(line) == 1 and "CN=localhost" in line[0] and digest[:16] in line[0] and "evidence only" in line[0]
    assert "san:" not in out
    ev = mll(env, "show", pid, "--evidence").stdout
    assert "    san: localhost, 127.0.0.1" in ev and "    chain: " in ev


def test_at4_same_requests_as_plain_http(tmp_path, tls_stub):
    cert, key, digest, port, counts = tls_stub
    env = env_for(tmp_path / "a", cert)
    assert probe(env, f"https://localhost:{port}/v1").returncode == 0
    https = json.loads(counts.read_text())
    p, hport, hcounts = start_stub(tmp_path)
    try:
        env2 = env_for(tmp_path / "b", None)
        r = probe(env2, f"http://127.0.0.1:{hport}/v1")
        assert r.returncode == 0
        plain = json.loads(hcounts.read_text())
        doc, _ = profile(env2)
        assert "deployment.tls" not in doc["fields"]                       # AT6: plain http stores none
    finally:
        stop(p)
    assert https["requests"] == plain["requests"]


def test_at5_verification_stays_on(tmp_path, tls_stub):
    cert, key, digest, port, counts = tls_stub
    env = env_for(tmp_path, None)                                   # no bundle: the self-signed cert is refused
    r = probe(env, f"https://localhost:{port}/v1")
    assert r.returncode != 0 and "SSL" in (r.stderr + r.stdout)
    db = Path(env["MODELLENS_DB"])
    if db.exists():
        import sqlite3
        con = sqlite3.connect(db)
        rows = con.execute("SELECT data FROM profiles").fetchall()
        con.close()
        assert all("measure:tls" not in str(r0) for r0 in rows)


def test_at6_two_certificates_give_their_own_digests(tmp_path, tls_stub):
    cert, key, digest, port, counts = tls_stub
    env = env_for(tmp_path, cert)
    probe(env, f"https://localhost:{port}/v1")
    cert2, key2, digest2 = make_cert(tmp_path / "pki2")
    p, port2, _ = start_stub(tmp_path, cert2, key2)
    try:
        # the same location: restart on the old port is racy, so compare through a second profile's view instead
        env_b = dict(env, REQUESTS_CA_BUNDLE=str(cert2))
        probe(env_b, f"https://localhost:{port2}/v1")
    finally:
        stop(p)
    import sqlite3
    con = sqlite3.connect(env["MODELLENS_DB"])
    ids = [r[0] for r in con.execute("SELECT id FROM profiles ORDER BY created_at")]
    con.close()
    docs = [json.loads(mll(env, "show", i, "--format", "json").stdout)["fields"]["deployment.tls"]["value"]["sha256"]
            for i in ids]
    assert docs == [digest, digest2]


def test_at6_upsert_keeps_tls_without_new_facts_and_replaces_with_new(lens_tmp):
    lens = lens_tmp
    t = Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m", api_style="openai")
    one = tlsinfo.evidence({"sha256": "aa" * 32, "version": "TLSv1.3"}, "2026-12-07T00:00:00+00:00")
    p = lens._upsert(t, [Evidence(field="identity.name", value="m", confidence=0.5, source="probe:x"), one])
    p = lens._upsert(t, [Evidence(field="identity.name", value="m", confidence=0.5, source="probe:x")])
    assert p.get("deployment.tls")["sha256"] == "aa" * 32                  # M2: kept
    two = tlsinfo.evidence({"sha256": "bb" * 32}, "2026-12-08T00:00:00+00:00")
    p = lens._upsert(t, [two])
    assert p.get("deployment.tls")["sha256"] == "bb" * 32
    assert sum(1 for e in p.evidence if e.source == tlsinfo.SOURCE) == 1


@pytest.fixture
def lens_tmp(tmp_path, monkeypatch):
    monkeypatch.setenv("MODELLENS_HOME", str(tmp_path / "home"))
    from modellens.service import ModelLens
    lens = ModelLens(str(tmp_path / "db.sqlite"))
    yield lens
    lens.close()


# ---------------------------------------------------------------- AT7, AT8, AT10: refine, show, drift
def test_at7_refine_refuses_set_and_unset(lens_tmp, tmp_path):
    t = Target(kind="endpoint", location="https://api.example.com/v1", model_hint="m", api_style="openai")
    p = lens_tmp._upsert(t, [tlsinfo.evidence({"sha256": "aa" * 32}, "2026-12-07T00:00:00+00:00")])
    lens_tmp.close()
    for args in (["--set", "deployment.tls=x"], ["--unset", "deployment.tls"]):
        r = CliRunner().invoke(cli.main, ["--db", str(tmp_path / "db.sqlite"), "refine", p.id, *args])
        assert r.exit_code == 2, r.output
    assert refine.TLS in refine.MEASURED_ONLY and "deployment.tls" in refine.LATEST_WINS
    assert "deployment.tls" in schemas.PROFILE_FIELDS and ("deployment", "tls") in cli.SKIP_IN_TABLE


def test_at8_line_shapes():
    v = {"version": "TLSv1.3", "cipher": "C", "subject": {"cn": "a", "o": None}, "issuer": {"cn": "b", "o": "O"},
         "not_before": "2026-01-01", "not_after": "2026-06-01", "sha256": "f" * 64, "measured_at": "2026-12-07T01:00:00",
         "others": 2, "san": ["a"], "san_count": 20, "chain": None}
    (ln,) = tlsinfo.line(v)
    assert ln.startswith("  tls: TLSv1.3 · C · cert CN=a by CN=b (O=O) · valid 2026-01-01 to 2026-06-01 · sha256 ffff")
    assert "(expired when measured)" in ln and "2 other certificates seen this run" in ln
    ev = tlsinfo.line(v, True)
    assert ev[1] == "    san: a (+19 more)" and ev[2] == "    chain: ? certificate(s) verified"
    assert tlsinfo.line(None) == [] and tlsinfo.line("x") == []


def test_at10_drift_never_compares_tls():
    """v0.55.0 (owner roadmap 227): only the issuer and subject organisation names are drift signals
    (profile-level, `drift.cert_values`); the fingerprint, serial, dates, protocol and cipher never are."""
    from modellens import drift
    assert all("tls" not in s for sigs in drift.STAGES.values() for s in (sigs if isinstance(sigs, (list, tuple)) else [sigs]))
    assert "tls" not in drift.SEVERITY
    v = drift.cert_values({"subject": {"cn": "a", "o": "S"}, "issuer": {"cn": "b", "o": "I"}, "sha256": "x",
                           "serial": "1", "not_after": "2027-01-01", "version": "TLSv1.3", "cipher": "c"})
    assert v == {"certificate subject": "S", "certificate issuer": "I"}


# ---------------------------------------------------------------- M3: the transport keeps its settings
def test_m3_transport_settings_through_the_session_seam(monkeypatch):
    seen = {}

    class R:
        status_code, headers = 200, {"Content-Type": "application/json"}
        raw = type("Raw", (), {"stream": lambda self, n, decode_content=True: iter([b"{}"])})()

        def close(self):
            pass

    class S:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            seen["closed"] = True

        def request(self, method, url, **kw):
            seen.update(kw, method=method, url=url)
            return R()
    monkeypatch.setattr(ep, "_session", lambda: S())
    status, _, data = ep.requests_transport("GET", "https://h.example/v1/models", {"a": "b"}, None)
    assert status == 200 and data == {} and seen["closed"]
    assert seen["auth"] is ep._no_netrc and seen["timeout"] == 90 and seen["allow_redirects"] is False
    assert seen["stream"] is True and "verify" not in seen and "proxies" not in seen


# ---------------------------------------------------------------- AT9: plan only opens no connection
def test_at9_plan_only_opens_no_connection(tmp_path, tls_stub):
    cert, key, digest, port, counts = tls_stub
    env = env_for(tmp_path, cert)
    r = mll(env, "probe", f"https://localhost:{port}/v1", "--model", MODEL, "--no-guardrails",
            "--plan-only")
    assert "plan only: nothing was sent" in r.stdout + r.stderr and "tls" not in (r.stdout + r.stderr).lower()
    assert json.loads(counts.read_text()) == {"connections": 0, "requests": 0}
