"""The default workflow end to end: submitted → review → recommend → approve → offer →
the customer signs and accepts → paid out. State, timeline, emails and notifications at each step."""

from harness import mail, people

from tests import _workflow_helpers as h

CUSTOMER = people.email("customer")
OFFICER = people.email("loan_officer")
MANAGER = people.email("sales_manager")
# Responses that race the background work an action starts (offer and stage documents are
# made while the case is being read back): those parts are left to the settled GET after.
RACING = h.CASE_MASK + ("events", "documents", "stageDocuments", "signatures")


def test_default_workflow_from_submission_to_payout(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    ref = case["application"]["reference"]
    customer = signed_in("customer")
    mail.clear()

    # Submitted: at Pre-screening, nobody's yet.
    r = officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK).json()
    assert (r["application"]["state"], r["application"]["status"], r["application"]["version"]) == ("submitted", "submitted", 0)
    assert [a["id"] for a in r["workflow"]["actions"]] == ["start_review"]

    # Start the review: a claiming move, so the officer becomes the case's officer.
    r = h.act(officer, cid, "start_review", version=0).json()
    app = r["application"]
    assert (app["state"], app["status"], app["version"]) == ("appraisal", "in_review", 1)
    assert app["assignedOfficerName"] == "Oscar Officer"
    first = r["events"][0]
    assert (first["type"], first["message"], first["visibleToCustomer"]) == ("status", "Review started", True)
    assert (first["fromStatus"], first["toStatus"]) == ("submitted", "in_review")
    assert first["detail"] == {"fromState": "submitted", "toState": "appraisal"}

    # Appraisal: the loan terms first (the product's defaults), then on to Underwriting.
    r = h.act(officer, cid, "save_terms").json()
    assert r["application"]["terms"]["amount"] == 5000 and r["application"]["terms"]["tenure"] == 6
    assert r["events"][0]["message"].startswith("Loan terms saved: K5,000 over 6 months")
    r = h.act(officer, cid, "transition", actionId="appraised").json()
    assert (r["application"]["state"], r["application"]["status"]) == ("in_review", "in_review")
    assert r["events"][0]["message"] == "Approve"

    # Underwriting: every required document verified, then on to the credit decision.
    documents = [d for d in r["documents"] if d["source"] == "applicant"]
    for index, document in enumerate(documents):
        last = index == len(documents) - 1
        r = officer.post(h.case_path(cid, "/verifications"), json={"target": "document", "id": document["id"], "status": "verified"},
                         expect=200, record=last, mask=h.CASE_MASK).json()
    assert r["events"][0]["message"] == "Verified the passport-sized photo"
    checked = r["application"]["verifications"]["documents"]
    assert sorted(checked) == sorted(d["id"] for d in documents)
    assert {(c["status"], c["byName"], c["note"]) for c in checked.values()} == {("verified", "Oscar Officer", None)}
    r = h.act(officer, cid, "transition", actionId="underwritten").json()
    assert r["application"]["state"] == "decision"

    # Recommend: the managers who decide are told.
    r = h.act(officer, cid, "recommend", verdict="approve", rationale="Affordable and well documented.").json()
    assert (r["application"]["state"], r["application"]["status"]) == ("pending_approval", "pending_approval")
    assert r["events"][0]["message"] == "Recommended approval of K5,000 over 6 months: Affordable and well documented."
    assert r["appraisals"][0]["kind"] == "recommendation"
    assert f"{ref} is waiting for a decision" in h.subjects_to(MANAGER)
    mail.clear()

    # Approve (a second person: four eyes): the offer, with its deadline, and the customer told.
    r = h.act(manager, cid, "decide", verdict="approve", rationale="Agreed.", mask=RACING).json()
    app = r["application"]
    assert (app["state"], app["status"]) == ("approved", "approved")
    assert app["approvedAmount"] == 5000 and app["approvedTenure"] == 6 and app["offerExpiresAt"]
    settled = h.settled_case(manager, cid, h.offer_ready)
    assert h.messages(settled)[:2] == ["Sent to the applicant to sign: Offer letter", "Approved K5,000 over 6 months"]
    customer_mail = h.subjects_to(CUSTOMER, at_least=2)
    assert customer_mail == [f"Documents to sign for {ref}", f"Your loan has been approved — application {ref}"]
    assert f"{ref} was approved" in h.subjects_to(OFFICER)
    officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK)
    mail.clear()

    # The customer sees the offer, signs and accepts it.
    mine = customer.get(f"/api/v1/me/applications/{cid}", expect=200, mask=h.CASE_MASK).json()
    customer.post(f"/api/v1/me/applications/{cid}/accept", json={"agreed": True, "signature": h.SIGNATURE}, expect=200)
    settled = h.settled_case(officer, cid, h.accepted_ready)
    app = settled["application"]
    assert (app["state"], app["status"]) == ("accepted", "accepted") and app["acceptedAt"]
    [signature] = settled["signatures"]
    assert signature["sealValid"] is True and signature["signerName"] == "Chipo Customer"
    assert [d["kind"] for d in signature["documents"]] == ["offer_letter"]
    assert h.stage_document(settled, "offer_letter")["status"] == "signed"
    offer_consent = [c for c in settled["consents"] if c["type"] == "offer"]
    assert len(offer_consent) == 1 and offer_consent[0]["method"] == "signature_and_code"
    assert "Offer accepted and signed by Chipo Customer" in h.messages(settled)
    assert f"{ref}: offer accepted" in h.subjects_to(OFFICER)
    assert h.subjects_to(CUSTOMER) == [f"Documents to sign for {ref}"]
    officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK, **h.OFFER_CONSENT_GET)
    mail.clear()

    # Loan Booking: paid out. No conditions were set, so nothing holds it.
    r = h.act(officer, cid, "mark_disbursed").json()
    app = r["application"]
    assert (app["state"], app["status"]) == ("paid_out", "disbursed")
    assert app["terms"]["paidOutOn"]
    assert (r["events"][0]["message"], r["events"][0]["visibleToCustomer"]) == ("Paid out", True)
    assert r["workflow"]["actions"] == []
    customer.get(f"/api/v1/me/applications/{cid}", expect=200, mask=h.CASE_MASK)

    assert h.audit_actions(admin, cid) == [
        "application.submitted", "application.crb_checked", "application.start_review", "application.save_terms", "application.transition",
        "application.verification_verified", "application.verification_verified", "application.verification_verified",
        "application.verification_verified", "application.verification_verified", "application.transition",
        "application.recommend", "application.decide", "application.documents_sent",
        "application.offer_accepted", "application.documents_generated", "application.documents_sent",
        "application.mark_disbursed",
    ]
    assert mine["application"]["status"] == "approved"


def test_staff_notifications_follow_the_case(anon, signed_in):
    """Who is told what, in the app: the decider when a case awaits them, the officer when it is decided."""
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    h.to_offer(officer, manager, cid, case)
    manager.get("/api/v1/notifications", expect=200)
    officer.get("/api/v1/notifications", expect=200)


def test_decline_tells_the_customer(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    ref = case["application"]["reference"]
    h.to_pending_approval(officer, cid, case)
    mail.clear()
    r = h.act(manager, cid, "decide", verdict="decline", rationale="Too much existing debt.").json()
    app = r["application"]
    assert (app["state"], app["status"]) == ("declined", "declined") and app["decidedAt"]
    event = r["events"][0]
    assert (event["message"], event["visibleToCustomer"]) == ("Declined: Too much existing debt.", True)
    assert event["detail"]["customerMessage"] == "We were not able to approve this application."
    assert h.subjects_to(CUSTOMER) == [f"An update on your application — application {ref}"]
    assert f"{ref} was declined" in h.subjects_to(OFFICER)
    signed_in("customer").get(f"/api/v1/me/applications/{cid}", expect=200, mask=h.CASE_MASK)
