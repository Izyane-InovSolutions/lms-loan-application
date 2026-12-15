"""Golden Frappe payloads, including omitted fields and director file ordering."""
import datetime as dt
import json

from applications import lms_payload as p
from core.json import dumps
from tests import golden
from .test_application_helpers import node

MODULE = "test_lms_payload"


def test_payload_and_security_lists_match_node(monkeypatch):
    monkeypatch.setattr(p, "lusaka_date", lambda: "2026-12-07")
    cases = []
    for form in ("personal", "business"):
        for complete in (False, True):
            data = {"personalInfo": {}, "employmentInfo": {}, "businessInfo": {}, "directorInfo": {}}
            if complete:
                data = {"personalInfo": {"firstName": "Ada", "surname": "Banda", "phone": "971234567", "email": "ada@parity.test", "passportNumber": "P123", "birthDate": "1990-01-01"}, "employmentInfo": {"nationality": "Malawi", "occupation": "Employed", "nextOfKinPhone": ""}, "businessInfo": {"companyName": "Fixture Ltd", "businessType": "Partnership"}, "directorInfo": {"directors": [{"name": "One", "phone": "123", "email": "one@parity.test"}, {}], "applicantPosition": "Director", "applicantFirstName": "Ada", "applicantLastName": "Banda", "applicantPhone": "971234567", "applicantPassportNumber": "P123"}, "collateral": {"items": [{"code": "MV-CAR", "type": "motor_vehicle", "value": 20000, "description": "Car"}]}, "guarantors": [{"name": "Jo Banda", "nrc": "123456/10/1", "phone": "971234567", "relationship": "Sibling", "address": "Fixture road"}]}
            terms = {"amount": 4800, "tenure": 6, "annualRate": 48, "calculation": "flat", "interestType": "fixed", "frequency": "monthly", "effectiveDate": "2026-12-01", "charges": [{"name": "Fee", "type": "fixed", "value": 100}]} if complete else None
            cases.append({"loanType": form, "amount": 5000, "tenure": 6, "totalRepayable": 6000, "approvedAmount": 4800 if complete else None, "data": data, "terms": terms, "valuations": {"0": {"marketValue": 18000, "forcedSaleValue": 12000, "valuer": "Fixture"}}})
    files = {"payslips": "/payslip", "tpin": "/tpin", "bankStatements": "/bank", "pacraCertificate": "/pacra", "director.1.passportPhoto": "/director2photo", "director.0.nrc": "/director1nrc"}
    script = """
const RealDate=Date;globalThis.Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-12-07T10:00:00Z']))}};
const {buildPayload,securityLists}=await import('./api/_lib/lms/sync.js');let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify(x.cases.map(a=>({payload:buildPayload(a,x.files),security:securityLists(a)}))));
"""
    actual = [{"payload": p.build_payload(case, files), "security": p.security_lists(case, None)} for case in cases]
    payload = {"cases": cases, "files": files}
    for source, _, expected in golden.expectations(MODULE, "payload-and-security-lists", payload, lambda: node(script, payload)):
        assert json.loads(dumps(actual)) == expected, source
