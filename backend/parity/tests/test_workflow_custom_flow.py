"""Actions only a workflow published from the editor reaches: tracked stages (complete_stage,
reopen_stage, stage_order), a state's required checks (checks_incomplete), and an offer stage
that sends a required document instead of the offer letter (approve_offer, documents_outstanding).

Node caches each workflow version by number for the life of the process, so every test here
publishes exactly the same version 2 (`custom_definition`): a different v2 would read stale.
"""

import copy

from harness import people

from tests import _workflow_helpers as h

OFFICER = people.email("loan_officer")


def custom_definition(published: dict) -> dict:
    """Version 1 with Appraisal and Underwriting tracked as steps, the identity check required at
    the credit decision, and the Offer stage sending a required facility letter (no offer letter)."""
    definition = copy.deepcopy(published)
    for state in definition["states"]:
        if state["id"] in ("appraisal", "in_review"):
            state["trackProgress"] = True
        if state["id"] == "decision":
            state["requiredChecks"] = ["identity"]
        if state["id"] == "approved":
            state["documents"] = [{"kind": "loan_agreement", "required": True}]
        if state["id"] == "accepted":
            state["documents"] = []
    return definition


def publish_custom_flow(admin) -> None:
    editor = admin.get("/api/v1/admin/workflow", record=False, check_contract=False, expect=200).json()
    definition = custom_definition(editor["published"]["definition"])
    admin.put("/api/v1/admin/workflow/draft", json={"definition": definition, "note": "Parity custom flow"}, record=False,
              check_contract=False, expect=200)
    r = admin.post("/api/v1/admin/workflow/publish", json={"note": "Parity custom flow"}, record=False, check_contract=False, expect=200)
    assert r.json()["published"]["version"] == 2


def test_tracked_stages_complete_and_reopen(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    publish_custom_flow(admin)
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    assert case["application"]["workflowVersion"] == 2
    h.to_appraisal(officer, cid)

    r = h.act(officer, cid, "complete_stage", expect=400, stage="decision").json()
    assert r == {"code": "invalid_input", "message": "This stage isn’t part of this case’s flow."}
    r = h.act(officer, cid, "complete_stage", expect=409, stage="in_review").json()
    assert r == {"code": "stage_order", "message": "Finish “Appraisal” first."}
    r = h.act(officer, cid, "complete_stage", expect=409, stage="appraisal").json()
    assert r["code"] == "terms_incomplete"
    h.setup_act(officer, cid, "save_terms")
    r = h.act(officer, cid, "complete_stage", stage="appraisal", note="Terms agreed.").json()
    assert r["application"]["state"] == "in_review"
    assert r["application"]["stageProgress"]["appraisal"]["done"] is True
    assert r["events"][0]["message"] == "Appraisal: done (Terms agreed.)"
    assert [(s["id"], s["current"], s["reopenable"]) for s in r["workflow"]["steps"]] == [("appraisal", False, True), ("in_review", True, False)]

    r = h.act(officer, cid, "reopen_stage", expect=400, stage="in_review", reason="Not done yet.").json()
    assert r == {"code": "invalid_input", "message": "This stage isn’t done."}
    r = h.act(officer, cid, "reopen_stage", expect=400, stage="appraisal", reason="no").json()
    assert r == {"code": "invalid_input", "message": "Say why the stage is being reopened."}
    r = h.act(officer, cid, "reopen_stage", stage="appraisal", reason="The amount changed.").json()
    assert r["application"]["state"] == "appraisal" and r["application"]["stageProgress"] == {}
    assert r["events"][0]["message"] == "Appraisal: reopened (The amount changed.)"
    # Not taken: the sales manager can't reopen it.
    h.act(manager, cid, "complete_stage", expect=403, stage="appraisal")

    h.setup_act(officer, cid, "complete_stage", stage="appraisal")
    h.verify_documents(officer, cid, case)
    r = h.act(officer, cid, "complete_stage", stage="in_review").json()
    assert r["application"]["state"] == "decision"
    r = h.act(officer, cid, "complete_stage", expect=409, stage="appraisal").json()
    assert r == {"code": "invalid_state", "message": "Every stage here is already done."}
    # The credit decision is in the same part of the journey: a step before it can still be reopened.
    r = h.act(officer, cid, "reopen_stage", stage="in_review", reason="The employer letter is missing.").json()
    assert r["application"]["state"] == "in_review" and "appraisal" in r["application"]["stageProgress"]
    assert r["events"][0]["message"] == "Underwriting: reopened (The employer letter is missing.)"


def test_required_checks_and_a_staff_approved_offer(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    customer = signed_in("customer")
    publish_custom_flow(admin)
    case = h.new_case(anon, admin)
    cid = case["application"]["id"]
    ref = case["application"]["reference"]
    h.to_appraisal(officer, cid)
    h.setup_act(officer, cid, "save_terms")
    h.setup_act(officer, cid, "complete_stage", stage="appraisal")
    h.verify_documents(officer, cid, case)
    h.setup_act(officer, cid, "complete_stage", stage="in_review")

    r = h.act(officer, cid, "recommend", expect=400, verdict="approve", rationale="Affordable and well documented.").json()
    assert r == {"code": "checks_incomplete", "message": "Complete these checks first: identity verified."}
    h.act(officer, cid, "check", check="identity", done=True)
    h.act(officer, cid, "recommend", verdict="approve", rationale="Affordable and well documented.")
    h.setup_act(manager, cid, "decide", verdict="approve", rationale="Agreed.")
    case = h.settled_case(officer, cid, lambda c: any(d["kind"] == "loan_agreement" and d["status"] == "sent" for d in c["stageDocuments"]))
    assert case["workflow"]["offer"] == {"offerLetter": False, "expired": False, "outstanding": ["Facility letter"], "canApprove": False}
    officer.get(h.case_path(cid), expect=200, mask=h.CASE_MASK)

    # Staff approve this offer; the customer has nothing to accept.
    r = customer.post(f"/api/v1/me/applications/{cid}/accept", json={"agreed": True, "signature": h.SIGNATURE}, expect=409).json()
    assert r == {"code": "invalid_state", "message": "We’re finalising your offer: there’s nothing for you to accept here."}
    r = h.act(officer, cid, "approve_offer", expect=409).json()
    assert r == {"code": "documents_outstanding", "message": "These documents must be signed or received first: Facility letter."}
    facility = h.stage_document(case, "loan_agreement")["id"]
    customer.post(f"/api/v1/me/applications/{cid}/stage-documents/{facility}/sign", json={"agreed": True, "signature": h.SIGNATURE},
                  expect=200)
    h.settled_case(officer, cid, lambda c: h.stage_document(c, "loan_agreement")["done"])
    r = h.act(officer, cid, "approve_offer", mask=h.CASE_MASK + ("events", "documents", "stageDocuments")).json()
    assert (r["application"]["state"], r["application"]["status"]) == ("accepted", "accepted")
    [consent] = [c for c in r["consents"] if c["type"] == "offer"]
    assert consent["method"] == "staff_approved"
    assert consent["noticeVersion"] == "offer:K5000x6m:total K5250:signed Facility letter"
    settled = h.settled_case(officer, cid, lambda c: c["application"]["state"] == "accepted")
    assert "Offer approved by Oscar Officer (signed: Facility letter)" in h.messages(settled)
    r = h.act(officer, cid, "mark_disbursed").json()
    assert r["application"]["state"] == "paid_out"
