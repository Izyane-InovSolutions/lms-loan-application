"""Partner requests: a partner's own staff see, open and answer their pre-approved applicants.

api/_handlers/partners.js:95-121, api/_lib/preApproval.js (partnerFilter, pendingRequest, decideRequest).
Each case goes through the real submission and the after-response chain (enterPreApproval).
"""

import pytest

from harness import mail, people
from harness.client import Api
from tests import _partners_helpers as h

REQUESTS = "/api/v1/partner/requests"
MISSING = "00000000-0000-4000-8000-000000000000"


@pytest.fixture
def admin(signed_in) -> Api:
    api = signed_in("admin")
    h.partners_ready(api)
    return api


@pytest.fixture
def acme(admin, recorder) -> Api:
    return h.partner_api(recorder, h.ACME_STAFF, "acme_staff")


@pytest.fixture
def zamco(admin, recorder) -> Api:
    return h.partner_api(recorder, h.ZAMCO_STAFF, "zamco_staff")


@pytest.fixture
def unlinked(admin, recorder) -> Api:
    return h.partner_api(recorder, h.UNLINKED_STAFF, "unlinked_partner_staff")


def case_of(admin: Api, application_id: str) -> dict:
    return admin.get(f"/api/v1/applications/{application_id}", record=False, check_contract=False, expect=200).json()


# --- GET /partner/requests ----------------------------------------------------------------------


def test_queue_is_scoped_to_the_viewers_partner(admin, anon, acme, zamco, unlinked):
    filed = h.pending_request(admin, anon)
    r = acme.get(REQUESTS, expect=200)
    assert [entry["id"] for entry in r.json()["requests"]] == [filed["id"]]
    assert r.json()["requests"][0]["staffMatch"]["onList"] is True
    acme.get(f"{REQUESTS}?view=recent", expect=200)
    acme.get(f"{REQUESTS}?view=anything-else", expect=200)
    # Another partner's staff, and partner staff without a partner, see nothing (not a 403).
    assert zamco.get(REQUESTS, expect=200).json() == {"requests": []}
    assert unlinked.get(REQUESTS, expect=200).json() == {"requests": []}
    # Scope "all" (an administrator) sees every partner's requests.
    assert len(admin.get(REQUESTS, expect=200).json()["requests"]) == 1


def test_queue_with_nothing_waiting(admin, acme):
    acme.get(REQUESTS, expect=200)
    acme.get(f"{REQUESTS}?view=recent", expect=200)


def test_a_case_on_no_partners_route_is_not_listed(admin, anon, acme):
    """A product that isn't pre-approved: the case never reaches any queue."""
    admin.put("/api/v1/settings/products", json={"personal": {**_personal_without_pre_approval(admin)}},
              record=False, check_contract=False, expect=200)
    filed = h.submit(anon)
    h.wait_for_case(admin, filed["id"])
    admin.get(REQUESTS, expect=200)
    acme.get(REQUESTS, expect=200)


def _personal_without_pre_approval(admin: Api) -> dict:
    product = h.personal_product(admin)
    keep = ("name", "enabled", "minAmount", "maxAmount", "exampleAmount", "minTenure", "maxTenure", "defaultTenure",
            "interestRate", "interestBasis", "facilityFee", "facilityFeeType", "documents")
    return {**{k: product[k] for k in keep}, "preApproval": {"enabled": False}}


# --- GET /partner/requests/{id} ----------------------------------------------------------------


def test_request_detail_is_audited(admin, anon, acme):
    filed = h.pending_request(admin, anon)
    r = acme.get(f"{REQUESTS}/{filed['id']}", expect=200)
    request = r.json()["request"]
    assert {d["slot"] for d in request["documents"]} == {"payslips", "nrcCopy", "passportPhoto"}
    assert request["applicant"]["nationality"] == "Zambia" and request["nrc"] == h.APPLICANT_NRC
    h.audit_entries(admin, "partner.request_viewed", expect=200)


def test_request_detail_outside_the_partner_is_404(admin, anon, zamco, unlinked, acme):
    filed = h.pending_request(admin, anon)
    for api in (zamco, unlinked):
        assert api.get(f"{REQUESTS}/{filed['id']}", expect=404).json()["code"] == "not_found"
    acme.get(f"{REQUESTS}/{MISSING}", expect=404)
    acme.get(f"{REQUESTS}/not-a-uuid", expect=404)
    # Nothing was viewed.
    h.audit_entries(admin, "partner.request_viewed", expect=200)


# --- GET /partner/requests/{id}/documents/{documentId} --------------------------------------


def test_documents_the_partner_may_open(admin, anon, acme):
    filed = h.pending_request(admin, anon)
    documents = acme.get(f"{REQUESTS}/{filed['id']}", record=False, expect=200).json()["request"]["documents"]
    by_slot = {d["slot"]: d["id"] for d in documents}
    pdf = acme.get(f"{REQUESTS}/{filed['id']}/documents/{by_slot['nrcCopy']}", expect=200)
    assert pdf.content == h.PDF and pdf.headers["content-disposition"] == 'inline; filename="nrcCopy.pdf"'
    assert pdf.headers["content-length"] == str(len(h.PDF))
    png = acme.get(f"{REQUESTS}/{filed['id']}/documents/{by_slot['passportPhoto']}", expect=200)
    assert png.content == h.PNG and png.headers["content-type"] == "image/png"
    h.audit_entries(admin, "partner.document_viewed", expect=200)


def test_documents_the_partner_may_not_open(admin, anon, acme, zamco):
    filed = h.pending_request(admin, anon)
    case = case_of(admin, filed["id"])
    by_slot = {d["slot"]: d["id"] for d in case["documents"]}
    # Bank statements and the TPIN certificate are on the case, but not for the partner.
    for slot in ("bankStatements", "tpin"):
        r = acme.get(f"{REQUESTS}/{filed['id']}/documents/{by_slot[slot]}", expect=404)
        assert r.json()["code"] == "not_found"
    acme.get(f"{REQUESTS}/{filed['id']}/documents/{MISSING}", expect=404)
    zamco.get(f"{REQUESTS}/{filed['id']}/documents/{by_slot['nrcCopy']}", expect=404)
    acme.get(f"{REQUESTS}/not-a-uuid/documents/{by_slot['nrcCopy']}", expect=404)
    h.audit_entries(admin, "partner.document_viewed", expect=200)


# --- POST /partner/requests/{id}: the answer -------------------------------------------------


def test_confirm_sends_the_case_to_offer_issuance(admin, anon, acme, signed_in):
    filed = h.pending_request(admin, anon)
    version = acme.get(REQUESTS, record=False, expect=200).json()["requests"][0]["version"]
    url = f"{REQUESTS}/{filed['id']}"
    # Check order: stale version before the decision is looked at.
    assert acme.post(url, json={"version": version + 5, "decision": "maybe"}, expect=409).json()["code"] == "stale"
    assert acme.post(url, json={"decision": "confirm"}, expect=409).json()["code"] == "stale"
    assert acme.post(url, json={"version": version, "decision": "maybe"}, expect=400).json()["code"] == "invalid_input"
    r = acme.post(url, json={"version": str(version), "decision": "confirm", "employeeNumber": " EMP-0001-B ", "note": "Works in finance"}, expect=200)
    decision = r.json()["request"]["partnerDecision"]
    assert r.json()["request"]["stage"] == "issue" and decision["confirmed"] is True and decision["employeeNumber"] == "EMP-0001-B"
    # Once answered: gone from the queue, the detail and the documents; listed under recent.
    acme.get(REQUESTS, expect=200)
    acme.get(f"{REQUESTS}?view=recent", expect=200)
    assert acme.get(url, expect=404).json()["code"] == "not_found"
    assert acme.post(url, json={"version": version + 1, "decision": "confirm"}, expect=409).json()["code"] == "invalid_state"
    h.audit_entries(admin, "partner.employment_confirmed", expect=200)
    # The case: stage issue, with a timeline entry.
    case = case_of(admin, filed["id"])
    assert case["application"]["preApproval"]["stage"] == "issue"
    assert any("Acme Mining confirmed employment (employee no. EMP-0001-B): Works in finance. Ready to issue the offer." == e["message"] for e in case["events"])
    # Those who issue offers are told (bell and email).
    officer = signed_in("loan_officer")
    bell = officer.get("/api/v1/notifications", record=False, check_contract=False, expect=200).json()
    assert any(n["type"] == "pre_approval_ready" for n in bell["notifications"])
    subjects = [m["Subject"] for m in mail.messages_to(people.email("loan_officer"), at_least=2)]
    assert any(filed["reference"] in s and "Issue the offer" in s for s in subjects), subjects


def test_confirm_without_an_employee_number_keeps_the_staff_lists(admin, anon, acme):
    filed = h.pending_request(admin, anon)
    r = acme.post(f"{REQUESTS}/{filed['id']}", json={"version": 1, "decision": "confirm"}, expect=200)
    assert r.json()["request"]["partnerDecision"]["employeeNumber"] == "EMP-0001"


def test_refuse_needs_a_reason_and_goes_to_full_review(admin, anon, acme):
    filed = h.pending_request(admin, anon)
    url = f"{REQUESTS}/{filed['id']}"
    assert acme.post(url, json={"version": 1, "decision": "refuse"}, expect=400).json()["code"] == "note_required"
    assert acme.post(url, json={"version": 1, "decision": "refuse", "note": "  ab  "}, expect=400).json()["code"] == "note_required"
    r = acme.post(url, json={"version": 1, "decision": "refuse", "note": "Not on our payroll", "employeeNumber": "X-1"}, expect=200)
    assert r.json()["request"]["stage"] == "review" and r.json()["request"]["partnerDecision"]["employeeNumber"] is None
    acme.get(f"{REQUESTS}?view=recent", expect=200)
    h.audit_entries(admin, "partner.employment_refused", expect=200)
    case = case_of(admin, filed["id"])
    assert case["application"]["preApproval"]["reason"] == "Acme Mining did not confirm employment: Not on our payroll"


def test_over_the_limit_and_not_on_the_list(admin, anon, acme):
    """Above the pre-approved limit (K20,000): confirming sends it to the usual review."""
    filed = h.pending_request(admin, anon, email=h.OTHER_APPLICANT_EMAIL, nrc=h.OTHER_APPLICANT_NRC,
                              first="Mwansa", surname="Kunda", amount=25000)
    r = acme.get(REQUESTS, expect=200)
    assert r.json()["requests"][0]["staffMatch"]["onList"] is False and r.json()["requests"][0]["overLimit"]
    r = acme.post(f"{REQUESTS}/{filed['id']}", json={"version": 1, "decision": "confirm"}, expect=200)
    assert r.json()["request"]["stage"] == "review"


def test_answers_outside_the_partner_are_404(admin, anon, zamco, unlinked, acme):
    filed = h.pending_request(admin, anon)
    for api in (zamco, unlinked):
        r = api.post(f"{REQUESTS}/{filed['id']}", json={"version": 1, "decision": "confirm"}, expect=404)
        assert r.json()["code"] == "not_found"
    acme.post(f"{REQUESTS}/{MISSING}", json={"version": 1, "decision": "confirm"}, expect=404)
    acme.post(f"{REQUESTS}/not-a-uuid", json={"version": 1, "decision": "confirm"}, expect=404)
    acme.get(REQUESTS, expect=200)


# --- Who may ----------------------------------------------------------------------------------

ROUTES = [
    ("GET", REQUESTS, None),
    ("GET", f"{REQUESTS}/{MISSING}", None),
    ("GET", f"{REQUESTS}/{MISSING}/documents/{MISSING}", None),
    ("POST", f"{REQUESTS}/{MISSING}", {"version": 1, "decision": "confirm"}),
]


@pytest.mark.parametrize("method, path, body", ROUTES)
def test_signed_out(anon, method, path, body):
    assert anon.request(method, path, json=body, expect=401).json()["code"] == "unauthenticated"


@pytest.mark.parametrize("role", ["loan_officer", "sales_manager", "dsa"])
@pytest.mark.parametrize("method, path, body", ROUTES)
def test_wrong_role(signed_in, role, method, path, body):
    assert signed_in(role).request(method, path, json=body, expect=403).json()["code"] == "forbidden"


def test_customer_is_refused(signed_in):
    signed_in("customer").get(REQUESTS, expect=403)
