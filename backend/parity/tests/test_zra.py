"""ZRA endpoints with the local UAT gate closed: the parity stack's normal setup, and production's.

api/_handlers/zra.js: every UAT route answers exactly the router's 404 unless ZRA_UAT_MODE and
ZRA_UAT_SMOKE_ENABLED are "true", NODE_ENV is development or test, it isn't Vercel, and the TCP
peer is loopback. The public application look-up also needs ZRA_APPLICATION_LOOKUP_ENABLED.
With PARITY_ZRA_UAT=1 (a backend started for test_zra_uat.py) these tests are skipped.
"""

import pytest

from tests import _partners_helpers as h

pytestmark = pytest.mark.skipif(h.zra_uat_mode(), reason="PARITY_ZRA_UAT=1: the backend runs with the ZRA UAT gate open (see test_zra_uat.py)")

AUTH = {"baseUrl": "https://zra.example.test", "apiKey": "k", "username": "u", "password": "p"}
LOOKUP = {"lookupType": "NRC", "lookupValue": "123456/10/1"}


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("GET", "/api/v1/zra/docs", None),
        ("GET", "/api/v1/zra/assets/swagger-ui.css", None),
        ("GET", "/api/v1/zra/assets/not-an-asset.js", None),
        ("GET", "/api/v1/zra/openapi.json", None),
        ("POST", "/api/v1/zra/authenticate", AUTH),
        ("POST", "/api/v1/zra/authenticate", {}),
        ("POST", "/api/v1/zra/lookup", LOOKUP),
        ("POST", "/api/v1/zra/lookup", {}),
    ],
)
def test_uat_routes_are_hidden(anon, method, path, body):
    r = anon.request(method, path, json=body, expect=404)
    assert r.json() == {"code": "not_found", "message": "Not found."}


@pytest.mark.parametrize("body", [{**LOOKUP, "consent": True}, LOOKUP, {}])
def test_application_lookup_is_off(anon, body):
    r = anon.post("/api/v1/zra/application-lookup", json=body, expect=404)
    assert r.json()["code"] == "not_found"


def test_hidden_for_signed_in_staff_too(signed_in):
    admin = signed_in("admin")
    admin.get("/api/v1/zra/openapi.json", expect=404)
    admin.post("/api/v1/zra/lookup", json=LOOKUP, expect=404)


def test_nothing_is_sent_to_zra_or_audited(anon, signed_in):
    from harness import stubs

    anon.post("/api/v1/zra/authenticate", json=AUTH, expect=404)
    anon.post("/api/v1/zra/application-lookup", json={**LOOKUP, "consent": True}, expect=404)
    assert stubs.calls("/zws") == [] and stubs.calls("/zra") == []
    signed_in("admin").get("/api/v1/audit?action=zra.", expect=200)
