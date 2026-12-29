"""Merge values and generated-document state compared with the reference helpers."""
import datetime as dt
import json

from applications import offer_documents as o, stage_documents as s
from applications.products import build_products, build_collateral_catalog
from core.json import dumps
from .test_application_helpers import node


def test_all_merge_fields_and_schedule_tables_match_node():
    cases = []
    for form in ("personal", "business"):
        for structured in (False, True):
            cases.append({"id": "fixture", "loanType": form, "status": "approved", "reference": "LOS-2026-000001", "amount": 5000, "tenure": 6, "totalRepayable": 6200, "monthlyInstalment": 1033.33,
                "applicantName": "Ada Banda", "applicantEmail": "fixture@parity.test", "applicantPhone": "971234567", "companyName": "Fixture Ltd" if form == "business" else None, "decidedAt": "2026-12-05T10:00:00.000Z", "offerExpiresAt": "2026-12-19T10:00:00.000Z",
                "data": {"personalInfo": {"nrc": "123456/78/9"}, "employmentInfo": {"residentialAddress": "Fixture street"}, "directorInfo": {"applicantNrc": "654321/78/9", "applicantAddress": "Office street"}, "businessInfo": {}},
                "terms": {"amount": 5000, "tenure": 6, "annualRate": 48, "interestType": "fixed", "frequency": "monthly", "calculation": "flat", "effectiveDate": "2026-12-31", "charges": [{"name": "Processing fee", "type": "fixed", "value": 100}]} if structured else None})
    script = r"""
import fs from 'node:fs';import * as lp from './src/config/loanProducts.js';import * as lt from './src/config/loanTerms.js';import {describeCollateral,buildCollateralCatalog} from './src/config/collateral.js';import {describeGuarantors} from './src/config/guarantors.js';
let input='';for await(const c of process.stdin)input+=c;const x=JSON.parse(input),RealDate=Date;globalThis.Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-12-07T10:00:00Z']))}};
const source=fs.readFileSync('api/_lib/offerDocuments.js','utf8').replace(/^import .*$/gm,'').replace(/export const /g,'const ');
let application;const db={select:()=>db,from:()=>db,where:()=>db,orderBy:()=>db,limit:async()=>[{conditions:'Fixture condition',officerName:'Fixture Officer'}]};
const deps={schema:{appraisals:{}},getDb:async()=>db,and:()=>{},eq:()=>{},desc:()=>{},getApplicationProduct:async a=>lp.productFor(a,lp.buildProducts()),getCollateralCatalog:async()=>buildCollateralCatalog(),describeCollateral,describeGuarantors,brandName:async()=> 'Fixture lender',LOAN_TYPE_LABELS:{personal:'Personal loan',business:'Business loan'},...lp,...lt};
const merge=new Function(...Object.keys(deps),source+';return mergeValuesFor;')(...Object.values(deps));console.log(JSON.stringify(await Promise.all(x.map(a=>merge(a)))));
"""
    at = dt.datetime(2026, 12, 7, 10, tzinfo=dt.timezone.utc)
    actual = [o.merge_values_data(case, approval={"conditions": "Fixture condition", "officerName": "Fixture Officer"}, product=next(product for product in build_products() if product["id"] == case["loanType"]), catalog=build_collateral_catalog(), lender="Fixture lender", at=at) for case in cases]
    assert json.loads(dumps(actual)) == node(script, cases)


def test_document_status_precedence_and_only_latest_offer_match_node():
    rows = [{"id": "old", "source": "system", "label": "Old offer", "filename": "old.pdf", "createdAt": "2026-12-01", "meta": {"kind": "offer_letter"}},
            {"id": "offer", "source": "system", "label": "Offer", "filename": "offer.pdf", "createdAt": "2026-12-02", "meta": {"kind": "offer_letter", "sentAt": "2026-12-02"}},
            {"id": "facility", "source": "system", "label": "Facility", "filename": "facility.pdf", "createdAt": "2026-12-03", "meta": {"kind": "loan_agreement", "stage": "legal", "required": True, "requiresSignature": True, "viewedAt": "2026-12-03"}},
            {"id": "signed", "source": "system", "createdAt": "2026-12-04", "meta": {"signed": True, "signedFrom": "facility"}},
            {"id": "upload", "source": "signed_copy", "createdAt": "2026-12-05", "meta": {"uploadFor": "facility"}}]
    script = r"""
import fs from 'node:fs';import {isOfferDocument} from './src/config/workflow.js';let input='';for await(const c of process.stdin)input+=c;const rows=JSON.parse(input);
const source=fs.readFileSync('api/_lib/stageDocuments.js','utf8').replace(/^import .*$/gm,'').replace(/export const /g,'const ');const f=new Function('schema','isOfferDocument',source+';return rows=>issuedAmong(rows).map(row=>describe(row,rows));')({},isOfferDocument);console.log(JSON.stringify(f(rows)));
"""
    assert [s.describe(row, rows) for row in s.issued_among(rows)] == node(script, rows)
    rows[2]["meta"]["receivedAt"] = "2026-12-06"
    assert s.describe(rows[2], rows)["status"] == "received"
