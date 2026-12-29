"""The customer's side of a case: answering a request for information (a document, a reply),
accepting the offer (signing it), and withdrawing."""

import pytest

from harness import db, mail, people
from harness.client import Api

from tests import _workflow_helpers as h

CUSTOMER = people.email("customer")
OFFICER = people.email("loan_officer")


@pytest.fixture
def parties(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    customer = signed_in("customer")
    mail.clear()
    return admin, officer, manager, customer, case, case["application"]["id"]


def me(cid: str, suffix: str = "") -> str:
    return f"/api/v1/me/applications/{cid}{suffix}"


def test_answering_a_request_with_a_document_and_a_reply(parties):
    admin, officer, manager, customer, case, cid = parties
    ref = case["application"]["reference"]
    # Nothing asked yet.
    r = h.upload(customer, me(cid, "/documents"), fields={"slot": "payslips"}, expect=409).json()
    assert r == {"code": "invalid_state", "message": "We are not waiting for anything from you on this application."}
    customer.post(me(cid, "/respond"), json={"message": "Here you go."}, expect=409)

    h.to_appraisal(officer, cid)
    h.setup_act(officer, cid, "request_info", documents=["payslips"], message="Please send this month's payslip.")
    mail.clear()
    mine = customer.get(me(cid), expect=200, mask=h.UPLOAD_MASK).json()
    assert mine["application"]["status"] == "info_requested"

    r = customer.post(me(cid, "/respond"), json={}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "Write a reply or attach a document."}
    r = h.upload(customer, me(cid, "/documents"), fields={}, content=b"plain text", filename="a.txt", content_type="text/plain", expect=400).json()
    assert r["code"] == "unsupported_type"
    # A slot that wasn't asked for is filed as "something else".
    r = h.upload(customer, me(cid, "/documents"), fields={"slot": "nrcCopy", "label": "My NRC"}, filename="nrc.pdf", expect=200, mask=("slot",)).json()
    assert {k: r["document"][k] for k in ("label", "filename", "check")} == {"label": "My NRC", "filename": "nrc.pdf", "check": {"checked": False}}
    assert r["document"]["slot"].startswith("response.")
    r = h.upload(customer, me(cid, "/documents"), fields={"slot": "payslips"}, filename="payslip-may.pdf", expect=200, mask=("slot",)).json()
    assert (r["document"]["slot"], r["document"]["label"]) == ("payslips", "Latest three payslips")

    customer.post(me(cid, "/respond"), json={"message": "Here is my latest payslip."}, expect=200)
    settled = h.settled_case(officer, cid, lambda c: c["events"][0]["type"] == "prescreen")
    app = settled["application"]
    assert (app["status"], app["infoRequest"], app["state"]) == ("in_review", None, "appraisal")
    reply = next(e for e in settled["events"] if e["type"] == "info_response")
    assert (reply["message"], reply["fromStatus"], reply["toStatus"], reply["visibleToCustomer"]) == (
        "Here is my latest payslip.", "info_requested", "in_review", True)
    assert h.subjects_to(OFFICER) == [f"The applicant replied on {ref}"]
    officer.get(h.case_path(cid), expect=200, mask=h.UPLOAD_MASK)
    customer.post(me(cid, "/respond"), json={"message": "Again."}, expect=409)
    # The customer's uploads write no audit entry; the reply does.
    assert h.audit_actions(admin, cid)[-2:] == ["application.request_info", "application.info_response"]


def test_a_reply_can_be_just_the_documents(parties):
    admin, officer, manager, customer, case, cid = parties
    h.to_appraisal(officer, cid)
    h.setup_act(officer, cid, "request_info", message="Please send a bank statement for May.")
    h.upload(customer, me(cid, "/documents"), fields={"label": "May statement"}, filename="may.pdf", expect=200, mask=("slot",))
    customer.post(me(cid, "/respond"), json={}, expect=200)
    settled = h.settled_case(officer, cid, lambda c: c["events"][0]["type"] == "prescreen")
    assert next(e for e in settled["events"] if e["type"] == "info_response")["message"] == "Sent the requested documents"


def test_customers_only_reach_their_own_cases(recorder, parties, signed_in):
    admin, officer, manager, customer, case, cid = parties
    db.create_user(db.connect(), email="other@parity.test", name="Other Customer", role="customer", password=None)
    other = Api(recorder, "other customer")
    other.login_customer("other@parity.test")
    other.get(me(cid), expect=404)
    other.post(me(cid, "/withdraw"), json={}, expect=404)
    other.post(me(cid, "/accept"), json={"agreed": True, "signature": h.SIGNATURE}, expect=404)
    other.post(me(cid, "/respond"), json={"message": "Hello"}, expect=404)
    h.upload(other, me(cid, "/documents"), expect=404)
    # Staff use the case page, not these.
    r = officer.post(me(cid, "/withdraw"), json={}, expect=403).json()
    assert r["code"] == "forbidden"
    officer.post(me(cid, "/respond"), json={"message": "Hello"}, expect=403)


def test_accepting_the_offer(parties):
    admin, officer, manager, customer, case, cid = parties
    path = me(cid, "/accept")
    r = customer.post(path, json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r == {"code": "invalid_state", "message": "There is no offer waiting for you on this application."}
    h.to_offer(officer, manager, cid, case)
    r = customer.post(path, json={"signature": h.SIGNATURE}, expect=400).json()
    assert r == {"code": "agreement_required", "message": "Confirm that you have read the offer letter."}
    r = customer.post(path, json={"agreed": True}, expect=400).json()
    assert r == {"code": "signature_required", "message": "Type your full name as your signature."}
    r = customer.post(path, json={"agreed": True, "signature": {"name": "Chipo Customer", "image": "data:image/jpeg;base64,AAAA"}}, expect=400).json()
    assert r == {"code": "signature_required", "message": "Sign in the box first."}
    r = customer.post(path, json={"agreed": True, "signature": {"name": "Chipo Customer", "image": "data:image/png;base64,AAAAAAAA"}}, expect=400).json()
    assert r["code"] == "invalid_signature"
    assert customer.post(path, json={"agreed": True, "signature": h.SIGNATURE}, expect=200).json() == {"ok": True}
    settled = h.settled_case(officer, cid, h.accepted_ready)
    [signature] = settled["signatures"]
    assert signature["sealValid"] is True and signature["codeVerified"] is True and signature["capturedBy"] is None
    [consent] = [c for c in settled["consents"] if c["type"] == "offer"]
    assert consent["noticeVersion"].startswith("offer:K5000x6m:total K5250:signature ")
    assert h.audit_actions(admin, cid)[-3:] == ["application.offer_accepted", "application.documents_generated", "application.documents_sent"]
    r = customer.post(path, json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r["code"] == "invalid_state"


def test_an_expired_offer_cannot_be_accepted(parties):
    admin, officer, manager, customer, case, cid = parties
    h.to_offer(officer, manager, cid, case)
    db.connect().execute("UPDATE applications SET offer_expires_at = now() - interval '1 hour' WHERE id = %s", (cid,))
    r = customer.post(me(cid, "/accept"), json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r == {"code": "offer_expired", "message": "This offer has expired. You are welcome to apply again."}


def test_a_changed_offer_letter_cannot_be_signed(parties):
    """What the customer signs must be the very file they were shown (meta.sha256)."""
    admin, officer, manager, customer, case, cid = parties
    h.to_offer(officer, manager, cid, case)
    db.connect().execute(
        "UPDATE application_documents SET meta = jsonb_set(meta, '{sha256}', to_jsonb(repeat('0', 64))) "
        "WHERE application_id = %s AND slot = 'offer.offer_letter'", (cid,))
    r = customer.post(me(cid, "/accept"), json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r["code"] == "document_changed"
    assert r["message"].startswith("The offer letter has changed since it was issued.")


def test_withdrawing(parties):
    admin, officer, manager, customer, case, cid = parties
    r = customer.post(me(cid, "/withdraw"), json={"reason": "I found the money elsewhere."}, expect=200).json()
    assert r == {"ok": True}
    # The officer never worked on it, so a closed case is hidden from them now.
    officer.get(h.case_path(cid), expect=404)
    after = admin.get(h.case_path(cid), expect=200, mask=h.CASE_MASK).json()
    app = after["application"]
    assert (app["state"], app["status"], app["closedReason"]) == ("withdrawn", "withdrawn", "I found the money elsewhere.")
    event = after["events"][0]
    assert (event["message"], event["actorLabel"], event["visibleToCustomer"]) == ("Withdrawn: I found the money elsewhere.", "Chipo Customer", True)
    assert mail.messages_to(OFFICER, wait=1) == [] and mail.messages_to(CUSTOMER, wait=0.2) == []
    r = customer.post(me(cid, "/withdraw"), json={}, expect=409).json()
    assert r == {"code": "invalid_state", "message": "This application can no longer be withdrawn."}
    assert h.audit_actions(admin, cid)[-1] == "application.withdrawn"


def test_turning_down_the_offer(parties):
    admin, officer, manager, customer, case, cid = parties
    h.to_offer(officer, manager, cid, case)
    customer.post(me(cid, "/withdraw"), json={}, expect=200)
    after = officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK).json()
    assert after["application"]["closedReason"] == "Turned down the offer"
    assert after["events"][0]["message"] == "Offer turned down: Turned down the offer"
