"""AI inputs, output cleanup and cloud signatures against offline Node code."""
import base64
import copy
import datetime as dt
import itertools

from ai import content, documents, review, cloud
from tests import golden
from .test_application_helpers import node

MODULE = "test_ai_content"

NOW = dt.datetime(2026, 12, 7, 10, 12, 13, 456000, tzinfo=dt.timezone.utc)


def test_ai_schemas_and_prompts_match_node_sources():
    golden.check_exporter(MODULE, "export-content", "backend/ai/export-content.mjs", timeout=30)
    values = [{"number": 1e-7, "money": 1.0, "large": 1e21, "x": "quote \" [ { : , \\ \n", "2": "two", "1": "one", "list": [[], {}, {"unicode": "Ada 👋"}]}, None, [True, False]]
    script = "let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(v=>JSON.stringify(v,null,2))));"
    found = golden.expectations(MODULE, "pretty-json", values, lambda: node(script, values))
    actual = [content.pretty_json(value) for value in values]
    for source, _, expected in found:
        assert actual == expected, source


def test_document_requests_completeness_and_outputs_match_node(monkeypatch):
    base = {"detectedType": "payslip", "matchesExpectedType": True, "legibility": "clear", "issues": [], "authenticityConcerns": [], "extracted": {"netPay": "6000", "payslipCount": "1"}}
    samples = [{"docType": kind, "expected": {"label": "Title deed", "description": "Property evidence."} if kind == "custom" else None, "result": {**base, "extracted": {**base["extracted"], "payslipCount": count}}} for kind, count in itertools.product(content.vocabulary()["documents"], ("1", "2", "3", "unknown"))]
    script = r"""
import fs from 'node:fs';const RealDate=Date;globalThis.Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-12-07T10:12:13.456Z']))}};
let s='';for await(const c of process.stdin)s+=c;const values=JSON.parse(s), output=[];
const source=fs.readFileSync('api/_lib/ai/documents.js','utf8').replace(/^import .*$/gm,'').replace(/export const /g,'const ');
for(const x of values){let request;const generate=async r=>{request={...r,files:r.files.map(f=>({...f,data:Buffer.from(f.data).toString('base64')}))};return {result:structuredClone(x.result),provider:'fixture',model:'fixture'}};
const analyze=new Function('generateJson',source+';return analyzeDocument;')(generate);
const result=await analyze({docType:x.docType,file:{mimeType:'image/png',data:Buffer.from('fixture-image')},expected:x.expected});output.push({request,result});}console.log(JSON.stringify(output));
"""
    found = golden.expectations(MODULE, "document-requests", samples, lambda: node(script, samples))
    monkeypatch.setattr(documents, "now", lambda: NOW)
    actual = []
    for index, sample in enumerate(samples):
        sent = []
        def generate(**request):
            sent.append(request)
            return {"result": copy.deepcopy(sample["result"]), "provider": "fixture", "model": "fixture"}
        monkeypatch.setattr(documents, "generate_json", generate)
        result = documents.analyze_document(doc_type=sample["docType"], file={"mimeType": "image/png", "data": b"fixture-image"}, expected=sample["expected"])
        request = sent[0]
        request["schemaName"] = request.pop("schema_name")
        request["files"][0]["data"] = base64.b64encode(request["files"][0]["data"]).decode()
        actual.append({"request": request, "result": result})
    for source, _, expected in found:
        for index in range(len(samples)):
            assert actual[index] == expected[index], (source, index)


def test_application_review_filters_identifiers_and_matches_node(monkeypatch):
    analysis = {"detectedType": "payslip", "matchesExpectedType": True, "legibility": "clear", "extracted": {"holderName": "Private Name", "nrcNumber": "123456/78/9", "netPay": "6000.50", "employerName": "Acme"}, "issues": [{"message": "Old file"}], "authenticityConcerns": ["different font"]}
    docs = [{"id": "document-1", "docType": "payslips", "slot": "Payslips", "required": True, "attached": True, "analysis": analysis, "formMismatches": ["Name differs"]}, {"docType": "horoscope", "slot": "Ignored"}, {"docType": "bankStatements", "required": False, "attached": False}]
    applicant = {"personalInfo": {"firstName": "Private Name", "birthDate": "1990-01-01"}, "employmentInfo": {"occupation": "Employed", "employerName": "Acme", "principalObjectiveOfLoan": "School fees", "nationality": "Zambia", "gender": "Female"}, "businessInfo": {"companyName": "Acme Ltd", "businessType": "Partnership", "purposeOfLoan": "Stock"}, "directorInfo": {"directors": [{}], "applicantPosition": "Other", "applicantPositionOther": " Owner "}, "collateral": {"items": [{"code": "MV-CAR", "type": "motor_vehicle", "description": "Private plate ABC123", "value": 100000, "haircut": .3, "ltv": .7}]}}
    response = {"recommendation": "review", "riskLevel": "medium", "score": 64.5, "summary": "Review needed", "flags": [{"documents": ["D1", "D2", "D99"], "detail": "Check documents"}], "missingInformation": [], "applicantGuidance": [str(index) for index in range(8)]}
    samples = [{"loanType": form, "applicant": applicant, "loan": {"amount": 5000, "tenure": 6}, "documents": docs, "ruleResults": [{"message": "Concern", "outcome": "refer", "state": "fired"}]} for form in ("personal", "business")]
    script = r"""
import fs from 'node:fs';import {priceLoan} from './src/config/loanProducts.js';import {collateralItems,lendingValue} from './src/config/collateral.js';import {positionLabel} from './src/config/applicantRules.js';
const RealDate=Date;globalThis.Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-12-07T10:12:13.456Z']))}};
let s='';for await(const c of process.stdin)s+=c;const input=JSON.parse(s),results=[];
const documents=fs.readFileSync('api/_lib/ai/documents.js','utf8').replace(/^import .*$/gm,'').replace(/export const /g,'const ');const specs=new Function(documents+';return DOCUMENT_SPECS;')();
const source=fs.readFileSync('api/_lib/ai/prescreen.js','utf8').replace(/^import .*$/gm,'').replace(/export const /g,'const ');
for(const sample of input.samples){let request;const generate=async r=>{request=r;return {result:structuredClone(input.response),provider:'fixture',model:'fixture'}};
const review=new Function('generateJson','DOCUMENT_SPECS','priceLoan','collateralItems','lendingValue','positionLabel',source+';return prescreenApplication;')(generate,specs,priceLoan,collateralItems,lendingValue,positionLabel);const result=await review(sample);results.push({request,result});}console.log(JSON.stringify(results));
"""
    payload = {"samples": samples, "response": response}
    found = golden.expectations(MODULE, "application-review", payload, lambda: node(script, payload))
    monkeypatch.setattr(review, "now", lambda: NOW)
    actual = []
    for index, sample in enumerate(samples):
        sent = []
        def generate(**request):
            sent.append(request)
            return {"result": copy.deepcopy(response), "provider": "fixture", "model": "fixture"}
        monkeypatch.setattr(review, "generate_json", generate)
        result = review.prescreen_application(loan_type=sample["loanType"], applicant=sample["applicant"], loan=sample["loan"], documents=sample["documents"], rule_results=sample["ruleResults"])
        request = sent[0]
        request["schemaName"] = request.pop("schema_name")
        actual.append({"request": request, "result": result})
        assert "Private Name" not in request["text"] and "123456/78/9" not in request["text"] and "Private plate" not in request["text"]
    for source, _, expected in found:
        for index in range(len(samples)):
            assert actual[index] == expected[index], (source, index)


def test_aws_signatures_match_node():
    samples = [{"host": "bedrock-runtime.us-east-1.amazonaws.com", "path": path, "headers": {"Content-Type": "application/json", "x-amz-target": "Fixture.Operation"}, "body": '{"message":"hello"}', "region": "us-east-1", "service": "bedrock", "accessKeyId": "PARITYACCESS", "secretAccessKey": "parity-secret", "signPayloadHeader": sign} for path, sign in itertools.product(("/", "/model/vendor.name:1/converse", "/spaces here/!*'()/"), (True, False))]
    script = "import {signAwsRequest} from './api/_lib/ai/cloud/aws.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>signAwsRequest({...x,now:new Date('2026-12-07T10:12:13.456Z')}))));"
    found = golden.expectations(MODULE, "aws-signatures", samples, lambda: node(script, samples))
    actual = [cloud.sign_aws_request(host=sample["host"], path=sample["path"], headers=sample["headers"], body=sample["body"], region=sample["region"], service=sample["service"], access_key_id=sample["accessKeyId"], secret_access_key=sample["secretAccessKey"], sign_payload_header=sample["signPayloadHeader"], now=NOW) for sample in samples]
    for source, _, expected in found:
        assert actual == expected, source
