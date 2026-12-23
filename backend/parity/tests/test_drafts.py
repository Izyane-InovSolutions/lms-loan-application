"""The applicant's draft (standalone /api/draft and /api/draft/documents, with a draft token)
and drafts for staff (/api/v1/drafts…).

The standalone endpoints are keep-or-fix #4: Django adds Cache-Control: no-store, the
same-origin check and a `code` on every error, so their tests are marked fixed("#4") and
check that on Django (check_fixed_4) instead of comparing the Node snapshot.
"""

import json

import pytest

from harness import config, mail, people
from tests._applications_helpers import (
    APPLICANT_EMAIL, MASK, PDF, PNG, bearer, check_fixed_4, personal_data, post_multipart, put_setting, start_draft,
    upload, verification_ticket,
)

DRAFT = "/api/draft"
DOCUMENTS = "/api/draft/documents"
NOT_THERE = "00000000-0000-4000-8000-000000000000"
fixed_4 = pytest.mark.fixed("#4")


def message_error(response, message, code):
    expected = {"message": message}
    if config.TARGET == "django":
        expected["code"] = code
    assert response.json() == expected


def _new(api, email=APPLICANT_EMAIL, **body):
    """POST /api/draft with a fresh verification ticket, recorded."""
    payload = {"email": email, "loanType": "personal", "currentStep": 0, "personalData": personal_data(email),
               "verificationTicket": verification_ticket(api, email), **body}
    r = api.post(DRAFT, json=payload, expect=200, mask=MASK)
    check_fixed_4(r)
    return r.json()


# ---------------------------------------------------------------------------
# POST /api/draft
# ---------------------------------------------------------------------------

@fixed_4
def test_starting_a_draft_after_confirming_the_email(anon):
    r = _new(anon)
    draft = r["draft"]
    assert len(r["draftToken"]) == 48 and r["filingBranch"] is None
    assert draft["verified"]["channel"] == "email" and draft["verified"]["value"] == APPLICANT_EMAIL
    assert draft["contactConsent"]["version"] and draft["documents"] == {}
    # The token reads it back.
    r = anon.get(DRAFT, headers=bearer(r["draftToken"]), expect=200, mask=MASK)
    check_fixed_4(r)


@fixed_4
def test_starting_a_draft_is_refused(anon):
    r = anon.post(DRAFT, json={"email": "not-an-email"}, expect=400)
    message_error(r, "A valid email address is required.", "invalid_input")
    check_fixed_4(r)
    r = anon.post(DRAFT, json={"email": APPLICANT_EMAIL, "loanType": "personal", "personalData": personal_data()}, expect=401)
    assert r.json()["code"] == "verification_required"
    check_fixed_4(r)
    # A ticket for another address confirms nothing.
    ticket = verification_ticket(anon, "other@parity.test")
    r = anon.post(DRAFT, json={"email": APPLICANT_EMAIL, "loanType": "personal", "personalData": personal_data(), "verificationTicket": ticket}, expect=401)
    assert r.json()["code"] == "verification_required"


@fixed_4
def test_an_address_with_a_draft_in_progress_is_not_handed_over(anon):
    first = _new(anon)
    r = anon.post(DRAFT, json={"email": APPLICANT_EMAIL, "loanType": "personal", "personalData": personal_data()}, expect=409)
    assert r.json()["code"] == "draft_exists"
    check_fixed_4(r)
    # Its own token, or a fresh code for the address, carries on with it.
    r = anon.post(DRAFT, json={"email": APPLICANT_EMAIL, "currentStep": 2}, headers=bearer(first["draftToken"]), expect=200, mask=MASK).json()
    assert r["draft"]["id"] == first["draft"]["id"] and r["draft"]["currentStep"] == 2
    r = _new(anon, currentStep=3)
    assert r["draft"]["id"] == first["draft"]["id"]


@fixed_4
def test_an_agent_starts_a_draft_without_a_code(signed_in):
    dsa = signed_in("dsa")
    r = dsa.post(DRAFT, json={"email": "walk-in@parity.test", "loanType": "personal", "assisted": True,
                              "personalData": personal_data("walk-in@parity.test")}, expect=200, mask=MASK).json()
    assert r["draft"]["attribution"]["startedByStaff"] is True and r["draft"]["attribution"]["channel"] == "dsa"
    assert "verified" not in r["draft"]


@fixed_4
def test_a_referral_link_credits_the_draft(anon, baseline):
    baseline[0].execute("UPDATE users SET referral_code = 'DANIEL1' WHERE email = %s", (people.email("dsa"),))
    r = _new(anon, referralCode="daniel1")
    assert r["draft"]["attribution"]["startedByStaff"] is False and r["draft"]["attribution"]["referralCode"] == "DANIEL1"


@fixed_4
def test_cross_origin_draft_writes(anon):
    """Node takes them (no same-origin check on the standalone endpoints); Django refuses them."""
    r = anon.post(DRAFT, json={"email": APPLICANT_EMAIL}, headers={"Origin": "http://evil.example"})
    if config.TARGET == "django":
        assert r.status_code == 403 and r.json()["code"] == "cross_origin"
    else:
        assert r.status_code == 401 and r.json()["code"] == "verification_required"


# ---------------------------------------------------------------------------
# PUT, GET, DELETE /api/draft
# ---------------------------------------------------------------------------

@fixed_4
def test_saving_a_draft(anon):
    token = start_draft(anon)
    r = anon.put(DRAFT, json={"currentStep": 1, "loanData": {"amount": 5000, "tenure": 6}}, headers=bearer(token), expect=200, mask=MASK)
    check_fixed_4(r)
    draft = r.json()["draft"]
    assert draft["currentStep"] == 1 and draft["aliases"] == [APPLICANT_EMAIL] and draft["personalData"]["personalInfo"]["firstName"] == "Thandiwe"
    # Correcting the email keeps the draft under both addresses, and moves the token on.
    moved = personal_data("corrected@parity.test")
    r = anon.put(DRAFT, json={"loanType": "personal", "personalData": moved}, headers=bearer(token), expect=200, mask=MASK).json()
    assert r["draft"]["aliases"] == [APPLICANT_EMAIL, "corrected@parity.test"]
    anon.get(DRAFT, headers=bearer(token), expect=200, mask=MASK)


@fixed_4
def test_saving_onto_another_applicants_address_is_refused(anon):
    token = start_draft(anon)
    start_draft(anon, "taken@parity.test")
    r = anon.put(DRAFT, json={"loanType": "personal", "personalData": personal_data("taken@parity.test")}, headers=bearer(token), expect=409)
    assert r.json()["code"] == "email_in_use"
    check_fixed_4(r)
    r = anon.put(DRAFT, json={"verificationTicket": "f" * 48}, headers=bearer(token), expect=400)
    assert r.json()["code"] == "invalid_ticket"
    check_fixed_4(r)


@fixed_4
def test_a_changed_address_is_confirmed_again(anon):
    token = start_draft(anon)
    moved = personal_data("corrected@parity.test")
    ticket = verification_ticket(anon, "corrected@parity.test")
    r = anon.put(DRAFT, json={"loanType": "personal", "personalData": moved, "verificationTicket": ticket}, headers=bearer(token), expect=200, mask=MASK).json()
    assert r["draft"]["verified"]["value"] == "corrected@parity.test"


@fixed_4
def test_a_draft_without_a_valid_token(anon):
    for method in ("GET", "PUT", "DELETE", "PATCH"):
        r = anon.request(method, DRAFT, json={} if method != "GET" else None, expect=401, check_contract=method != "PATCH")
        assert r.json() == {"code": "invalid_token", "message": "Missing or invalid draft token."}
        check_fixed_4(r)
    anon.get(DRAFT, headers=bearer("0" * 48), expect=401)


@fixed_4
def test_other_methods_are_not_allowed(anon):
    token = start_draft(anon)
    r = anon.patch(DRAFT, json={}, headers=bearer(token), expect=405, check_contract=False)
    message_error(r, "Method not allowed", "method_not_allowed")
    assert r.headers["allow"] == "POST, PUT, GET, DELETE"
    check_fixed_4(r)


@fixed_4
def test_discarding_a_draft(anon):
    token = start_draft(anon)
    upload(anon, token, "payslips")
    # A second device holds its own token for the same draft.
    anon.post("/api/otp/request", json={"email": APPLICANT_EMAIL, "purpose": "resume"}, record=False, check_contract=False, expect=200)
    other = anon.post("/api/otp/verify", json={"email": APPLICANT_EMAIL, "code": mail.latest_code(APPLICANT_EMAIL)},
                      record=False, check_contract=False, expect=200).json()["draftToken"]
    r = anon.delete(DRAFT, headers=bearer(token), expect=200)
    assert r.json() == {"message": "Draft cleared."}
    check_fixed_4(r)
    anon.get(DRAFT, headers=bearer(token), expect=401)
    r = anon.get(DRAFT, headers=bearer(other), expect=404)
    message_error(r, "Draft not found.", "not_found")
    check_fixed_4(r)
    # Saving again with that token starts afresh rather than failing.
    r = anon.put(DRAFT, json={"loanType": "personal", "currentStep": 0}, headers=bearer(other), expect=200, mask=MASK).json()
    assert r["draft"]["documents"] == {}


# ---------------------------------------------------------------------------
# POST /api/draft/documents
# ---------------------------------------------------------------------------

@fixed_4
def test_uploading_documents(anon):
    token = start_draft(anon)
    r = upload(anon, token, "payslips", record=True, mask=MASK)
    check_fixed_4(r)
    assert r.json()["contentType"] == "application/pdf" and r.json()["size"] == len(PDF) and r.json()["filename"] == "payslips.pdf"
    r = upload(anon, token, "passportPhoto", content=PNG, record=True, mask=MASK)
    assert r.json()["contentType"] == "image/png"
    # The draft lists them; a newer upload to the same slot replaces the first.
    upload(anon, token, "payslips", filename="newer.pdf", record=True, mask=MASK)
    draft = anon.get(DRAFT, headers=bearer(token), expect=200, mask=MASK).json()["draft"]
    assert sorted(draft["documents"]) == ["personal.documents.passportPhoto", "personal.documents.payslips"]
    assert draft["documents"]["personal.documents.payslips"]["filename"] == "newer.pdf"


@fixed_4
def test_uploads_are_refused(anon, baseline):
    token = start_draft(anon)
    r = anon.get(DOCUMENTS, expect=405, check_contract=False)
    message_error(r, "Method not allowed", "method_not_allowed")
    assert r.headers["allow"] == "POST"
    check_fixed_4(r)
    r = upload(anon, "0" * 48, "payslips", record=True, expect=401)
    assert r.json()["code"] == "invalid_token"
    r = post_multipart(anon, DOCUMENTS, {"fieldKey": "personal.documents.payslips"}, headers=bearer(token), expect=400)
    message_error(r, "fieldKey and file are required.", "invalid_input")
    check_fixed_4(r)
    r = post_multipart(anon, DOCUMENTS, {}, ("file", "a.pdf", PDF, "application/pdf"), headers=bearer(token), expect=400)
    message_error(r, "fieldKey and file are required.", "invalid_input")
    r = anon.post(DOCUMENTS, data=b"--nope\r\n", headers={**bearer(token), "Content-Type": "multipart/form-data; boundary=other"}, expect=400)
    check_fixed_4(r)
    # The contents decide the type: a photo where only a PDF is taken, or neither.
    r = upload(anon, token, "payslips", content=PNG, record=True, expect=400)
    assert r.json()["code"] == "unsupported_type"
    r = upload(anon, token, "passportPhoto", content=b"just some text", filename="photo.png", record=True, expect=400)
    assert r.json()["code"] == "unsupported_type"
    r = upload(anon, token, "payslips", content=PDF + b"0" * (4718592 + 1), record=True, expect=413)
    message_error(r, "That file is too large. Upload a file of 4 MB or less.", "file_too_large")
    check_fixed_4(r)
    # A token whose draft has gone.
    baseline[1].delete(f"draft:{APPLICANT_EMAIL}")
    r = upload(anon, token, "payslips", record=True, expect=404)
    message_error(r, "Draft not found.", "not_found")


# ---------------------------------------------------------------------------
# GET /api/v1/drafts and /api/v1/drafts/{id}
# ---------------------------------------------------------------------------

def _draft_id(api, email=APPLICANT_EMAIL, **kwargs) -> str:
    token = start_draft(api, email, **kwargs)
    return api.get(DRAFT, headers=bearer(token), record=False, check_contract=False, expect=200).json()["draft"]["id"]


def test_staff_list_drafts_they_may_follow_up(anon, signed_in):
    _draft_id(anon)
    dsa = signed_in("dsa")
    _draft_id(dsa, "walk-in@parity.test", assisted=True)
    admin = signed_in("admin")
    r = admin.get("/api/v1/drafts", expect=200).json()
    assert [d["email"] for d in r["drafts"]] == ["walk-in@parity.test", APPLICANT_EMAIL] and r["privateCount"] == 0
    assert r["drafts"][0]["nextStep"] == "Personal information" and r["drafts"][0]["sourcedByName"] == "Daniel Agent"
    # An agent sees the ones they started.
    r = dsa.get("/api/v1/drafts", expect=200).json()
    assert [d["email"] for d in r["drafts"]] == ["walk-in@parity.test"]


def test_drafts_without_consent_are_only_counted(anon, signed_in):
    admin = signed_in("admin")
    put_setting(admin, "customerOptions", {"helpWithFinishing": False})
    _draft_id(anon)
    r = admin.get("/api/v1/drafts", expect=200).json()
    assert r == {"drafts": [], "privateCount": 1}
    r = signed_in("rm").get("/api/v1/drafts", expect=200).json()
    assert r == {"drafts": [], "privateCount": 0}


def test_drafts_need_the_permission(anon, signed_in):
    r = anon.get("/api/v1/drafts", expect=401)
    assert r.json()["code"] == "unauthenticated"
    for role in ("loan_officer", "customer"):
        r = signed_in(role).get("/api/v1/drafts", expect=403)
        assert r.json()["code"] == "forbidden"
    signed_in("legal_officer").get(f"/api/v1/drafts/{NOT_THERE}", expect=403)


def test_one_draft_for_a_follow_up_call(anon, signed_in):
    draft_id = _draft_id(anon)
    upload(anon, anon_token := start_draft(anon, "second@parity.test"), "payslips")  # noqa: F841 (another draft, not shown)
    admin = signed_in("admin")
    r = admin.get(f"/api/v1/drafts/{draft_id}", expect=200, mask=MASK).json()
    assert r["draft"]["id"] == draft_id and r["data"]["personalInfo"]["email"] == APPLICANT_EMAIL and r["documents"] == []
    # Every view is audited.
    admin.get(f"/api/v1/drafts/{draft_id}", expect=200, mask=MASK)
    r = admin.get("/api/v1/audit?action=draft.viewed", expect=200).json()
    assert len(r["entries"]) == 2 and r["entries"][0]["detail"] == {"email": APPLICANT_EMAIL}


def test_a_draft_that_is_gone_or_hidden(anon, signed_in, baseline):
    draft_id = _draft_id(anon)
    admin = signed_in("admin")
    for target in (NOT_THERE, "not-a-uuid"):
        r = admin.get(f"/api/v1/drafts/{target}", expect=404)
        assert r.json() == {"code": "not_found", "message": "Draft not found."}
    # An agent only sees drafts they started.
    signed_in("dsa").get(f"/api/v1/drafts/{draft_id}", expect=404)
    # Redis let it expire: the summary row is dropped with it.
    baseline[1].delete(f"draft:{APPLICANT_EMAIL}")
    r = admin.get(f"/api/v1/drafts/{draft_id}", expect=404)
    assert r.json() == {"code": "not_found", "message": "This draft has expired or been submitted."}
    assert admin.get("/api/v1/drafts", expect=200).json()["drafts"] == []


# ---------------------------------------------------------------------------
# POST /api/v1/drafts/{id}/resume and /remind
# ---------------------------------------------------------------------------

def test_staff_resume_a_draft_with_the_customer(anon, signed_in):
    draft_id = _draft_id(anon)
    manager = signed_in("sales_manager")
    r = manager.post(f"/api/v1/drafts/{draft_id}/resume", expect=200, mask=MASK).json()
    assert r["draft"]["id"] == draft_id
    # The token works like the customer's own.
    anon.get(DRAFT, headers=bearer(r["draftToken"]), expect=200, record=False, check_contract=False)
    signed_in("admin").get("/api/v1/audit?action=draft.resumed", expect=200)


def test_resuming_is_refused(anon, signed_in):
    draft_id = _draft_id(anon)
    anon.post(f"/api/v1/drafts/{draft_id}/resume", expect=401)
    # Administrators see drafts but don't fill in applications.
    r = signed_in("admin").post(f"/api/v1/drafts/{draft_id}/resume", expect=403)
    assert r.json()["code"] == "forbidden"
    signed_in("loan_officer").post(f"/api/v1/drafts/{draft_id}/resume", expect=403)
    signed_in("sales_manager").post(f"/api/v1/drafts/{NOT_THERE}/resume", expect=404)
    signed_in("dsa").post(f"/api/v1/drafts/{draft_id}/resume", expect=404)


def test_reminding_the_applicant(anon, signed_in):
    draft_id = _draft_id(anon)
    admin = signed_in("admin")
    r = admin.post(f"/api/v1/drafts/{draft_id}/remind", expect=200).json()
    assert r["ok"] is True
    message = mail.body(mail.messages_to(APPLICANT_EMAIL, at_least=2)[0]["ID"])
    assert "?resume=1" in message["Text"] and "Ada Admin" in message["Text"]
    r = admin.post(f"/api/v1/drafts/{draft_id}/remind", expect=429)
    assert r.json()["code"] == "recently_reminded"
    r = admin.get(f"/api/v1/drafts/{draft_id}", expect=200, mask=MASK).json()
    assert r["draft"]["remindedAt"]
    admin.get("/api/v1/audit?action=draft.reminded", expect=200)


def test_reminding_is_refused(anon, signed_in):
    draft_id = _draft_id(anon)
    anon.post(f"/api/v1/drafts/{draft_id}/remind", expect=401)
    signed_in("loan_officer").post(f"/api/v1/drafts/{draft_id}/remind", expect=403)
    signed_in("admin").post(f"/api/v1/drafts/{NOT_THERE}/remind", expect=404)
