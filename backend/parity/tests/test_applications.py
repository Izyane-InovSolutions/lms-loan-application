"""Staff and customer views of applications: the list and its filters, the case page, moving a
case to another branch (with its optimistic-concurrency check), document downloads and the
LMS hand-off."""

import threading
import time

import psycopg
import pytest

from harness import config, people
from tests._applications_helpers import MASK, put_setting, submit_application, use_lms_stub, wait_for_case

CUSTOMER = people.email("customer")
NOT_THERE = "00000000-0000-4000-8000-000000000000"
BRANCHES = {"list": [{"id": "lusaka", "name": "Lusaka", "town": "Lusaka"}, {"id": "ndola", "name": "Ndola", "town": "Ndola"},
                     {"id": "kitwe", "name": "Kitwe", "town": "Kitwe", "active": False}]}


def _filed(anon, signed_in, **kwargs) -> tuple:
    app = submit_application(anon, record=False, **kwargs)
    admin = signed_in("admin")
    wait_for_case(admin, app["id"])
    return app, admin


# ---------------------------------------------------------------------------
# GET /applications
# ---------------------------------------------------------------------------

def test_list_needs_a_staff_session(anon, signed_in):
    r = anon.get("/api/v1/applications", expect=401)
    assert r.json()["code"] == "unauthenticated"
    r = signed_in("customer").get("/api/v1/applications", expect=403)
    assert r.json()["code"] == "forbidden"


def test_list_with_its_filters(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    r = admin.get("/api/v1/applications", expect=200, mask=MASK).json()
    assert r["total"] == 1 and r["page"] == 1 and r["pageSize"] == 25 and r["statusCounts"] == {"submitted": 1}
    assert "data" not in r["applications"][0] and "submissionKey" not in r["applications"][0]
    for query in (
        "page=2&pageSize=1", "pageSize=0", "pageSize=500&page=-3", "status=open", "status=submitted&state=submitted",
        "status=declined", "loanType=personal", "loanType=business", "product=personal", "product=business",
        "channel=self", "channel=dsa", "assigned=me", "assigned=unassigned", "assigned=queue", "lms=not_configured",
        f"sourcedBy={NOT_THERE}", "branch=none", "branch=lusaka", "q=thandiwe", "q=LOS-", "q=%25", "sort=oldest",
        "sort=amount", "sort=updated", "sort=nonsense",
    ):
        admin.get(f"/api/v1/applications?{query}", expect=200, mask=MASK)


def test_an_agent_lists_only_their_own(anon, signed_in):
    _filed(anon, signed_in)
    r = signed_in("dsa").get("/api/v1/applications", expect=200).json()
    assert r["total"] == 0 and r["applications"] == []


# ---------------------------------------------------------------------------
# GET /applications/{id}
# ---------------------------------------------------------------------------

def test_case_page_is_audited_once_per_half_hour(anon, signed_in, baseline):
    app, _ = _filed(anon, signed_in)
    officer = signed_in("loan_officer")
    officer.get(f"/api/v1/applications/{app['id']}", expect=200, mask=MASK)
    officer.get(f"/api/v1/applications/{app['id']}", expect=200, mask=MASK)
    officer_id = baseline[0].execute("SELECT id FROM users WHERE email = %s", (people.email("loan_officer"),)).fetchone()[0]
    r = signed_in("admin").get(f"/api/v1/audit?action=application.viewed&actor={officer_id}", expect=200, mask=MASK)
    assert len(r.json()["entries"]) == 1


def test_case_page_hides_what_the_viewer_cannot_see(anon, signed_in):
    app, _ = _filed(anon, signed_in)
    anon.get(f"/api/v1/applications/{app['id']}", expect=401)
    signed_in("customer").get(f"/api/v1/applications/{app['id']}", expect=403)
    dsa = signed_in("dsa")
    for target in (app["id"], NOT_THERE, "not-a-uuid", app["id"].upper()):
        r = dsa.get(f"/api/v1/applications/{target}", expect=404)
        assert r.json()["code"] == "not_found"


# ---------------------------------------------------------------------------
# PUT /applications/{id}/branch
# ---------------------------------------------------------------------------

def test_an_administrator_moves_a_case_to_another_branch(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    put_setting(admin, "branches", BRANCHES)
    path = f"/api/v1/applications/{app['id']}/branch"
    r = admin.put(path, json={"branchId": "lusaka"}, expect=200, mask=MASK).json()
    assert r["application"]["branchId"] == "lusaka" and r["application"]["version"] == 1 and r["unassigned"] == []
    assert r["events"][0]["type"] == "branch" and r["events"][0]["message"] == "Moved to Lusaka by Ada Admin"
    # The same branch again changes nothing; null takes it off.
    r = admin.put(path, json={"branchId": "lusaka"}, expect=200, mask=MASK).json()
    assert r["application"]["version"] == 1
    r = admin.put(path, json={"branchId": None}, expect=200, mask=MASK).json()
    assert r["application"]["branchId"] is None and r["events"][0]["message"] == "Branch removed by Ada Admin"
    admin.get(f"/api/v1/audit?action=application.branch&entity=application:{app['id']}", expect=200, mask=MASK)


def test_moving_unassigns_staff_who_cannot_see_the_new_branch(anon, signed_in, baseline):
    app, admin = _filed(anon, signed_in)
    put_setting(admin, "branches", BRANCHES)
    conn = baseline[0]
    conn.execute("UPDATE users SET branch_id = 'ndola' WHERE email = %s", (people.email("loan_officer"),))
    conn.execute("UPDATE applications SET assigned_officer = (SELECT id FROM users WHERE email = %s)", (people.email("loan_officer"),))
    r = admin.put(f"/api/v1/applications/{app['id']}/branch", json={"branchId": "lusaka"}, expect=200, mask=MASK).json()
    assert r["unassigned"] == ["Oscar Officer"] and r["application"]["assignedOfficer"] is None


def test_moving_a_case_is_refused(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    put_setting(admin, "branches", BRANCHES)
    path = f"/api/v1/applications/{app['id']}/branch"
    anon.put(path, json={"branchId": "lusaka"}, expect=401)
    r = signed_in("sales_manager").put(path, json={"branchId": "lusaka"}, expect=403)
    assert r.json()["code"] == "forbidden"
    for branch in ("nowhere", "kitwe"):
        r = admin.put(path, json={"branchId": branch}, expect=400)
        assert r.json()["code"] == "invalid_branch"
    for target in (NOT_THERE, "not-a-uuid"):
        admin.put(f"/api/v1/applications/{target}/branch", json={"branchId": "lusaka"}, expect=404)


def test_moving_a_case_someone_else_just_changed_is_stale(anon, signed_in):
    """The update only lands on the version the request read. Hold the row with a change of
    our own until the backend's update is waiting on it, then commit: its update finds no
    row at the version it read."""
    app, admin = _filed(anon, signed_in)
    put_setting(admin, "branches", BRANCHES)
    result = {}
    with psycopg.connect(config.DATABASE_URL) as rival:
        rival.execute("UPDATE applications SET version = version + 1 WHERE id = %s", (app["id"],))
        worker = threading.Thread(target=lambda: result.update(
            response=admin.put(f"/api/v1/applications/{app['id']}/branch", json={"branchId": "lusaka"}, expect=409)))
        worker.start()
        watcher = psycopg.connect(config.DATABASE_URL, autocommit=True)
        deadline = time.monotonic() + 10
        while not watcher.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' AND query ILIKE 'update %%applications%%'"
        ).fetchone()[0]:
            assert time.monotonic() < deadline, "the backend's update never waited on the row"
            time.sleep(0.05)
        watcher.close()
        rival.commit()
        worker.join(10)
    assert result["response"].json() == {"code": "stale", "message": "Someone else has updated this case. Refresh and try again."}


# ---------------------------------------------------------------------------
# GET /applications/{id}/documents/{documentId}
# ---------------------------------------------------------------------------

def test_staff_download_a_document(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    case = admin.get(f"/api/v1/applications/{app['id']}", record=False, expect=200).json()
    by_slot = {d["slot"]: d["id"] for d in case["documents"]}
    r = admin.get(f"/api/v1/applications/{app['id']}/documents/{by_slot['payslips']}", expect=200)
    assert r.headers["content-type"] == "application/pdf" and r.content.startswith(b"%PDF")
    assert r.headers["content-disposition"] == 'inline; filename="payslips.pdf"' and r.headers["cache-control"] == "private, no-store"
    r = admin.get(f"/api/v1/applications/{app['id']}/documents/{by_slot['passportPhoto']}", expect=200)
    assert r.headers["content-type"] == "image/png"
    # Every download is audited, with the document's label.
    r = admin.get(f"/api/v1/audit?action=application.document_viewed", expect=200, mask=MASK)
    assert [e["detail"]["document"] for e in r.json()["entries"]] == ["Passport-sized photo", "Latest three payslips"]


def test_a_customer_downloads_their_own_document(anon, signed_in):
    app, admin = _filed(anon, signed_in, email=CUSTOMER)
    case = admin.get(f"/api/v1/applications/{app['id']}", record=False, expect=200).json()
    document = case["documents"][0]["id"]
    customer = signed_in("customer")
    r = customer.get(f"/api/v1/applications/{app['id']}/documents/{document}", expect=200)
    assert r.content.startswith(b"%PDF")
    # Not audited for customers.
    r = admin.get("/api/v1/audit?action=application.document_viewed", expect=200)
    assert r.json()["entries"] == []


def test_document_downloads_are_refused(anon, signed_in, baseline):
    app, admin = _filed(anon, signed_in)
    case = admin.get(f"/api/v1/applications/{app['id']}", record=False, expect=200).json()
    document = case["documents"][0]["id"]
    path = f"/api/v1/applications/{app['id']}/documents/{document}"
    anon.get(path, expect=401)
    # Someone else's case: hidden from the customer and from an agent who didn't bring it in.
    signed_in("customer").get(path, expect=404)
    signed_in("dsa").get(path, expect=404)
    r = admin.get(f"/api/v1/applications/{app['id']}/documents/{NOT_THERE}", expect=404)
    assert r.json() == {"code": "not_found", "message": "Document not found."}
    admin.get(f"/api/v1/applications/{NOT_THERE}/documents/{document}", expect=404)
    # The stored file has gone.
    baseline[0].execute("UPDATE application_documents SET pathname = 'applications/gone.pdf', url = 'applications/gone.pdf' WHERE id = %s", (document,))
    r = admin.get(path, expect=410)
    assert r.json()["code"] == "gone"


@pytest.mark.fixed("#1")
def test_a_document_id_that_is_not_a_uuid(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    r = admin.get(f"/api/v1/applications/{app['id']}/documents/not-a-uuid")
    if config.TARGET == "django":
        assert r.status_code == 404 and r.json()["code"] == "not_found"
    else:
        assert r.status_code == 500 and r.json()["code"] == "server_error"


# ---------------------------------------------------------------------------
# POST /applications/{id}/lms/send and /lms/reconcile
# ---------------------------------------------------------------------------

def test_sending_to_the_lms(anon, signed_in):
    admin = signed_in("admin")
    use_lms_stub(admin)
    app, _ = _filed(anon, signed_in)
    officer = signed_in("loan_officer")
    path = f"/api/v1/applications/{app['id']}/lms/send"
    r = officer.post(path, expect=200, mask=MASK).json()
    assert r["application"]["lmsSyncStatus"] == "synced" and r["application"]["lmsReference"] == "LMS-STUB-0001"
    assert r["lmsConfigured"] is True and all(d["inLms"] for d in r["documents"])
    assert r["events"][0]["message"] == "Sent to the LMS as LMS-STUB-0001"
    # Already there: nothing to send.
    r = officer.post(path, expect=409)
    assert r.json() == {"code": "lms_state", "message": "This case is already in the LMS or on its way."}
    admin.get("/api/v1/audit?action=application.lms_send", expect=200, mask=MASK)


def test_sending_to_the_lms_is_refused(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    path = f"/api/v1/applications/{app['id']}/lms/send"
    anon.post(path, expect=401)
    r = signed_in("dsa").post(path, expect=403)
    assert r.json()["code"] == "forbidden"
    officer = signed_in("loan_officer")
    r = officer.post(path, expect=400)
    assert r.json()["code"] == "lms_not_configured"
    officer.post(f"/api/v1/applications/{NOT_THERE}/lms/send", expect=404)


def test_an_unconfirmed_hand_off_must_be_reconciled(anon, signed_in, baseline):
    admin = signed_in("admin")
    use_lms_stub(admin)
    app, _ = _filed(anon, signed_in)
    baseline[0].execute("UPDATE applications SET lms_sync_status = 'uncertain', lms_attempts = 1 WHERE id = %s", (app["id"],))
    officer = signed_in("loan_officer")
    r = officer.post(f"/api/v1/applications/{app['id']}/lms/send", expect=409)
    assert r.json() == {"code": "lms_state", "message": "Check the LMS and reconcile this case first."}
    path = f"/api/v1/applications/{app['id']}/lms/reconcile"
    r = officer.post(path, json={"found": True}, expect=400)
    assert r.json()["code"] == "invalid_input"
    r = officer.post(path, json={"found": False}, expect=200, mask=MASK).json()
    assert r["application"]["lmsSyncStatus"] == "failed" and r["application"]["lmsError"] == "Confirmed not in the LMS; ready to send again."
    r = officer.post(path, json={"found": False}, expect=409)
    assert r.json() == {"code": "lms_state", "message": "Only an unconfirmed hand-off needs reconciling."}
    baseline[0].execute("UPDATE applications SET lms_sync_status = 'uncertain' WHERE id = %s", (app["id"],))
    r = officer.post(path, json={"found": True, "reference": "  LMS-9  "}, expect=200, mask=MASK).json()
    assert r["application"]["lmsSyncStatus"] == "synced" and r["application"]["lmsReference"] == "LMS-9"
    assert r["events"][0]["message"] == "Confirmed in the LMS as LMS-9"
    admin.get("/api/v1/audit?action=application.lms_reconciled", expect=200, mask=MASK)


def test_reconciling_is_refused(anon, signed_in):
    app, admin = _filed(anon, signed_in)
    path = f"/api/v1/applications/{app['id']}/lms/reconcile"
    anon.post(path, json={"found": False}, expect=401)
    signed_in("rm").post(path, json={"found": False}, expect=403)
    r = signed_in("loan_officer").post(path, json={"found": False}, expect=409)
    assert r.json()["code"] == "lms_state"
    signed_in("loan_officer").post(f"/api/v1/applications/not-a-uuid/lms/reconcile", json={"found": False}, expect=404)
