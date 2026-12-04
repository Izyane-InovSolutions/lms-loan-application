"""Documents a workflow stage sends the applicant: on the default workflow, the facility letter
the Loan Booking stage (after acceptance) sends to sign. The customer signs it online or
uploads a signed copy; staff send it again and mark a copy received."""

import pytest

from harness import config, db, mail, people

from tests import _workflow_helpers as h

CUSTOMER = people.email("customer")
OFFICER = people.email("loan_officer")


@pytest.fixture
def accepted(anon, signed_in):
    """A case the customer accepted: the facility letter is out for signature."""
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    customer = signed_in("customer")
    cid = case["application"]["id"]
    settled = h.to_accepted(officer, manager, customer, cid, case)
    facility = h.stage_document(settled, "loan_agreement")
    offer = h.stage_document(settled, "offer_letter")
    return admin, officer, customer, settled, cid, facility["id"], offer["id"]


def me(cid, document_id, what):
    return f"/api/v1/me/applications/{cid}/stage-documents/{document_id}/{what}"


def test_staff_send_the_documents_again(accepted):
    admin, officer, customer, case, cid, facility, offer = accepted
    ref = case["application"]["reference"]
    r = officer.post(h.case_path(cid, "/stage-documents/send"), expect=200, mask=h.CASE_MASK).json()
    assert r["events"][0]["message"] == "Sent again to the applicant to sign: Facility letter"
    assert h.stage_document(r, "loan_agreement")["status"] == "sent"
    assert h.subjects_to(CUSTOMER) == [f"Documents to sign for {ref}"]
    assert h.audit_actions(admin, cid)[-1] == "application.documents_sent"


def test_the_customer_signs_online(accepted):
    admin, officer, customer, case, cid, facility, offer = accepted
    ref = case["application"]["reference"]
    r = customer.post(me(cid, facility, "sign"), json={"signature": h.SIGNATURE}, expect=400).json()
    assert r == {"code": "agreement_required", "message": "Confirm that you have read the facility letter."}
    r = customer.post(me(cid, facility, "sign"), json={"agreed": True, "signature": {"name": "Chipo"}}, expect=400).json()
    assert r == {"code": "signature_required", "message": "Sign in the box first."}
    r = customer.post(me(cid, offer, "sign"), json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r == {"code": "invalid_state", "message": "You sign this when you accept your offer."}
    customer.post(me(cid, "00000000-0000-4000-8000-000000000000", "sign"), json={"agreed": True, "signature": h.SIGNATURE}, expect=404)

    assert customer.post(me(cid, facility, "sign"), json={"agreed": True, "signature": h.SIGNATURE}, expect=200).json() == {"ok": True}
    after = h.settled_case(officer, cid, lambda c: h.stage_document(c, "loan_agreement")["status"] == "signed")
    assert after["events"][0]["message"] == "Facility letter signed by Chipo Customer"
    assert [s["sealValid"] for s in after["signatures"]] == [True, True]
    assert sorted(d["kind"] for s in after["signatures"] for d in s["documents"]) == ["loan_agreement", "offer_letter"]
    assert f"{ref}: facility letter signed" in h.subjects_to(OFFICER)
    officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK, **h.OFFER_CONSENT_GET)

    r = customer.post(me(cid, facility, "sign"), json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r == {"code": "already_done", "message": "We already have this document signed."}
    r = officer.post(h.case_path(cid, f"/stage-documents/{facility}/received"), json={}, expect=409).json()
    assert r == {"code": "already_done", "message": "This document is already signed online."}
    r = officer.post(h.case_path(cid, "/stage-documents/send"), expect=409).json()
    assert r == {"code": "nothing_to_send", "message": "Every document at this stage is already signed or received."}
    assert h.audit_actions(admin, cid)[-1] == "application.document_signed"


def test_the_customer_uploads_a_signed_copy_and_staff_receive_it(accepted):
    admin, officer, customer, case, cid, facility, offer = accepted
    ref = case["application"]["reference"]
    r = h.upload(customer, me(cid, facility, "upload"), content=b"hello", filename="x.txt", content_type="text/plain", expect=400).json()
    assert r["code"] == "unsupported_type"
    customer.post(me(cid, facility, "upload"), data=h.multipart({})[0], headers=h.multipart({})[1], expect=400)
    assert h.upload(customer, me(cid, facility, "upload"), filename="facility-signed.pdf", expect=200).json() == {"ok": True}
    after = h.settled_case(officer, cid, lambda c: h.stage_document(c, "loan_agreement")["status"] != "sent")
    document = h.stage_document(after, "loan_agreement")
    assert document["done"] is False and document["uploadedDocumentId"]
    assert after["events"][0]["message"] == "Sent a signed copy of the facility letter"
    assert f"{ref}: signed facility letter to check" in h.subjects_to(OFFICER)
    officer.get(h.case_path(cid), expect=200, mask=h.UPLOAD_MASK, **h.OFFER_CONSENT_GET)

    officer.post(h.case_path(cid, "/stage-documents/00000000-0000-4000-8000-000000000000/received"), json={}, expect=404)
    r = officer.post(h.case_path(cid, f"/stage-documents/{facility}/received"), json={"note": "Signature matches the NRC."},
                     expect=200, mask=h.UPLOAD_MASK, **h.OFFER_CONSENT_GET).json()
    event = r["events"][0]
    assert event["message"] == "Facility letter received (the uploaded copy checked): Signature matches the NRC."
    assert event["detail"] == {"customerMessage": "We received your signed facility letter."}
    assert h.stage_document(r, "loan_agreement")["status"] == "received"
    r = officer.post(h.case_path(cid, f"/stage-documents/{facility}/received"), json={}, expect=409).json()
    assert r == {"code": "already_done", "message": "This document is already marked received."}
    r = h.upload(customer, me(cid, facility, "upload"), expect=409).json()
    assert r == {"code": "already_done", "message": "We already have this document signed."}
    assert h.audit_actions(admin, cid)[-2:] == ["application.document_uploaded", "application.document_received"]


def test_a_paper_copy_received(accepted):
    admin, officer, customer, case, cid, facility, offer = accepted
    r = officer.post(h.case_path(cid, f"/stage-documents/{facility}/received"), json={}, expect=200, mask=h.CASE_MASK,
                     **h.OFFER_CONSENT_GET).json()
    assert r["events"][0]["message"] == "Facility letter received (a paper copy)"


def test_a_changed_or_missing_document_cannot_be_signed(accepted):
    admin, officer, customer, case, cid, facility, offer = accepted
    conn = db.connect()
    conn.execute("UPDATE application_documents SET meta = jsonb_set(meta, '{sha256}', to_jsonb(repeat('0', 64))) WHERE id = %s", (facility,))
    r = customer.post(me(cid, facility, "sign"), json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r["code"] == "document_changed"
    assert r["message"].startswith("The facility letter has changed since it was issued.")
    pathname = conn.execute("SELECT pathname FROM application_documents WHERE id = %s", (facility,)).fetchone()[0]
    stored = config.RUN_DIR / "node" / "blob" / pathname
    assert stored.exists(), stored
    stored.unlink()
    r = customer.post(me(cid, facility, "sign"), json={"agreed": True, "signature": h.SIGNATURE}, expect=410).json()
    assert r["code"] == "gone"
    assert r["message"].startswith("The facility letter is missing from storage.")


def test_stages_without_documents_and_closed_cases(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.to_appraisal(officer, cid)
    r = officer.post(h.case_path(cid, "/stage-documents/send"), expect=409).json()
    assert r == {"code": "no_documents", "message": "This stage doesn’t send the applicant any documents."}
    signed_in("legal_officer").post(h.case_path(cid, "/stage-documents/send"), expect=403)
    signed_in("customer").post(h.case_path(cid, "/stage-documents/send"), expect=403)
    h.setup_act(officer, cid, "withdraw", reason="The customer asked us to stop.")
    r = admin.post(h.case_path(cid, "/stage-documents/send"), expect=409).json()
    assert r == {"code": "invalid_state", "message": "This case is closed."}
    officer.post(h.case_path(cid, "/stage-documents/send"), expect=403)
