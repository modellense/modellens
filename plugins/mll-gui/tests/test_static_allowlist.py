# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Filip Palian
"""G11 (plan mll-gui 0.2.0 §3.2): static files from an explicit allow-list only; unknown names, `..`, encoded dots and
encoded slashes are 404; every served file carries the security headers (CSP unchanged)."""
import pytest

from mll_gui import server


@pytest.mark.parametrize("path", ["/", "/index.html", "/app.css",
                                  *[f"/{n}" for n in (*server.HEAD_SCRIPTS, *server.SCRIPTS)]])
def test_every_served_file_has_the_headers(gui, path):
    st, hs, body = gui.get(path)
    assert st == 200 and body
    assert hs["content-security-policy"] == server.CSP == \
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    for k, v in server.HEADERS.items():
        assert hs[k.lower()] == v
    if path.endswith(".js"):
        assert hs["content-type"].startswith("text/javascript")


@pytest.mark.parametrize("path", ["/app.js", "/nope.js", "/static/core.js", "/../server.py", "/%2e%2e/server.py",
                                  "/core.js%2f..%2fserver.py", "/%2fetc%2fpasswd", "/tab_modify.js/..", "/.%2e/x",
                                  "/core.js/", "/CORE.JS", "/server.py", "/__init__.py", "/tests/js/load.js",
                                  "/core.js%00", "/core.js?x=/../server.py#"])
def test_unknown_or_traversing_names_404(gui, path):
    st, hs, body = gui.get(path)
    if "?" in path:                       # a query does not change the file: the allow-listed one is served
        assert st == 200
        return
    assert st == 404, path
    assert b"import" not in body and hs["content-security-policy"] == server.CSP
