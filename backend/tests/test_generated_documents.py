"""Merge values and generated-document state compared with the reference helpers."""
import datetime as dt
import json

from applications import offer_documents as o, stage_documents as s
from applications.products import build_products, build_collateral_catalog
from core.json import dumps
from tests import golden

MODULE = "test_generated_documents"


def test_all_merge_fields_and_schedule_tables_match_node():
    cases = []
    for form in ("personal", "business"):
        for structured in (False, True):
            cases.append({"id": "fixture", "loanType": form, "status": "approved", "reference": "LOS-2026-000001", "amount": 5000, "tenure": 6, "totalRepayable": 6200, "monthlyInstalment": 1033.33,
                "applicantName": "Ada Banda", "applicantEmail": "fixture@parity.test", "applicantPhone": "971234567", "companyName": "Fixture Ltd" if form == "business" else None, "decidedAt": "2026-12-05T10:00:00.000Z", "offerExpiresAt": "2026-12-19T10:00:00.000Z",
                "data": {"personalInfo": {"nrc": "123456/78/9"}, "employmentInfo": {"residentialAddress": "Fixture street"}, "directorInfo": {"applicantNrc": "654321/78/9", "applicantAddress": "Office street"}, "businessInfo": {}},
                "terms": {"amount": 5000, "tenure": 6, "annualRate": 48, "interestType": "fixed", "frequency": "monthly", "calculation": "flat", "effectiveDate": "2026-12-31", "charges": [{"name": "Processing fee", "type": "fixed", "value": 100}]} if structured else None})
    at = dt.datetime(2026, 12, 7, 10, tzinfo=dt.timezone.utc)
    actual = [o.merge_values_data(case, approval={"conditions": "Fixture condition", "officerName": "Fixture Officer"}, product=next(product for product in build_products() if product["id"] == case["loanType"]), catalog=build_collateral_catalog(), lender="Fixture lender", at=at) for case in cases]
    for source, _, expected in golden.expectations(MODULE, "merge-values", cases, None):
        assert json.loads(dumps(actual)) == expected, source


def test_document_status_precedence_and_only_latest_offer_match_node():
    rows = [{"id": "old", "source": "system", "label": "Old offer", "filename": "old.pdf", "createdAt": "2026-12-01", "meta": {"kind": "offer_letter"}},
            {"id": "offer", "source": "system", "label": "Offer", "filename": "offer.pdf", "createdAt": "2026-12-02", "meta": {"kind": "offer_letter", "sentAt": "2026-12-02"}},
            {"id": "facility", "source": "system", "label": "Facility", "filename": "facility.pdf", "createdAt": "2026-12-03", "meta": {"kind": "loan_agreement", "stage": "legal", "required": True, "requiresSignature": True, "viewedAt": "2026-12-03"}},
            {"id": "signed", "source": "system", "createdAt": "2026-12-04", "meta": {"signed": True, "signedFrom": "facility"}},
            {"id": "upload", "source": "signed_copy", "createdAt": "2026-12-05", "meta": {"uploadFor": "facility"}}]
    actual = [s.describe(row, rows) for row in s.issued_among(rows)]
    for source, _, expected in golden.expectations(MODULE, "document-status", rows, None):
        assert actual == expected, source
    rows[2]["meta"]["receivedAt"] = "2026-12-06"
    assert s.describe(rows[2], rows)["status"] == "received"
