"""Pledged collateral: the lender's valuation (and its report), the legal verification record and
its documents, and verifying or commenting on a collateral item. The personal product is set to
take optional collateral for these tests, and the applicant pledges a car."""

import pytest

from tests import _workflow_helpers as h

CAR = {"code": "MV-CAR", "description": "Toyota Hilux ABC 1234", "value": 180000}
VALUATION = {"valuer": "Kafue Valuers", "valuedOn": "2026-11-20", "marketValue": "K150,000", "forcedSaleValue": 120000,
             "inspectedOn": "2026-11-19", "notes": "Good condition.", "method": "market", "valuerCompany": "Kafue Valuers Ltd"}
LEGAL = {
    "title": {"number": "WHITEBOOK-778", "owner": "Chipo Customer", "details": "Registered at RTSA Lusaka."},
    "verifiedBy": {"name": "Lungu Legal", "firm": "In house", "role": "legal_officer", "licence": "LAZ-1"},
    "checks": {"title_authenticity": {"done": True}, "ownership": {"done": True, "note": "Matches the NRC."}, "encumbrance": {"done": False, "note": "Lien pending."}},
    "documents": {"other_1": {"label": "RTSA print-out"}},
    "remark": "One lien to clear.",
}


@pytest.fixture
def pledged(anon, signed_in):
    admin, officer = signed_in("admin"), signed_in("loan_officer")
    product = next(p for p in admin.get("/api/v1/products", record=False, check_contract=False, expect=200).json()["products"] if p["id"] == "personal")
    product = {**product, "collateral": {"requirement": "optional", "requiredFrom": None, "types": [], "mustCover": False}}
    admin.put("/api/v1/settings/products", json={"personal": product}, record=False, expect=200)
    case = h.new_case(anon, admin, collateral=[CAR])
    assert case["application"]["data"]["collateral"]["items"][0]["name"] == "Passenger vehicle"
    return admin, officer, case, case["application"]["id"]


def test_valuing_at_appraisal(pledged):
    admin, officer, case, cid = pledged
    path = h.case_path(cid, "/valuations/0")
    officer.put(path, json=VALUATION, expect=403)
    h.to_appraisal(officer, cid)
    officer.put(h.case_path(cid, "/valuations/3"), json=VALUATION, expect=404)
    for change, message in [
        ({"valuer": "K"}, "Say who valued it: the valuer or firm."),
        ({"marketValue": ""}, "Enter the market value in kwacha."),
        ({"forcedSaleValue": 200000}, "The forced-sale value can’t be more than the market value."),
        ({"method": "astrology"}, "Choose how it was valued: market comparison, income, cost or other."),
        ({"valuedOn": "2999-01-01"}, "Enter the date it was valued, not in the future."),
    ]:
        r = officer.put(path, json={**VALUATION, **change}, expect=400).json()
        assert r == {"code": "invalid_input", "message": message}
    r = officer.put(path, json=VALUATION, expect=200, mask=h.CASE_MASK).json()
    valuation = r["application"]["valuations"]["0"] if isinstance(r["application"]["valuations"], dict) else r["application"]["valuations"][0]
    assert (valuation["marketValue"], valuation["forcedSaleValue"], valuation["method"], valuation["byName"]) == (150000, 120000, "market", "Oscar Officer")
    assert valuation["asset"]["type"] == "Passenger vehicle" and valuation["asset"]["description"] == "Toyota Hilux ABC 1234"
    assert ("Valued collateral item 1 (Passenger vehicle) at K150,000 (the applicant estimated K180,000), by Kafue Valuers, "
            "Kafue Valuers Ltd, inspected 2026-11-19") in h.messages(r)
    assert h.audit_actions(admin, cid)[-1] == "application.collateral_valued"


def test_valuing_at_underwriting_needs_the_report_first(pledged):
    admin, officer, case, cid = pledged
    h.to_underwriting(officer, cid)
    path = h.case_path(cid, "/valuations/0")
    r = officer.put(path, json=VALUATION, expect=400).json()
    assert r == {"code": "report_required", "message": "Attach the valuation report first."}
    h.upload(officer, h.case_path(cid, "/valuations/0/report"), content=b"nope", filename="r.txt", content_type="text/plain", expect=400)
    h.upload(officer, h.case_path(cid, "/valuations/4/report"), expect=404)
    r = h.upload(officer, h.case_path(cid, "/valuations/0/report"), filename="valuation.pdf", expect=200, mask=h.CASE_MASK).json()
    report = r["documents"][-1]
    assert (report["slot"], report["label"], report["docType"]) == ("valuation.0", "Collateral 1 valuation report", "valuation")
    assert r["events"][0]["message"] == "Added the valuation report for collateral item 1"
    # No valuer needed here, but the asset must be described.
    r = officer.put(path, json={"valuedOn": "2026-11-20", "marketValue": 150000, "asset": {"description": "ab"}}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "Describe the asset."}
    r = officer.put(path, json={"valuedOn": "2026-11-20", "marketValue": 150000, "asset": {"assetId": "ABC 1234", "owner": "Chipo Customer"}},
                    expect=200, mask=h.CASE_MASK).json()
    valuations = r["application"]["valuations"]
    valuation = valuations["0"] if isinstance(valuations, dict) else valuations[0]
    assert valuation["reportId"] == report["id"] and valuation["valuer"] is None
    assert r["events"][1]["message"] == "Valued collateral item 1 (Passenger vehicle) at K150,000 (the applicant estimated K180,000)"


def test_the_legal_record(signed_in, pledged):
    admin, officer, case, cid = pledged
    legal = signed_in("legal_officer")
    h.to_underwriting(officer, cid)
    path = h.case_path(cid, "/legal/0")
    officer.put(path, json=LEGAL, expect=403)
    legal.put(path, json=LEGAL, expect=403)
    h.setup_act(legal, cid, "take")
    r = legal.put(path, json={**LEGAL, "verifiedBy": {"role": "wizard"}}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "Choose the verifier’s role: advocate, conveyancer, legal officer or other."}
    r = legal.put(path, json={**LEGAL, "documents": {"passport": {"label": "x"}}}, expect=400).json()
    assert r == {"code": "invalid_input", "message": "That isn’t a legal document slot."}
    legal.put(h.case_path(cid, "/legal/2"), json=LEGAL, expect=404)
    r = legal.put(path, json=LEGAL, expect=200, mask=h.CASE_MASK).json()
    record = r["application"]["verifications"]["legal"]["0"]
    assert record["checks"]["ownership"] == {"done": True, "note": "Matches the NRC."}
    assert record["checks"]["encumbrance"] == {"done": False, "note": "Lien pending."}
    assert record["checks"]["litigation"] == {"done": False, "note": None}
    assert record["documents"]["other_1"] == {"label": "RTSA print-out", "required": False, "documentId": None}
    assert r["events"][0]["message"] == "Saved the legal verification of collateral item 1 (Passenger vehicle): 2 of 6 checks done"

    upload = h.case_path(cid, "/legal/0/documents/title_deed")
    h.upload(legal, h.case_path(cid, "/legal/0/documents/passport"), expect=404)
    r = h.upload(legal, upload, filename="whitebook.pdf", expect=200, mask=h.CASE_MASK).json()
    document = r["documents"][-1]
    assert (document["slot"], document["label"]) == ("legal.0.title_deed", "Collateral 1 title deed / ownership document")
    assert r["application"]["verifications"]["legal"]["0"]["documents"]["title_deed"]["documentId"] == document["id"]
    assert r["events"][0]["message"] == "Added the title deed / ownership document for collateral item 1"
    r = h.upload(legal, h.case_path(cid, "/legal/0/documents/other_2"), fields={"label": "Police clearance"}, expect=200, mask=h.CASE_MASK).json()
    assert r["documents"][-1]["label"] == "Collateral 1 police clearance"
    assert h.audit_actions(admin, cid)[-3:] == ["application.legal_saved", "application.legal_document_added", "application.legal_document_added"]

    # A collateral item verified, and commented on.
    r = legal.post(h.case_path(cid, "/verifications"), json={"target": "collateral", "id": 0, "status": "verified", "note": "Title clean."},
                   expect=200, mask=h.CASE_MASK).json()
    assert r["events"][0]["message"] == "Verified collateral item 1 (Passenger vehicle): Title clean."
    assert r["application"]["verifications"]["collateral"]["0"]["status"] == "verified"
    r = legal.post(h.case_path(cid, "/verifications/comments"), json={"target": "collateral", "id": "0", "text": "Lien letter requested."},
                   expect=200, mask=h.CASE_MASK).json()
    assert [c["text"] for c in r["application"]["verifications"]["comments"]["collateral:0"]] == ["Lien letter requested."]
    # The case officer can't verify collateral (only required documents).
    r = officer.post(h.case_path(cid, "/verifications"), json={"target": "collateral", "id": 0, "status": "verified"}, expect=403).json()
    assert r == {"code": "forbidden", "message": "Your role does not have access to this."}


def test_a_closed_case_keeps_its_legal_record(pledged):
    admin, officer, case, cid = pledged
    h.setup_act(admin, cid, "withdraw", reason="The customer asked us to stop.")
    r = admin.put(h.case_path(cid, "/legal/0"), json=LEGAL, expect=409).json()
    assert r == {"code": "invalid_state", "message": "This case is closed: its legal verification can no longer change."}
    r = h.upload(admin, h.case_path(cid, "/legal/0/documents/title_deed"), expect=409).json()
    assert r["code"] == "invalid_state"
