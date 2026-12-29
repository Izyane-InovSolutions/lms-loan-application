"""Policy engine and product qualification compared directly with the shared JS."""
import copy
import datetime as dt
import itertools
import json
import os
from pathlib import Path

import pytest

from applications import policy as p, product_eligibility as e, document_checks as d, facts as f
from applications.products import build_products
from tests import golden
from .test_application_helpers import node

MODULE = "test_policy_rules"


def result_of(function, value):
    try:
        return {"value": function(value)}
    except ValueError as error:
        return {"error": str(error)}


def test_policy_vocabulary_is_current():
    golden.check_exporter(MODULE, "export-policy", "backend/applications/export-policy.mjs", timeout=30)


def test_credit_engine_unknown_facts_scope_boolean_strictness_and_outcomes():
    rules = p.vocabulary()["rules"]
    facts = [{}, {"amount": 5000, "applicant_age": 17, "debt_to_income": .55, "location_provided": False}, {"applicant_age": 30, "net_monthly_pay": 10000, "debt_to_income": .1, "location_provided": True}, {"documents_unchecked": 4, "documents_wrong_type": 1, "business_age_months": 8}, {"location_provided": 0, "address_found": 1}, {"kyc_confirmed_on_record": False, "id_contact_mismatch": True}]
    samples = [{"rules": rules, "facts": value, "form": form} for value, form in itertools.product(facts, ("personal", "business"))]
    script = "import {evaluateRules} from './src/config/creditRules.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>evaluateRules(x.rules,x.facts,x.form))));"
    found = golden.expectations(MODULE, "evaluate-rules", samples, lambda: node(script, samples))
    actual = [p.evaluate_rules(sample["rules"], sample["facts"], sample["form"]) for sample in samples]
    for source, _, expected in found:
        assert actual == expected, source
    pairs = [(actual, expected) for actual, expected in itertools.product((True, False, 0, 1, "1", None), repeat=2)]
    for actual, expected in pairs:
        numeric = isinstance(actual, (int, float)) and not isinstance(actual, bool) and isinstance(expected, (int, float)) and not isinstance(expected, bool)
        assert p.compare("eq", actual, expected) == (actual == expected and (numeric or type(actual) is type(expected)))


def test_policy_validation_and_legacy_conversion_match_node():
    good = {"id": "policy", "name": " Personal ", "product": "personal", "rules": [{"id": "same", "fact": "applicant_age", "operator": "lt", "value": 18, "outcome": "decline", "message": " Too young "}]}
    samples = [None, "bad", [], [good], [good, {**good, "name": "personal"}], [{"name": ""}], [{**good, "product": "both"}], [{**good, "rules": [{**good["rules"][0], "fact": "unknown"}]}]]
    for change in ({"operator": "invalid"}, {"outcome": "no"}, {"value": "bad"}, {"value": None}, {"message": ""}, {"fact": "location_provided", "value": 1}, {"outcome": "not_eligible", "products": []}, {"outcome": "not_eligible", "products": ["personal", "personal", "X", "valid-product"], "operator": "missing"}, {"outcome": "not_eligible", "products": ["personal", "personal", "X", "valid-product"]}):
        samples.append([{**good, "rules": [{**good["rules"][0], **change}]}])
    script = "import {validatePolicies} from './src/config/creditRules.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>{try{return {value:validatePolicies(x)}}catch(e){return {error:e.message}}})));"
    found = golden.expectations(MODULE, "validate-policies", samples, lambda: node(script, samples))
    actual = [result_of(p.validate_policies, value) for value in samples]
    for source, _, expected in found:
        assert actual == expected, source
    stored = [None, [], p.vocabulary()["rules"], {"policies": p.vocabulary()["policies"]}]
    script = "import {rulesToPolicies,flattenPolicies} from './src/config/creditRules.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>({policies:rulesToPolicies(x),flat:flattenPolicies(rulesToPolicies(x))}))));"
    found = golden.expectations(MODULE, "legacy-policy-conversion", stored, lambda: node(script, stored))
    actual = [{"policies": p.rules_to_policies(value), "flat": p.flatten_policies(p.rules_to_policies(value))} for value in stored]
    for source, _, expected in found:
        assert actual == expected, source


def test_fact_format_and_conditions_match_node():
    samples = [{"fact": fact, "value": value} for fact, value in itertools.product(p.vocabulary()["facts"], (None, 0, 1, 1234.567, -1.5))]
    script = "import {formatFact} from './src/config/creditRules.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>formatFact(x.fact,x.value))));"
    found = golden.expectations(MODULE, "format-fact", samples, lambda: node(script, samples))
    actual = [p.format_fact(sample["fact"], sample["value"]) for sample in samples]
    for source, _, expected in found:
        assert actual == expected, source
    rules = p.vocabulary()["rules"] + [{"fact": "unknown", "operator": "missing"}]
    script = "import {describeCondition} from './src/config/creditRules.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(describeCondition)));"
    found = golden.expectations(MODULE, "describe-condition", rules, lambda: node(script, rules))
    actual = [p.describe_condition(rule) for rule in rules]
    for source, _, expected in found:
        assert actual == expected, source


def test_product_matching_and_eligibility_validation_match_node():
    products, rules = build_products(), p.vocabulary()["eligibility"] + e.policy_eligibility_rules(p.vocabulary()["policies"])
    samples = [{"form": form, "facts": facts, "income": income} for form, facts, income in itertools.product(("personal", "business"), ({}, {"applicant_age": 17, "identity_mismatches": 1}, {"applicant_age": 30, "net_monthly_pay": 12000, "average_monthly_credits": 100000, "identity_mismatches": 0}), (None, "K6,000", 100000))]
    script = "import {matchProducts,DEFAULT_ELIGIBILITY_RULES,policyEligibilityRules} from './src/config/productEligibility.js';import {DEFAULT_POLICIES} from './src/config/creditRules.js';import {buildProducts} from './src/config/loanProducts.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>matchProducts(buildProducts().filter(p=>p.form===x.form),[...DEFAULT_ELIGIBILITY_RULES,...policyEligibilityRules(DEFAULT_POLICIES)],x.facts,{form:x.form,statedIncome:x.income,commitments:500}))));"
    found = golden.expectations(MODULE, "match-products", samples, lambda: node(script, samples))
    actual = [e.match_products([product for product in products if product["form"] == sample["form"]], rules, sample["facts"], form=sample["form"], stated_income=sample["income"], commitments=500) for sample in samples]
    for source, _, expected in found:
        assert actual == expected, source
    good = {"fact": "applicant_age", "operator": "gte", "value": 18, "message": " Be an adult ", "products": ["personal", "personal", "unknown"], "loanTypes": ["personal"]}
    samples = [None, [], [good], [{**good, "fact": "amount"}], [{**good, "operator": "missing"}], [{**good, "value": None}], [{**good, "value": True}], [{**good, "message": ""}], [good, good]]
    script = "import {validateEligibilityRules} from './src/config/productEligibility.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>{try{return {value:validateEligibilityRules(x,{productIds:['personal'],loanTypeKeys:['personal']})}}catch(e){return {error:e.message}}})));"
    found = golden.expectations(MODULE, "validate-eligibility", samples, lambda: node(script, samples))
    actual = [result_of(lambda value: e.validate_eligibility_rules(value, product_ids=["personal"], loan_type_keys=["personal"]), value) for value in samples]
    for source, _, expected in found:
        assert actual == expected, source


def test_document_mismatches_notes_and_server_facts_match_node():
    expected = {"name": "Ada Chanda Banda", "nrc": "123456/78/9", "passport": "AB 123456", "companyName": "Acme Mining Limited", "holderIsCompany": True, "tpin": "2001234567"}
    analyses = [None, {"extracted": {}, "issues": [], "matchesExpectedType": True}, {"extracted": {"nrcNumber": "111111/78/9", "holderName": "Someone Else", "passportNumber": "XY123456", "companyName": "Other Co", "tpinNumber": "2009999999"}, "issues": [{"code": "expired", "message": "Expired."}], "matchesExpectedType": False, "detectedType": "invoice", "legibility": "illegible", "authenticityConcerns": ["Different font"]}, {"extracted": {"holderName": "Banda Ada", "companyName": "Acme Mining Ltd", "netPay": "K6,000.55", "nrcNumber": "123456789"}, "issues": [], "matchesExpectedType": True}]
    script = "import {findFormMismatches,documentNotes} from './src/utils/documentChecks.js';let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify(x.analyses.map(a=>({mismatches:findFormMismatches(a,x.expected),notes:documentNotes(a,x.expected)}))));"
    payload = {"analyses": analyses, "expected": expected}
    found = golden.expectations(MODULE, "document-mismatches", payload, lambda: node(script, payload))
    actual = [{"mismatches": d.find_form_mismatches(analysis, expected), "notes": d.document_notes(analysis, expected)} for analysis in analyses]
    for source, _, want in found:
        assert actual == want, source
    applications = []
    documents = [{"slot": "payslips", "docType": "payslips", "aiAnalysis": analyses[-1]}, {"slot": "bankStatements", "docType": "bankStatements", "aiAnalysis": {**analyses[2], "extracted": {"averageMonthlyCredits": "21,000"}}}, {"slot": "passportPhoto", "docType": "passportPhoto", "aiAnalysis": None}, {"slot": "tpin", "docType": "tpin", "aiAnalysis": None}]
    terms = {"amount": 5000, "tenure": 6, "frequency": "weekly", "annualRate": 60, "calculation": "flat", "effectiveDate": "2026-12-01", "charges": []}
    for form, manual, birthday in itertools.product(("personal", "business"), (None, 0, 9000), ("1990-12-06", "1990-12-08", "invalid")):
        applications.append({"loanType": form, "amount": 5000, "tenure": 6, "monthlyInstalment": 900, "terms": terms if manual == 9000 else None, "checks": {"figures": {"netPay": {"value": manual}}}, "data": {"personalInfo": {"firstName": "Ada", "surname": "Banda", "nrc": "123456/78/9", "birthDate": birthday}, "directorInfo": {"applicantBirthDate": birthday, "directors": [{"name": "Someone", "nrc": "123"}]}, "businessInfo": {"establishedDate": "2020-01-31", "companyName": "Acme Mining Ltd"}, "eligibility": {"income": 7000}, "collateral": {"items": [{"code": "MV-CAR", "value": 20000}]}}, "valuations": {"0": {"marketValue": 15000}}, "identityFlags": [], "kyc": {"found": True, "contact": "record"}})
    script = """
import {computeFacts} from './api/_lib/prescreen/facts.js';const RealDate=Date;globalThis.Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-12-07T10:00:00Z']))}};
let s='';for await(const c of process.stdin)s+=c;const x=JSON.parse(s);console.log(JSON.stringify(x.applications.map(a=>computeFacts(a,x.documents,{locations:[{}],crbScore:650,addressFound:true,locationDistanceKm:2.5}))));
"""
    payload = {"applications": applications, "documents": documents}
    found = golden.expectations(MODULE, "compute-facts", payload, lambda: node(script, payload))
    actual = [f.compute_facts(application, documents, {"locations": [{}], "crbScore": 650, "addressFound": True, "locationDistanceKm": 2.5}, now=dt.datetime(2026, 12, 7, 10, tzinfo=dt.timezone.utc)) for application in applications]
    for source, _, want in found:
        assert actual == want, source


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_legacy_policy_setup_is_idempotent_preserves_other_settings_and_gets_only_read(monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from core.json import dumps
    from staff.db import execute, fetch_all, fetch_one
    from applications import rulesets, rule_routes
    execute("DELETE FROM rulesets")
    stamp = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
    execute("INSERT INTO rulesets(version,status,rules,note,published_at) VALUES (1,'published',%s::jsonb,'Existing custom policy',%s)", [dumps({"policies": [], "eligibility": []}), stamp])
    stored = {"bespoke": {"name": "Custom loan", "form": "personal", "enabled": True, "eligibility": {"minIncome": 5000, "repaymentShare": .25}, "facilityFee": 200}, "personal": {"name": "Kept name"}}
    execute("INSERT INTO settings(key,value) VALUES ('products',%s::jsonb) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", [dumps(stored)])
    published = rulesets.prepare_rulesets(connection)
    assert published["version"] == 2
    rule = next(rule for policy in published["rules"]["policies"] for rule in policy["rules"] if "bespoke" in rule["products"])
    assert rule["value"] == 5000 and rule["operator"] == "lt" and rule["fact"] == "net_monthly_pay"
    saved = fetch_one("SELECT value FROM settings WHERE key='products'")["value"]
    assert saved["bespoke"] == {**stored["bespoke"], "eligibility": {"minIncome": None, "repaymentShare": .25}}
    assert saved["personal"]["name"] == "Kept name"
    before = fetch_all("SELECT * FROM rulesets ORDER BY version")
    rulesets.prepare_rulesets(connection)
    assert fetch_all("SELECT * FROM rulesets ORDER BY version") == before
    monkeypatch.setattr(rule_routes, "require_user", lambda *args, **kwargs: {"id": "admin"})
    with CaptureQueriesContext(connection) as queries:
        overview = rule_routes.get_rules(None)
    assert overview["published"]["version"] == 2
    assert [entry["version"] for entry in overview["history"]] == [2, 1]
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries)
