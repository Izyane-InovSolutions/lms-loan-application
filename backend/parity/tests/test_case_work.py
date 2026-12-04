"""Case work outside /actions: staff documents, document verification and comments, the
prescreen, figures, facts, field visits, the credit check, officers and assignees, and the
staff acceptance from a signed early offer."""

import pytest

from harness import db

from tests import _workflow_helpers as h


@pytest.fixture
def staff(anon, signed_in):
    admin, officer, manager = signed_in("admin"), signed_in("loan_officer"), signed_in("sales_manager")
    case = h.new_case(anon, admin)
    return admin, officer, manager, case, case["application"]["id"]


# --- POST /applications/{id}/documents --------------------------------------------------


def test_staff_add_a_document(staff):
    admin, officer, manager, case, cid = staff
    path = h.case_path(cid, "/documents")
    # Changing the case means holding it.
    h.upload(officer, path, fields={"label": "Employer letter"}, expect=403)
    h.to_appraisal(officer, cid)
    r = h.upload(officer, path, fields={"label": "Employer letter"}, filename="employer.pdf", expect=200, mask=h.UPLOAD_MASK).json()
    added = r["documents"][-1]
    assert (added["label"], added["source"], added["docType"], added["filename"]) == ("Employer letter", "staff", "other", "employer.pdf")
    assert added["slot"].startswith("extra.")
    assert r["events"][0]["message"] == "Added a document: Employer letter"
    # Naming a known slot replaces the earlier copy and runs the rules again.
    r = h.upload(officer, path, fields={"slot": "payslips"}, filename="payslips-new.pdf", expect=200, mask=h.UPLOAD_MASK).json()
    assert r["documents"][-1]["label"] == "Latest three payslips"
    assert r["events"][0]["type"] == "prescreen"
    assert "Added a new copy of the latest three payslips, replacing the earlier one" in h.messages(r)
    original = next(d for d in r["documents"] if d["slot"] == "payslips" and d["source"] == "applicant")
    assert original["supersededBy"] == r["documents"][-1]["id"]
    assert h.audit_actions(admin, cid)[-2:] == ["application.document_added", "application.document_added"]


def test_staff_document_upload_errors(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    path = h.case_path(cid, "/documents")
    r = officer.post(path, data=h.multipart({"label": "Nothing"})[0], headers=h.multipart({})[1], expect=400).json()
    assert r == {"code": "invalid_input", "message": "Choose a file to upload."}
    r = h.upload(officer, path, content=b"just some text", filename="notes.txt", content_type="text/plain", expect=400).json()
    assert r == {"code": "unsupported_type", "message": "This file isn’t a PDF or a photo we can accept. Upload a PDF, JPG or PNG."}
    big = h.PDF + b"0" * (5 * 1024 * 1024)
    r = h.upload(officer, path, content=big, filename="big.pdf", expect=413).json()
    assert r == {"code": "file_too_large", "message": "That file is too large. Upload a file of 4 MB or less."}
    r = officer.post(path, data=b"--x\r\nnot really multipart", headers={"Content-Type": "multipart/form-data; boundary=x"}, expect=400).json()
    assert r["code"] in ("bad_upload", "invalid_input")


def test_an_agent_adds_documents_to_a_case_they_brought_in(signed_in, staff):
    """The DSA who sourced a case may add documents for the customer without holding it."""
    admin, officer, manager, case, cid = staff
    dsa_id = db.connect().execute("SELECT id FROM users WHERE email = 'dsa@parity.test'").fetchone()[0]
    db.connect().execute("UPDATE applications SET sourced_by = %s WHERE id = %s", (dsa_id, cid))
    dsa = signed_in("dsa")
    r = h.upload(dsa, h.case_path(cid, "/documents"), fields={"label": "Signed consent form"}, expect=200, mask=h.UPLOAD_MASK).json()
    assert r["events"][0]["actorLabel"] == "Daniel Agent"


# --- verifications and comments -------------------------------------------------------------


def test_document_verification(signed_in, staff):
    admin, officer, manager, case, cid = staff
    document = case["documents"][0]["id"]
    path = h.case_path(cid, "/verifications")
    h.to_underwriting(officer, cid)
    r = officer.post(path, json={"target": "document", "id": document, "status": "approved"}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "Choose verified, issue or clear."}
    r = officer.post(path, json={"target": "document", "id": document, "status": "issue", "note": "x"}, expect=400).json()
    assert r == {"code": "note_required", "message": "Say what the issue is."}
    r = officer.post(path, json={"target": "planet", "id": document, "status": "verified"}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "Choose a collateral item or a document."}
    officer.post(path, json={"target": "document", "id": "nope", "status": "verified"}, expect=404)
    officer.post(path, json={"target": "document", "id": "00000000-0000-4000-8000-000000000000", "status": "verified"}, expect=404)
    officer.post(path, json={"target": "collateral", "id": 0, "status": "verified"}, expect=404)

    r = officer.post(path, json={"target": "document", "id": document, "status": "issue", "note": "The payslip is from 2019."},
                     expect=200, mask=h.CASE_MASK).json()
    check = r["application"]["verifications"]["documents"][document]
    assert (check["status"], check["note"], check["byName"]) == ("issue", "The payslip is from 2019.", "Oscar Officer")
    assert r["events"][0]["message"] == "Raised an issue with the latest three payslips: The payslip is from 2019."
    assert r["events"][0]["detail"]["status"] == "issue"
    r = officer.post(path, json={"target": "document", "id": document, "status": "clear"}, expect=200, mask=h.CASE_MASK).json()
    assert document not in r["application"]["verifications"].get("documents", {})
    assert r["events"][0]["message"] == "Cleared the legal check on the latest three payslips"
    # The legal officer verifies too (legal.verify), holding the legal checks they took.
    legal = signed_in("legal_officer")
    legal.post(path, json={"target": "document", "id": document, "status": "verified"}, expect=403)
    h.setup_act(legal, cid, "take")
    r = legal.post(path, json={"target": "document", "id": document, "status": "verified"}, expect=200, mask=h.CASE_MASK).json()
    assert r["application"]["verifications"]["documents"][document]["byName"] == "Lungu Legal"
    assert h.audit_actions(admin, cid)[-4:] == ["application.verification_issue", "application.verification_clear", "application.take",
                                               "application.verification_verified"]


def test_comments_on_a_verification(signed_in, staff):
    admin, officer, manager, case, cid = staff
    document = case["documents"][1]["id"]
    path = h.case_path(cid, "/verifications/comments")
    h.to_underwriting(officer, cid)
    r = officer.post(path, json={"target": "document", "id": document, "text": "x"}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "Write the comment first."}
    r = officer.post(path, json={"target": "document", "id": document, "text": "The statement stops in August."}, expect=200,
                     mask=h.CASE_MASK).json()
    [comment] = r["application"]["verifications"]["comments"][f"document:{document}"]
    assert (comment["text"], comment["byName"]) == ("The statement stops in August.", "Oscar Officer")
    assert r["events"][0]["message"] == "On the bank statements (3 months): The statement stops in August."
    # A comment needs no hold: the legal officer and the sales manager may both add one.
    r = signed_in("legal_officer").post(path, json={"target": "document", "id": document, "text": "Ask for September."},
                                        expect=200, mask=h.CASE_MASK).json()
    assert [c["text"] for c in r["application"]["verifications"]["comments"][f"document:{document}"]] == [
        "The statement stops in August.", "Ask for September."]
    manager.post(path, json={"target": "document", "id": document, "text": "Agreed."}, expect=200, mask=h.CASE_MASK)


# --- prescreen, figures, facts -------------------------------------------------------------------


def test_prescreen_rerun(staff):
    admin, officer, manager, case, cid = staff
    path = h.case_path(cid, "/prescreen")
    officer.post(path, expect=403)
    h.to_appraisal(officer, cid)
    r = officer.post(path, expect=200, mask=h.CASE_MASK).json()
    assert r["prescreen"]["outcome"] == "refer"
    assert r["events"][0]["message"] == "Credit rules v1: refer to an officer (1 concern)"
    assert h.audit_actions(admin, cid)[-1] == "application.prescreen_rerun"


def test_figures_from_documents(staff):
    admin, officer, manager, case, cid = staff
    path = h.case_path(cid, "/figures")
    h.to_appraisal(officer, cid)
    r = officer.post(path, json={"annualTurnover": 1000}, expect=400).json()
    assert r == {"code": "nothing_to_save", "message": "Enter at least one figure."}
    r = officer.post(path, json={"netPay": "abc"}, expect=400).json()
    assert r == {"code": "invalid_figure", "message": "Net monthly pay must be an amount in kwacha."}
    r = officer.post(path, json={"netPay": "K12,500", "averageMonthlyCredits": 14000, "note": "From the March payslip."},
                     expect=200, mask=h.CASE_MASK).json()
    figures = r["application"]["checks"]["figures"]
    assert (figures["netPay"]["value"], figures["averageMonthlyCredits"]["value"]) == (12500, 14000)
    assert "Figures from documents entered: Net monthly pay K12,500, Average monthly bank credits K14,000. From the March payslip." in h.messages(r)
    assert r["prescreen"]["facts"]["net_monthly_pay"] == 12500
    r = officer.post(path, json={"netPay": None}, expect=200, mask=h.CASE_MASK).json()
    assert "netPay" not in r["application"]["checks"]["figures"]
    assert "Figures from documents entered: Net monthly pay cleared" in h.messages(r)
    assert h.audit_actions(admin, cid)[-2:] == ["application.figures_entered", "application.figures_entered"]


def test_facts_preview(signed_in, staff):
    admin, officer, manager, case, cid = staff
    r = officer.get(h.case_path(cid, "/facts"), expect=200).json()
    assert r["facts"]["amount"] == 5000 and r["facts"]["crb_score"] == 385
    signed_in("dsa").get(h.case_path(cid, "/facts"), expect=403)
    officer.get("/api/v1/applications/00000000-0000-4000-8000-000000000000/facts", expect=404)


# --- field visits -------------------------------------------------------------------------------


def test_field_visit(signed_in, staff):
    admin, officer, manager, case, cid = staff
    path = h.case_path(cid, "/visits")
    r = officer.post(path, json={"latitude": 95, "longitude": 28.3}, expect=400).json()
    assert r == {"code": "invalid_location", "message": "Your device did not provide a location."}
    officer.post(path, json={"longitude": 28.3}, expect=400)
    # Like a note: no hold needed, so before the review starts too.
    r = officer.post(path, json={"latitude": -15.4, "longitude": 28.3, "accuracy": 8.6, "note": "Met at the office."}, expect=200,
                     mask=h.CASE_MASK).json()
    visit = r["locations"][-1]
    assert (visit["source"], visit["accuracyMeters"], visit["note"], visit["capturedByName"]) == ("field_visit", 9, "Met at the office.", "Oscar Officer")
    assert r["events"][0]["message"] == "Field visit: Met at the office."
    r = manager.post(path, json={"latitude": -15.41, "longitude": 28.31}, expect=200, mask=h.CASE_MASK).json()
    assert r["events"][0]["message"] == "Field visit logged"
    signed_in("legal_officer").post(path, json={"latitude": -15.4, "longitude": 28.3}, expect=403)
    assert h.audit_actions(admin, cid)[-2:] == ["application.visit_logged", "application.visit_logged"]


# --- the credit check -------------------------------------------------------------------------


def test_credit_check(staff):
    admin, officer, manager, case, cid = staff
    path = h.case_path(cid, "/crb")
    officer.post(path, expect=403)
    h.to_appraisal(officer, cid)
    r = officer.post(path, expect=200, mask=h.CASE_MASK).json()
    assert len(r["crbReports"]) == 2 and r["crbReports"][0]["score"] == 385
    assert r["crbReports"][0]["provider"] == "demo"
    assert "Credit bureau score 385 (sample data)" in " ".join(h.messages(r))
    assert h.audit_actions(admin, cid)[-1] == "application.crb_checked"


def test_credit_check_already_running(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    db.redis_client().set(f"los:crb-pull:{cid}", '"someone"', ex=60)
    r = officer.post(h.case_path(cid, "/crb"), expect=409).json()
    assert r == {"code": "crb_in_progress", "message": "A credit report is already being pulled for this application. Try again in a moment."}


def test_credit_check_needs_consent(staff):
    admin, officer, manager, case, cid = staff
    h.to_appraisal(officer, cid)
    db.connect().execute("DELETE FROM consents WHERE application_id = %s AND type IN ('crb', 'crb_notice')", (cid,))
    r = officer.post(h.case_path(cid, "/crb"), expect=403).json()
    assert r == {"code": "no_consent", "message": "The applicant has not consented to a credit bureau check."}


# --- officers and assignees -----------------------------------------------------------------


def test_officers(anon, signed_in):
    r = signed_in("loan_officer").get("/api/v1/officers", expect=200).json()
    assert [o["name"] for o in r["officers"]] == ["Ada Admin", "Mapalo Manager", "Oscar Officer"]
    signed_in("dsa").get("/api/v1/officers", expect=200)
    anon.get("/api/v1/officers", expect=401)
    signed_in("customer").get("/api/v1/officers", expect=403)


def test_assignees(signed_in, staff):
    admin, officer, manager, case, cid = staff
    r = manager.get(h.case_path(cid, "/assignees"), expect=200).json()
    assert r["stage"] == "Pre-screening"
    assert [(p["name"], p["role"], p["openCases"]) for p in r["people"]] == [
        ("Mapalo Manager", "sales_manager", 0), ("Oscar Officer", "loan_officer", 0)]
    officer.get(h.case_path(cid, "/assignees"), expect=403)
    manager.get("/api/v1/applications/00000000-0000-4000-8000-000000000000/assignees", expect=404)
    # Four eyes at the approval: not the one who recommended it.
    h.to_pending_approval(officer, cid, case)
    r = manager.get(h.case_path(cid, "/assignees"), expect=200).json()
    assert r["stage"] == "Underwriting: approval"
    assert [p["name"] for p in r["people"]] == ["Mapalo Manager"]


# --- accepting from a signed early offer --------------------------------------------------------


def test_accept_signed_needs_a_signed_early_offer(signed_in, staff):
    admin, officer, manager, case, cid = staff
    path = h.case_path(cid, "/offer/accept-signed")
    signed_in("legal_officer").post(path, expect=403)
    officer.post(path, expect=403)
    h.to_offer(officer, manager, cid, case)
    r = officer.post(path, expect=409).json()
    assert r == {"code": "invalid_state", "message": "There is no signed offer on these terms to accept from."}
    officer.post("/api/v1/applications/00000000-0000-4000-8000-000000000000/offer/accept-signed", expect=404)
