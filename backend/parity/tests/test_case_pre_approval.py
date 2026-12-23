"""Pre-approved partner loans: a case held for its partner (409 held_for_partner), the partner
confirming employment, then issue_offer — or leave_pre_approval to the usual review."""

import json

import pytest

from harness import db, mail, people
from harness.client import Api

from tests import _workflow_helpers as h

CUSTOMER = people.email("customer")
PARTNER = {"id": "parity-mining", "name": "Parity Mining", "mouReference": "MOU-2026-7", "mouEndsOn": "2030-12-31", "active": True}


def _pre_approve_personal_loans(admin, max_amount=20000):
    admin.put("/api/v1/settings/partners", json={"list": [PARTNER]}, record=False, expect=200)
    product = next(p for p in admin.get("/api/v1/products", record=False, check_contract=False, expect=200).json()["products"] if p["id"] == "personal")
    product = {**product, "preApproval": {"enabled": True, "partnerId": PARTNER["id"], "maxAmount": max_amount}}
    admin.put("/api/v1/settings/products", json={"personal": product}, record=False, expect=200)


def _partner_staff(recorder) -> Api:
    db.create_user(db.connect(), email="hr@partner.test", name="Hilda HR", role="partner_staff", partner_id=PARTNER["id"])
    api = Api(recorder, "partner staff")
    api.login("hr@partner.test")
    return api


@pytest.fixture
def held(anon, signed_in, recorder):
    """A pre-approved case waiting for the partner to confirm employment."""
    admin = signed_in("admin")
    _pre_approve_personal_loans(admin)
    created = h.submit(anon)
    cid = created["id"]
    case = h.settled_case(admin, cid, lambda c: (c["application"]["preApproval"] or {}).get("stage") == "partner")
    mail.clear()
    return admin, _partner_staff(recorder), case, cid


def _confirm(partner, cid, version):
    partner.post(f"/api/v1/partner/requests/{cid}", json={"decision": "confirm", "version": version}, record=False, expect=200)


def test_a_held_case_is_the_partners_until_they_answer(held, signed_in):
    admin, partner, case, cid = held
    officer = signed_in("loan_officer")
    seen = officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK).json()
    assert seen["application"]["preApproval"]["stage"] == "partner"
    message = ("Waiting for Parity Mining to confirm the applicant works there. Until they answer, only their staff or a "
               "system administrator can act on this case.")
    for action, body in {"take": {}, "start_review": {}, "issue_offer": {}, "leave_pre_approval": {"rationale": "Full review."}}.items():
        r = h.act(officer, cid, action, expect=409, **body).json()
        assert r == {"code": "held_for_partner", "message": message}, action
    # A note still goes through.
    h.act(officer, cid, "note", message="Waiting for Parity Mining.")
    for path, body in [("/prescreen", None), ("/figures", {"netPay": 9000}), ("/crb", None),
                       ("/verifications", {"target": "document", "id": case["documents"][0]["id"], "status": "verified"}),
                       ("/stage-documents/send", None)]:
        r = officer.post(h.case_path(cid, path), json=body, expect=409).json()
        assert r["code"] == "held_for_partner", path
    # An administrator may act on it.
    r = h.act(admin, cid, "leave_pre_approval", rationale="The MoU is under review.").json()
    assert r["application"]["preApproval"]["stage"] == "review"
    assert r["events"][0]["message"] == "Taken off the pre-approval route for the usual review: The MoU is under review."


def _file_credit_profile(cid):
    """The bureau's report on the applicant, as a Product109 check files it."""
    report = {"product": "109", "found": True, "band": "Grade BB", "summary": "0 accounts on record, none in arrears.", "responseCode": 200,
              "identity": {"requestedNrc": h.APPLICANT_NRC, "reportedNrc": h.APPLICANT_NRC, "mismatch": False, "reportedName": "Chipo Customer"},
              "reportData": {"personalProfile": {"nationalID": h.APPLICANT_NRC, "fullName": "Chipo Customer"}, "scoreOutput": {"positiveScore": "640", "grade": "BB"},
                             "summary": {"openAccounts": {"mySector": 0, "otherSectors": 0}}, "accountList": []}}
    with db.connect() as connection:
        connection.execute("INSERT INTO crb_reports (application_id, provider, score, report) VALUES (%s, 'product109', 640, %s::jsonb)", [cid, json.dumps(report)])


def test_issue_the_offer_once_the_partner_confirms(held, signed_in):
    admin, partner, case, cid = held
    officer, dsa = signed_in("loan_officer"), signed_in("dsa")
    ref = case["application"]["reference"]
    _confirm(partner, cid, case["application"]["version"])
    h.settled_case(admin, cid, lambda c: c["application"]["preApproval"]["stage"] == "issue")
    mail.clear()
    # Issuing changes the case: take it first.
    h.act(officer, cid, "issue_offer", expect=403)
    h.setup_act(officer, cid, "take")
    # The stacks run as production, where the sample bureau's report can't support an offer.
    r = h.act(officer, cid, "issue_offer", expect=409).json()
    assert r == {"code": "invalid_state", "message": "The latest credit report is test data, not the applicant’s: run the credit check again, or send it to full review."}
    blocked = admin.get("/api/v1/audit?action=application.pre_approval_blocked", record=False, expect=200).json()
    assert [entry["detail"]["creditReport"] for entry in blocked["entries"]] == ["sample"]
    _file_credit_profile(cid)
    r = h.act(officer, cid, "issue_offer", expect=400, amount=50000).json()
    assert r == {"code": "invalid_amount", "message": "The pre-approved limit is K20,000."}
    r = h.act(dsa, cid, "issue_offer", expect=404)
    r = h.act(officer, cid, "issue_offer", conditions="Payroll deduction set up", mask=h.CASE_MASK + ("events", "documents", "stageDocuments")).json()
    app = r["application"]
    assert (app["state"], app["status"], app["approvedAmount"]) == ("approved", "approved", 5000)
    assert app["preApproval"]["stage"] == "issued" and app["preApproval"]["issued"]["byName"] == "Oscar Officer"
    assert [c["text"] for c in app["checks"]["conditions"]] == ["Payroll deduction set up"]
    decision = r["appraisals"][0]
    assert decision["rationale"] == "Pre-approved under the Parity Mining MoU (MOU-2026-7); employment confirmed by Hilda HR."
    settled = h.settled_case(officer, cid, h.offer_ready)
    assert ("Offer issued: K5,000 over 6 months, pre-approved under the Parity Mining MoU. Conditions: Payroll deduction set up"
            in h.messages(settled))
    assert h.subjects_to(CUSTOMER, at_least=2) == [f"Documents to sign for {ref}", f"Your loan has been approved — application {ref}"]
    officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK)
    r = h.act(officer, cid, "issue_offer", expect=409).json()
    assert r == {"code": "invalid_state", "message": "This case isn’t waiting for its offer."}
    r = h.act(officer, cid, "leave_pre_approval", expect=409, rationale="Too late.").json()
    assert r == {"code": "invalid_state", "message": "This case isn’t on the pre-approval route."}


def test_leave_the_pre_approval_route(held, signed_in):
    admin, partner, case, cid = held
    officer = signed_in("loan_officer")
    _confirm(partner, cid, case["application"]["version"])
    h.settled_case(admin, cid, lambda c: c["application"]["preApproval"]["stage"] == "issue")
    h.setup_act(officer, cid, "take")
    r = h.act(officer, cid, "leave_pre_approval", expect=400, rationale="no").json()
    assert r == {"code": "invalid_input", "message": "Say why it needs the full review."}
    r = h.act(officer, cid, "leave_pre_approval", reason="The payslip shows a different employer.").json()
    assert r["application"]["preApproval"]["stage"] == "review"
    assert r["application"]["preApproval"]["movedBy"] == "Oscar Officer"
    # Back on the usual route: start the review as any case.
    r = h.act(officer, cid, "start_review").json()
    assert r["events"][0]["message"] == "Review started"


def test_issue_offer_on_an_ordinary_case(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.setup_act(officer, cid, "take")
    r = h.act(officer, cid, "issue_offer", expect=409).json()
    assert r == {"code": "invalid_state", "message": "This case isn’t waiting for its offer."}
    r = h.act(officer, cid, "leave_pre_approval", expect=409, rationale="Full review please.").json()
    assert r == {"code": "invalid_state", "message": "This case isn’t on the pre-approval route."}
