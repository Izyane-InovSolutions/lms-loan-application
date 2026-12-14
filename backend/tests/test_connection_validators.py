"""Run the original Node settings validators on the same inputs as their Python ports."""
import json
from pathlib import Path
import subprocess

from tests import golden
from tests.node_env import offline_env
from configuration.connection_validators import VALIDATORS

REPO = Path(__file__).resolve().parents[2]
MODULE = "test_connection_validators"


def test_connection_metadata_matches_shared_javascript():
    golden.check_exporter(MODULE, "export-ai", "backend/configuration/export-ai.mjs", timeout=30)


def test_connection_validators_match_node():
    bases = {
        "lmsConnection": {"methods": {key: "/" + key for key in ("login", "upload", "create", "byEmail")}, "timeoutSeconds": 60},
        "zra": {"timeoutSeconds": 10},
        "crb": {"reportReason": 2, "reportSector": 2, "timeoutSeconds": 30},
        "sms": {}, "ai": {}, "retention": {}, "prescreen": {}, "notifications": {},
    }
    cases = [{"key": key, "value": value} for key, value in bases.items()]
    cases += [{"key": key, "value": {**base, **change}} for key, base in bases.items() for change in (
        {}, {"enabled": []}, {"enabled": {}, "fallback": {}}, {"enabled": False},
        {"apiKey": None, "password": None, "apiSecret": None}, {"timeoutSeconds": "6"}, {"timeoutSeconds": True},
        {"timeoutSeconds": 0}, {"timeoutSeconds": 6.5}, {"timeoutSeconds": [10]},
    )]
    cases += [{"key": key, "value": {**bases[key], **change}} for key, changes in {
        "lmsConnection": [{"enabled": True, "baseUrl": url} for url in ("https://lms.test/", "ftp://x", "http://localhost:53041/x", "http://localhost.evil/x")]
            + [{"methods": {"login": path}} for path in ("//foreign.test", "\\evil", "login")]
            + [{"password": " x ", "disbursedStatuses": "Disbursed, Paid, "}],
        "zra": [{"baseUrl": url} for url in ("not a url", "http://x", "https://x/path", "https://x?x", "https://u:p@x", "HTTPS://X:443/", "https://x/#x", "https://x/", "https://[::1]", "https://x:bad")],
        "crb": [{"wsdlUrl": url} for url in ("not a url", "https://x/wsdl", "http://[::1]:5000/wsdl", "http://remote/wsdl", "https://u:p@x/wsdl")]
            + [{"testIdentity": identity} for identity in ("a|b|c", "a|b", "a| |c", " a | b | c ")]
            + [{"transportPassword": " x ", "messagePassword": None, "autoPull": 0}],
        "retention": [{"declinedDays": raw} for raw in (None, "", True, False, [], [2], 3650, 3651, 1.5, "0x10")],
        "ai": [{"provider": "mistral", "fallbacks": ["mistral", "nope", "gemini", "mistral"], "ocr": "aws-textract"},
               {"geminiModel": "gemini model"}, {"geminiModel": "α-model"}, {"azureOpenaiEndpoint": "http://x"},
               {"openaiCompatibleBaseUrl": "http://x/v1///"}, {"googleServiceAccount": "bad"}, {"googleServiceAccount": "{}"},
               {"googleServiceAccount": None}, {"googleServiceAccount": json.dumps({"type": "service_account", "client_email": "test@offline.test", "private_key": "test-only"})}],
        "sms": [{"username": ["one", "two"], "apiKey": None, "senderId": "x" * 15}],
        "prescreen": [{"autoDecline": raw} for raw in ([], {}, 0, "false", None)],
        "notifications": [{"staffEmail": [], "customerSms": "false"}],
    }.items() for change in changes]
    script = r"""
import fs from 'node:fs';
import {text} from './api/_lib/http.js';
import {parseServiceAccount} from './api/_lib/ai/cloud/google.js';
import {AI_CONNECTIONS, AI_FIELDS, AI_MODEL_PROVIDERS, OCR_ENGINES} from './src/config/aiProviders.js';
const source=fs.readFileSync('api/_handlers/settings.js','utf8');
const numeric=source.slice(source.indexOf('const number ='),source.indexOf('const validatePricing ='));
const helpers=source.slice(source.indexOf('const path ='),source.indexOf('const lookupLimit ='));
const validators=source.slice(source.indexOf('const VALIDATORS ='),source.indexOf('const getSettings ='));
const names=['validateKyc','validateProducts','validatePartners','validateBranches','validateCollateral','validateLoanTypes','validateStagesConfig','validateDocumentKinds'];
const fn=new Function('text','parseServiceAccount','AI_CONNECTIONS','AI_FIELDS','AI_MODEL_PROVIDERS','OCR_ENGINES',...names,numeric+helpers+"const CRB_PROVIDERS=['environment','none','demo','product109'];"+validators+'return VALIDATORS;');
const all=fn(text,parseServiceAccount,AI_CONNECTIONS,AI_FIELDS,AI_MODEL_PROVIDERS,OCR_ENGINES,...names.map(()=>()=>{}));
let input='';for await(const chunk of process.stdin)input+=chunk;
console.log(JSON.stringify(JSON.parse(input).map(({key,value})=>{try{return {value:all[key](value)}}catch(e){return {error:e.message}}})));
"""
    def run_node():
        result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=REPO, input=json.dumps(cases),
                                env=offline_env(), capture_output=True, text=True, encoding="utf-8", timeout=30)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    found = golden.expectations(MODULE, "connection-validators", cases, run_node)
    actual = []
    for sample in cases:
        try:
            actual.append({"value": VALIDATORS[sample["key"]](sample["value"])})
        except Exception as error:
            actual.append({"error": str(error)})
    for source, _, expected in found:
        for sample, own, answer in zip(cases, actual, expected, strict=True):
            assert own == answer, (source, sample)
