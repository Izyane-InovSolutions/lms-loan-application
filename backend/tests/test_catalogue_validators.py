"""Golden validation against the original catalogue validators with isolated fixture data."""
import copy
import datetime as dt
import json
from pathlib import Path
import subprocess

from core.settings_store import setting_default
from configuration import catalogue_validators as validators
from tests import golden
from tests.node_env import offline_env

MODULE = "test_catalogue_validators"


def test_catalogue_validators_match_node(monkeypatch):
    defaults = {key: setting_default(key) for key in ("products", "loanTypes", "collateral", "partners", "branches")}
    stamp = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(validators, "get_setting", lambda key: copy.deepcopy(defaults[key]))
    monkeypatch.setattr(validators, "fetch_one", lambda *args, **kwargs: None)
    monkeypatch.setattr(validators, "now", lambda: stamp)
    pricing = {**defaults["products"]["personal"], "name": "Test personal loan", "form": "personal"}
    samples = [{"key": "products", "value": {"personal": pricing}}, {"key": "products", "value": {"new-loan": pricing}},
               {"key": "loanTypes", "value": defaults["loanTypes"]}, {"key": "loanTypes", "value": {"types": []}},
               {"key": "partners", "value": {"list": [{"name": "Partner", "mouReference": "TEST", "mouEndsOn": "2026-02-31"}]}},
               {"key": "branches", "value": {"list": [{"name": "Main branch"}, {"name": "North branch", "active": False}]}},
               {"key": "collateral", "value": defaults["collateral"]}]
    for key, values in {
        "minAmount": [None, "", True, "1", -5, []], "maxAmount": [10, 0, "nope"], "defaultTenure": [0, 361, 1.5],
        "facilityFee": [2], "interestRate": [-1, 2], "form": ["business", "unknown"], "name": ["x", ""],
        "loanType": ["missing", "business"], "subcategory": ["missing"], "purpose": ["other", "vehicle", "unknown"],
        "documents": [[{"slot": "unknown"}], [{"slot": "payslips"}, {"slot": "payslips"}], [{"slot": "custom.extra"}], [{"slot": "custom.extra", "label": "Extra"}]],
        "collateral": [{"requirement": "amount", "requiredFrom": 0}, {"requirement": "required", "mustCover": True, "types": ["motor_vehicle", "motor_vehicle", "unknown"]}],
        "eligibility": [{"minIncome": 0, "repaymentShare": .04}], "preApproval": [{"enabled": True, "partnerId": "missing"}],
    }.items():
        samples.extend({"key": "products", "value": {"new-loan": {**pricing, key: value}}} for value in values)
    samples.extend({"key": key, "value": value} for key, values in {
        "products": [{"Bad key": pricing}, {"match-new": pricing}],
        "partners": [{"list": [{"name": "x"}]}, {"list": [{"name": "Partner", "mouReference": "T", "mouEndsOn": "bad"}]}],
        "branches": [{"list": [{"name": "None"}]}, {"list": [{"name": "Main", "id": "BAD"}]}],
        "collateral": [{"types": [{"key": "bad key"}]}, {"types": [{"key": "other", "label": "Other", "haircut": None, "ltv": .5}]},
                       {"types": [{"key": "other", "label": "Other", "haircut": 0, "ltv": .5}], "items": [{"code": "ab-1", "name": "Item", "type": "other"}]}],
    }.items() for value in values)
    script = """
import fs from 'node:fs';import {text} from './api/_lib/http.js';
import * as products from './src/config/loanProducts.js';import * as collateral from './src/config/collateral.js';
import {GUARANTOR_REQUIREMENTS} from './src/config/guarantors.js';import {PARTNER_ID_PATTERN} from './src/config/partners.js';import {BRANCH_ID_PATTERN} from './src/config/branches.js';
let input='';for await(const c of process.stdin)input+=c;const {samples,defaults}=JSON.parse(input);
const source=fs.readFileSync('api/_handlers/settings.js','utf8');
const snippet=source.slice(source.indexOf('const number ='),source.indexOf('const path ='));
const db={select:()=>({from:()=>({where:()=>({limit:async()=>[]})})})};
const schema={applications:{data:'data'},users:{}};
const DateAt=class extends Date {constructor(...args){super(...(args.length?args:['2026-12-01T00:00:00.000Z']))}};
const deps={...products,...collateral,GUARANTOR_REQUIREMENTS,PARTNER_ID_PATTERN,BRANCH_ID_PATTERN,text,getSetting:async key=>defaults[key],getDb:async()=>db,schema,sql:()=>null,and:()=>null,inArray:()=>null,notInArray:()=>null,Date:DateAt};
const all=new Function(...Object.keys(deps),snippet+';return {products:validateProducts,loanTypes:validateLoanTypes,partners:validatePartners,branches:validateBranches,collateral:validateCollateral};')(...Object.values(deps));
console.log(JSON.stringify(await Promise.all(samples.map(async ({key,value})=>{try{return {value:await all[key](value)}}catch(e){return {error:e.message}}}))));
"""
    payload = {"samples": samples, "defaults": defaults}

    def run_node():
        result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(payload),
                                capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    found = golden.expectations(MODULE, "catalogue-validators", payload, run_node)
    actual = []
    for sample in samples:
        try:
            actual.append({"value": validators.VALIDATORS[sample["key"]](sample["value"])})
        except Exception as error:
            actual.append({"error": str(error)})
    for source, _, answers in found:
        for sample, own, expected in zip(samples, actual, answers, strict=True):
            assert own == expected, (source, sample)
