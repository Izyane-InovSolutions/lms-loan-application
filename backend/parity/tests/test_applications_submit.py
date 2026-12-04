"""POST /api/v1/applications: the applicant's own submission, an agent's, idempotency, every
refusal, and what happens after the response (prescreen, credit report, notifications)."""

from harness import mail, people
from tests._applications_helpers import (
    APPLICANT_EMAIL, MASK, REFERENCE, bearer, consent_code, put_setting, start_draft, submission_body,
    submit_application, upload, upload_all, wait_for_case, wait_for_mail,
)

SUBMIT = "/api/v1/applications"


def test_applicant_submits_with_their_own_draft_token(anon, signed_in):
    app = submit_application(anon)
    assert REFERENCE.match(app["reference"]) and "duplicate" not in app
    admin = signed_in("admin")
    case = wait_for_case(admin, app["id"])
    # The after-response chain: the credit rules ran, the demo bureau was asked, staff told.
    assert case["prescreen"]["outcome"] and case["crbReports"][0]["provider"] == "demo"
    assert [e["type"] for e in case["events"]][-2:] == ["status", "location"]
    for address in (people.email("admin"), people.email("loan_officer"), people.email("sales_manager")):
        wait_for_mail(address, "New application")
    admin.get(f"/api/v1/applications/{app['id']}", expect=200, mask=MASK)
    r = admin.get("/api/v1/audit?action=application.submitted", expect=200, mask=MASK)
    assert r.json()["entries"][0]["detail"]["channel"] == "self"
    # The draft and its token are gone.
    anon.get("/api/draft", headers=bearer(app["token"]), expect=401, check_contract=False, record=False)
    anon.get("/api/v1/drafts/file?path=personal.documents.tpin", headers=bearer(app["token"]), expect=401)


def test_applicant_resumes_with_an_emailed_code_and_submits(anon):
    token = start_draft(anon)
    upload_all(anon, token)
    # Another device: the draft is found again by the code emailed for "resume".
    anon.post("/api/otp/request", json={"email": APPLICANT_EMAIL, "purpose": "resume"}, record=False, check_contract=False, expect=200)
    code = mail.latest_code(APPLICANT_EMAIL)
    r = anon.post("/api/otp/verify", json={"email": APPLICANT_EMAIL, "code": code}, record=False, check_contract=False, expect=200)
    resumed = r.json()["draftToken"]
    assert resumed != token
    app = submit_application(anon, token=resumed)
    assert REFERENCE.match(app["reference"])


def test_resubmitting_the_same_key_returns_the_first_application(anon):
    first = submit_application(anon)
    # The first token died with its draft; any live draft token will do for the retry.
    token = start_draft(anon, "someone-else@parity.test")
    again = anon.post(SUBMIT, json=first["body"], headers=bearer(token), expect=200, mask=MASK).json()
    assert again == {"id": first["id"], "reference": first["reference"], "duplicate": True}


def test_an_agent_submits_for_a_customer(signed_in):
    dsa = signed_in("dsa")
    app = submit_application(dsa, assisted=True)
    admin = signed_in("admin")
    case = wait_for_case(admin, app["id"])
    assert case["application"]["channel"] == "dsa" and case["application"]["sourcedByName"] == "Daniel Agent"
    assert {c["method"] for c in case["consents"]} == {"customer_code"}
    assert case["locations"][0]["source"] == "field_visit"
    admin.get(f"/api/v1/applications/{app['id']}", expect=200, mask=MASK)
    # The agent sees the case they brought in.
    dsa.get(f"/api/v1/applications/{app['id']}", expect=200, mask=MASK)


def test_an_agent_confirms_for_the_customer_when_codes_are_off(signed_in):
    admin = signed_in("admin")
    put_setting(admin, "customerOptions", {"assistedConsentCode": False})
    dsa = signed_in("dsa")
    token = start_draft(dsa, assisted=True)
    upload_all(dsa, token)
    body = submission_body(assisted=True)
    r = dsa.post(SUBMIT, json=body, headers=bearer(token), expect=400)
    assert r.json()["code"] == "agent_confirmation_required"
    body["consents"]["agentConfirmed"] = True
    app = dsa.post(SUBMIT, json=body, headers=bearer(token), expect=200, mask=MASK).json()
    case = wait_for_case(admin, app["id"])
    assert {c["method"] for c in case["consents"]} == {"agent_confirmed"}


def test_without_a_draft_token(anon):
    r = anon.post(SUBMIT, json=submission_body(), expect=401)
    assert r.json()["code"] == "invalid_token"
    r = anon.post(SUBMIT, json=submission_body(), headers=bearer("0" * 48), expect=401)
    assert r.json()["code"] == "invalid_token"


def test_assisted_needs_a_role_that_assists(anon, signed_in):
    token = start_draft(anon)
    r = anon.post(SUBMIT, json=submission_body(assisted=True), headers=bearer(token), expect=403)
    assert r.json()["code"] == "forbidden"
    officer = signed_in("loan_officer")
    r = officer.post(SUBMIT, json=submission_body(assisted=True), headers=bearer(token), expect=403)
    assert r.json()["code"] == "forbidden"


def test_the_form_is_checked_before_anything_is_filed(anon):
    """Each refusal in the order the handler checks, on one draft with every file uploaded."""
    token = start_draft(anon)
    upload_all(anon, token)
    send = lambda body, status: anon.post(SUBMIT, json=body, headers=bearer(token), expect=status).json()["code"]  # noqa: E731

    assert send(submission_body(submissionKey="short"), 400) == "invalid_input"
    assert send(submission_body(loanType="mortgage"), 400) == "invalid_input"
    body = submission_body()
    body["loanData"]["productId"] = "match-personal"
    assert send(body, 400) == "product_unavailable"
    body["loanData"]["productId"] = "business"
    assert send(body, 400) == "product_unavailable"
    body["loanData"]["productId"] = "no-such-product"
    assert send(body, 400) == "product_unavailable"
    assert send(submission_body(amount=100), 400) == "invalid_amount"
    assert send(submission_body(amount=500000), 400) == "invalid_amount"
    assert send(submission_body(tenure=0), 400) == "invalid_tenure"
    assert send(submission_body(tenure=2.5), 400) == "invalid_tenure"
    assert send(submission_body(income="1000"), 400) == "not_eligible"
    assert send(submission_body(income=""), 400) == "not_eligible"
    assert send(submission_body(data_overrides={"personalInfo": {"firstName": "", "surname": ""}}), 400) == "invalid_input"
    assert send(submission_body(data_overrides={"personalInfo": {"email": "not-an-email"}}), 400) == "invalid_input"
    assert send(submission_body(people.email("loan_officer")), 403) == "staff_account"
    assert send(submission_body("changed@parity.test"), 409) == "email_changed"
    assert send(submission_body(consents={"dataProcessing": False}), 400) == "consent_required"
    assert send(submission_body(location=None), 400) == "location_required"
    assert send(submission_body(location={"latitude": 91, "longitude": 28}), 400) == "location_required"
    assert send(submission_body(location={"latitude": -15, "longitude": "east"}), 400) == "location_required"
    assert send(submission_body(branchId="nowhere"), 400) == "invalid_branch"


def test_every_required_document_must_be_attached(anon):
    token = start_draft(anon)
    upload_all(anon, token, ("payslips", "bankStatements", "nrcCopy", "passportPhoto"))
    r = anon.post(SUBMIT, json=submission_body(), headers=bearer(token), expect=400)
    assert r.json()["code"] == "missing_documents"
    # Uploaded but no longer attached in the form: still missing.
    upload(anon, token, "tpin")
    body = submission_body()
    body["data"]["documents"]["tpin"] = None
    r = anon.post(SUBMIT, json=body, headers=bearer(token), expect=400)
    assert r.json()["code"] == "missing_documents"


def test_the_applicant_must_have_confirmed_their_contact(anon, signed_in):
    # An agent started this draft, so nobody confirmed the address with a code.
    dsa = signed_in("dsa")
    token = start_draft(dsa, assisted=True)
    upload_all(dsa, token)
    r = anon.post(SUBMIT, json=submission_body(), headers=bearer(token), expect=409)
    assert r.json()["code"] == "verification_required"


def test_the_customers_consent_code(signed_in):
    dsa = signed_in("dsa")
    token = start_draft(dsa, assisted=True)
    upload_all(dsa, token)
    body = submission_body(assisted=True)
    r = dsa.post(SUBMIT, json=body, headers=bearer(token), expect=400)
    assert r.json()["code"] == "consent_code_required"
    # No code was ever sent: "expired".
    body["consentCode"] = "000000"
    r = dsa.post(SUBMIT, json=body, headers=bearer(token), expect=400)
    assert r.json()["code"] == "invalid_consent_code"
    real = consent_code(dsa)
    body["consentCode"] = "111111" if real != "111111" else "222222"
    for _ in range(5):
        r = dsa.post(SUBMIT, json=body, headers=bearer(token), expect=400)
        assert r.json()["code"] == "invalid_consent_code"
    r = dsa.post(SUBMIT, json=body, headers=bearer(token), expect=429)
    assert r.json()["code"] == "invalid_consent_code"


def test_a_referral_code_credits_the_agent(anon, signed_in, baseline):
    conn = baseline[0]
    conn.execute("UPDATE users SET referral_code = 'DANIEL1' WHERE email = %s", (people.email("dsa"),))
    app = submit_application(anon, referralCode="daniel1")
    case = wait_for_case(signed_in("admin"), app["id"])
    assert case["application"]["channel"] == "dsa" and case["application"]["referralCode"] == "DANIEL1"


def test_a_branch_picked_on_the_form(anon, signed_in):
    admin = signed_in("admin")
    put_setting(admin, "branches", {"list": [{"id": "lusaka", "name": "Lusaka", "town": "Lusaka"}]})
    app = submit_application(anon, branchId="lusaka")
    case = wait_for_case(admin, app["id"])
    assert case["application"]["branchId"] == "lusaka" and case["application"]["branchName"] == "Lusaka"
