"""The daily maintenance run: /api/cron/purge-expired-drafts (api/cron/purge-expired-drafts.js).

Outside the /api/v1 router: any method, no Cache-Control: no-store, and error bodies without
`code`. Authorised by `Authorization: Bearer <CRON_SECRET>` (stack.env: parity-only-cron-secret).
"""

import json

import pytest

from harness import db
from harness.client import Api
from tests import _partners_helpers as h

CRON = "/api/cron/purge-expired-drafts"
SECRET = {"Authorization": "Bearer parity-only-cron-secret"}
# Files under drafts/ in blob storage outlive the per-test database reset, so how many the
# sweep scans depends on which tests ran before. Nothing is old enough to delete.
VARIES = ("scanned",)


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_run_with_the_secret(anon, method):
    # The contract documents GET only (the method isn't checked; Vercel and deploy/los-cron use GET).
    r = anon.request(method, CRON, headers=SECRET, expect=200, mask=VARIES, check_contract=method == "GET")
    summary = r.json()
    assert summary["deleted"] == 0 and summary["sessionsPurged"] is True
    assert "cache-control" not in r.headers
    last = json.loads(db.redis_client().get("los:cron:last-run"))
    assert {k: v for k, v in last.items() if k != "at"} == summary


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-secret"},
        {"Authorization": "bearer parity-only-cron-secret"},
        {"Authorization": "parity-only-cron-secret"},
        {"Authorization": "Bearer parity-only-cron-secret-and-more"},
        {"Authorization": "Bearer  parity-only-cron-secret"},
    ],
    ids=["none", "wrong", "lower-case-scheme", "no-scheme", "longer", "two-spaces"],
)
def test_refused_without_the_exact_secret(anon, headers):
    r = anon.get(CRON, headers=headers, expect=401)
    assert r.json() == {"message": "Unauthorized"}
    assert db.redis_client().get("los:cron:last-run") is None


def test_a_staff_session_is_not_enough(signed_in):
    signed_in("admin").get(CRON, expect=401)


def test_retention_removes_old_declined_applications(anon, signed_in):
    admin: Api = signed_in("admin")
    old = h.submit(anon)
    h.wait_for_case(admin, old["id"])
    recent = h.submit(anon, email=h.OTHER_APPLICANT_EMAIL, nrc=h.OTHER_APPLICANT_NRC, first="Mwansa", surname="Kunda")
    h.wait_for_case(admin, recent["id"])
    conn = db.connect()
    try:
        conn.execute("UPDATE applications SET status = 'declined', decided_at = now() - interval '200 days' WHERE id = %s", (old["id"],))
        conn.execute("UPDATE applications SET status = 'declined', decided_at = now() - interval '10 days' WHERE id = %s", (recent["id"],))
    finally:
        conn.close()
    r = anon.get(CRON, headers=SECRET, expect=200, mask=VARIES)
    assert r.json()["retention"] == {"declined": 1, "withdrawn": 0, "expired": 0}
    assert admin.get(f"/api/v1/applications/{old['id']}", record=False, check_contract=False).status_code == 404
    assert admin.get(f"/api/v1/applications/{recent['id']}", record=False, check_contract=False).status_code == 200
    admin.get("/api/v1/audit?action=retention.purged", expect=200)
    # A second run finds nothing more.
    assert anon.get(CRON, headers=SECRET, expect=200, mask=VARIES).json()["retention"] == {"declined": 0, "withdrawn": 0, "expired": 0}
