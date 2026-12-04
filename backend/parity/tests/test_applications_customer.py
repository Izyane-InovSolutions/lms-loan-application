"""What applicants see: My applications (signed in), prefill from their last loan and files
from their own draft (with a draft token)."""

import json

from harness import people
from tests._applications_helpers import (
    MASK, bearer, put_setting, start_draft, submit_application, upload, use_lms_stub, wait_for_case,
)

CUSTOMER = people.email("customer")
NOT_THERE = "00000000-0000-4000-8000-000000000000"


# ---------------------------------------------------------------------------
# GET /me/applications and /me/applications/{id}
# ---------------------------------------------------------------------------

def test_my_applications(anon, signed_in):
    app = submit_application(anon, email=CUSTOMER, record=False)
    wait_for_case(signed_in("admin"), app["id"])
    customer = signed_in("customer")
    r = customer.get("/api/v1/me/applications", expect=200, mask=MASK).json()
    assert [a["id"] for a in r["applications"]] == [app["id"]] and r["earlier"] == []
    assert r["applications"][0]["statusLabel"] == "Received" and r["applications"][0]["canWithdraw"] is True
    r = customer.get(f"/api/v1/me/applications/{app['id']}", expect=200, mask=MASK).json()
    assert [e["message"] for e in r["events"]] == ["Application submitted"]
    assert len(r["documents"]) == 5 and r["offerDocuments"] == [] and r["stageDocuments"] == []


def test_my_applications_with_earlier_loans_from_the_lms(signed_in):
    use_lms_stub(signed_in("admin"))
    r = signed_in("customer").get("/api/v1/me/applications", expect=200).json()
    assert r["applications"] == [] and r["earlier"] == [{
        "reference": "LMS-OLD-0001", "loanType": "personal", "amount": 2500, "tenure": 6, "status": "Closed", "submittedAt": "2024-03-01",
    }]


def test_my_applications_are_for_customers_only(anon, signed_in):
    anon.get("/api/v1/me/applications", expect=401)
    r = signed_in("loan_officer").get("/api/v1/me/applications", expect=403)
    assert r.json()["code"] == "forbidden"
    anon.get(f"/api/v1/me/applications/{NOT_THERE}", expect=401)
    signed_in("admin").get(f"/api/v1/me/applications/{NOT_THERE}", expect=403)


def test_someone_elses_application_is_not_found(anon, signed_in):
    app = submit_application(anon, record=False)
    customer = signed_in("customer")
    for target in (app["id"], NOT_THERE, "not-a-uuid"):
        r = customer.get(f"/api/v1/me/applications/{target}", expect=404)
        assert r.json()["code"] == "not_found"


# ---------------------------------------------------------------------------
# GET /prefill
# ---------------------------------------------------------------------------

def test_prefill_from_the_last_application(anon, signed_in):
    first = submit_application(anon, record=False)
    wait_for_case(signed_in("admin"), first["id"])
    token = start_draft(anon)
    r = anon.get("/api/v1/prefill?type=personal", headers=bearer(token), expect=200, mask=MASK).json()
    assert r["formState"]["loanData"] == {"amount": 4000, "tenure": 6}
    # Files are never carried over; the answers are.
    assert r["formState"]["personalData"]["documents"]["payslips"] is None
    assert r["formState"]["personalData"]["personalInfo"]["nrc"] == "123456/10/1"
    # Nothing of the other type.
    r = anon.get("/api/v1/prefill?type=business", headers=bearer(token), expect=200).json()
    assert r == {"formState": None}


def test_prefill_from_the_lms(anon, signed_in):
    use_lms_stub(signed_in("admin"))
    token = start_draft(anon, "legacy@parity.test")
    r = anon.get("/api/v1/prefill?type=personal", headers=bearer(token), expect=200).json()
    assert r["from"] == {"reference": None, "submittedAt": None} and r["formState"]


def test_prefill_when_there_is_nothing_to_use(anon, signed_in):
    token = start_draft(anon)
    anon.get("/api/v1/prefill?type=personal", headers=bearer(token), expect=200)
    # A draft an agent started has no confirmed contact to look up.
    dsa = signed_in("dsa")
    assisted = start_draft(dsa, "walk-in@parity.test", assisted=True)
    anon.get("/api/v1/prefill?type=personal", headers=bearer(assisted), expect=200)
    # Switched off in Settings.
    put_setting(signed_in("admin"), "customerOptions", {"prefillFromLastLoan": False})
    anon.get("/api/v1/prefill?type=personal", headers=bearer(token), expect=200)


def test_prefill_is_refused(anon):
    for query in ("", "?type=mortgage"):
        r = anon.get(f"/api/v1/prefill{query}", expect=400)
        assert r.json()["code"] == "invalid_input"
    r = anon.get("/api/v1/prefill?type=personal", expect=401)
    assert r.json()["code"] == "invalid_token"
    anon.get("/api/v1/prefill?type=personal", headers=bearer("f" * 48), expect=401)


# ---------------------------------------------------------------------------
# GET /drafts/file
# ---------------------------------------------------------------------------

def test_a_file_from_my_own_draft(anon):
    token = start_draft(anon)
    upload(anon, token, "payslips", filename="My payslips (2026).pdf")
    r = anon.get("/api/v1/drafts/file?path=personal.documents.payslips", headers=bearer(token), expect=200)
    assert r.content.startswith(b"%PDF") and r.headers["content-disposition"] == 'inline; filename="My payslips (2026).pdf"'


def test_draft_files_are_refused(anon, baseline):
    token = start_draft(anon)
    upload(anon, token, "payslips")
    path = "/api/v1/drafts/file?path=personal.documents.payslips"
    r = anon.get(path, expect=401)
    assert r.json()["code"] == "invalid_token"
    r = anon.get("/api/v1/drafts/file?path=personal.documents.tpin", headers=bearer(token), expect=404)
    assert r.json()["code"] == "not_found"
    anon.get("/api/v1/drafts/file", headers=bearer(token), expect=404)
    # The stored copy has gone (the draft record still names it).
    redis = baseline[1]
    key = f"draft:{'applicant@parity.test'}"
    draft = json.loads(redis.get(key))
    draft["documents"]["personal.documents.payslips"].update(pathname="drafts/gone.pdf", url="drafts/gone.pdf")
    redis.set(key, json.dumps(draft), keepttl=True)
    r = anon.get(path, headers=bearer(token), expect=410)
    assert r.json()["code"] == "gone"
