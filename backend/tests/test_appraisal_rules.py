"""Golden completeness and terms validators, including legacy asset records."""
import copy
import itertools
import json

from applications import appraisal as a, conditions, terms
from applications.products import build_products, build_collateral_catalog
from core.json import dumps
from .test_application_helpers import node


def test_underwriting_legal_and_appraisal_holds_match_node():
    product, catalog = build_products()[0], build_collateral_catalog()
    documents = [{"id": "pay", "slot": "payslips", "label": "Payslips", "source": "applicant", "createdAt": "2026-12-01"}, {"id": "proof", "slot": "collateral.0.0", "label": "Vehicle proof", "source": "applicant", "createdAt": "2026-12-01"}, {"id": "older", "slot": "collateral.0.0", "label": "Old proof", "source": "applicant", "createdAt": "2026-11-01"}]
    cases = []
    for collateral, valuation, verified, enabled in itertools.product((False, True), ({}, {"marketValue": 18000, "valuedOn": "2026-12-01"}, {"marketValue": 18000, "valuedOn": "2026-12-01", "reportId": "report"}), (None, "verified", "issue"), (False, True)):
        record = {"status": verified, "note": "Fixture note"} if verified else None
        application = {"loanType": "personal", "amount": 5000, "data": {"personalInfo": {}, "employmentInfo": {}, **({"collateral": {"items": [{"type": "motor_vehicle", "code": "MV-CAR", "value": 20000}]}} if collateral else {})}, "valuations": {"0": valuation}, "verifications": {"collateral": {"0": record}, "documents": {"proof": record, "pay": record}}}
        cases.append({"application": application, "settings": {"requireLegalReview": enabled, "requireValuation": enabled}})
    script = """
import {approvalHold,valuationHold} from './frontend/src/domain/appraisal.js';import {underwritingStatus,assetHold} from './frontend/src/domain/underwriting.js';import {legalReviewOutstanding} from './frontend/src/domain/legalReview.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify(x.cases.map(v=>({approval:approvalHold(v.application,x.documents,x.catalog,v.settings),valuation:valuationHold(v.application,x.catalog,v.settings),underwriting:underwritingStatus(v.application,x.documents,x.product,x.catalog,v.settings),assets:assetHold(v.application,x.catalog,v.settings,{documents:x.documents}),legal:legalReviewOutstanding(v.application,x.documents,x.catalog)}))));
"""
    actual = [{"approval": a.approval_hold(v["application"], documents, catalog, v["settings"]), "valuation": a.valuation_hold(v["application"], catalog, v["settings"]), "underwriting": a.underwriting_status(v["application"], documents, product, catalog, v["settings"]), "assets": a.asset_hold(v["application"], catalog, v["settings"], documents=documents), "legal": a.legal_outstanding(v["application"], documents, catalog)} for v in cases]
    assert json.loads(dumps(actual)) == node(script, {"cases": cases, "documents": documents, "product": product, "catalog": catalog})


def test_terms_validation_and_conditions_match_node():
    product = build_products()[0]
    base = {"amount": 5000, "tenure": 6, "annualRate": 48, "interestType": "fixed", "frequency": "monthly", "calculation": "flat", "effectiveDate": "2026-12-07", "charges": [{"name": "Fixture fee", "type": "fixed", "value": 100}]}
    samples = [{}, base]
    for key, values in {"amount": [None, 0, -5, "1234.567", "invalid"], "tenure": [None, 2.5, 6, 999], "annualRate": [0, .1, 301], "frequency": [None, "weekly", "quarterly", "invalid"], "calculation": [None, "reducing", "invalid"], "effectiveDate": ["2026-02-30", "2024-02-29", "0090-01-01", "2026-1-1"], "charges": [[{"name": "\r\n Fee\t name ", "type": "percent", "value": 2}], [{"name": "Fee", "type": "fixed", "value": -5}], [{"name": "Fee", "type": "fixed", "value": 5000}]]}.items():
        samples.extend({**base, key: value} for value in values)
    text = "- Payroll confirmed\n2. Guarantor signed; Insurance in place\n x\n• Title checked"
    script = "import {checkTerms} from './frontend/src/domain/loanTerms.js';import {parseConditions} from './frontend/src/domain/conditions.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify({terms:x.samples.map(v=>checkTerms(v,x.product)),conditions:parseConditions(x.text)}));"
    assert json.loads(dumps({"terms": [terms.check_terms(v, product) for v in samples], "conditions": conditions.parse_conditions(text)})) == node(script, {"samples": samples, "product": product, "text": text})
