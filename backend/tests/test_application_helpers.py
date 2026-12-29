"""Cross-runtime checks for the customer list's shared business rules."""
import json
import datetime as dt
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from applications.customer import product_names, summary, vocabulary
from applications.terms import schedule_for, summarize_terms
from applications.products import build_products, build_loan_types, build_collateral_catalog, active_catalog
from tests import golden
from .node_env import offline_env

ROOT = Path(__file__).resolve().parents[2]
MODULE = "test_application_helpers"


def node(script, payload):
    executable = shutil.which("node")
    if not executable:
        pytest.skip("Node is required for application golden tests")
    result = subprocess.run([executable, "--input-type=module", "-e", script], cwd=ROOT, input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_repayment_schedules_and_totals_match_node():
    samples = [{"amount": 5123.45, "tenure": tenure, "annualRate": rate, "frequency": frequency, "calculation": calculation, "effectiveDate": "2028-01-31", "charges": [{"type": "percent", "value": 5.5}, {"type": "fixed", "value": 12.34}]}
               for frequency in ("monthly", "quarterly", "fortnightly", "weekly") for calculation in ("flat", "reducing") for tenure in (1, 6, 17) for rate in (0, 0.1, 60, 300)]
    script = "import {scheduleFor,summarizeTerms} from './src/config/loanTerms.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(t=>({schedule:scheduleFor(t),summary:summarizeTerms(t)}))));"
    found = golden.expectations(MODULE, "repayment-schedules", samples, lambda: node(script, samples))
    actual = [{"schedule": schedule_for(sample), "summary": summarize_terms(sample)} for sample in samples]
    for source, _, expected in found:
        for index in range(len(samples)):
            assert actual[index] == expected[index], f"terms sample {index} ({source})"


def test_product_name_projection_matches_node():
    samples = [{}, {"personal": {"name": "Salary loan"}}, {"personal": None, "business": None},
               {"custom": {"form": "business", "name": "Custom loan"}}, {"custom": {"form": "invalid", "name": "Ignored"}},
               {"personal": {"deleted": True, "name": "Retired salary"}}, {"personal": {"name": None}}]
    script = "import {buildProducts} from './src/config/loanProducts.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(v=>Object.fromEntries(buildProducts(v).map(p=>[p.id,p.name])))));"
    found = golden.expectations(MODULE, "product-names", samples, lambda: node(script, samples))
    actual = [product_names(sample) for sample in samples]
    for source, _, expected in found:
        assert actual == expected, source
    golden.check_exporter(MODULE, "export-vocabulary", "backend/applications/export-vocabulary.mjs", timeout=30)


def test_product_category_and_collateral_builders_match_node():
    samples = [
        {}, {"products": {"personal": None}},
        {"products": {"personal": {"name": "Changed", "enabled": False, "eligibility": {"maxAge": 66}, "collateral": {"minCoverage": 1.5}}}},
        {"products": {"new-product": {"form": "business", "name": "New", "enabled": True, "documents": [{"slot": "custom.test", "label": "Test", "required": 1}], "createdAt": "2026-01-01"}}},
        {"products": {"constructor": {"form": "personal", "name": "Ignored like Node"}}},
        {"loanTypes": {"types": [{"key": "new", "label": "New", "form": "personal"}, {"key": "bad", "label": "Bad", "form": "no"}]}},
        {"collateral": {"types": [{"key": "motor_vehicle", "label": "Vehicle"}, {"key": "custom", "label": "Custom", "haircut": "0.1", "ltv": None}, {"key": "old", "label": "Old", "retired": True}], "items": [{"code": "A", "type": "custom", "name": "Custom item"}, {"code": "B", "type": "missing", "name": "Dropped"}, {"code": "C", "type": "old", "name": "Retired"}]}},
    ]
    script = """
import {buildProducts,buildLoanTypes} from './src/config/loanProducts.js';
import {buildCollateralCatalog,activeCatalog} from './src/config/collateral.js';
let s='';for await(const c of process.stdin)s+=c;
console.log(JSON.stringify(JSON.parse(s).map(x=>({products:buildProducts(x.products),loanTypes:buildLoanTypes(x.loanTypes),catalog:buildCollateralCatalog(x.collateral),active:activeCatalog(buildCollateralCatalog(x.collateral))}))));
"""
    found = golden.expectations(MODULE, "catalogue-builders", samples, lambda: node(script, samples))
    actual = []
    for sample in samples:
        catalogue = build_collateral_catalog(sample.get("collateral"))
        actual.append({"products": build_products(sample.get("products")), "loanTypes": build_loan_types(sample.get("loanTypes")), "catalog": catalogue, "active": active_catalog(catalogue)})
    for source, _, expected in found:
        for index in range(len(samples)):
            assert actual[index] == expected[index], f"catalogue sample {index} ({source})"


def test_customer_summary_matches_node():
    terms = {"amount": 5000, "tenure": 6, "frequency": "monthly", "annualRate": 60, "calculation": "flat", "effectiveDate": "2026-12-01", "charges": [{"type": "percent", "value": 5}]}
    applications = [{"id": "case", "reference": "LOS-2026-000001", "loanType": "personal", "productId": "personal", "amount": 5000, "tenure": 6,
                     "totalRepayable": 6500, "monthlyInstalment": 1083.33, "status": status, "submittedAt": "2026-12-01T00:00:00.000Z", "decidedAt": None,
                     "infoRequest": {"message": "Send a document"}, "approvedAmount": 5000, "approvedTenure": 6, "offerExpiresAt": "2026-12-20T00:00:00.000Z", "terms": terms}
                    for status in [*vocabulary()["statuses"], "unknown"]]
    script = """
import fs from 'node:fs';
import {APPLICATION_STATUSES,WITHDRAWABLE_STATUSES} from './src/config/applications.js';
import {productFor,buildProducts} from './src/config/loanProducts.js';
import {summarizeTerms} from './src/config/loanTerms.js';
const source=fs.readFileSync('api/_handlers/applications.js','utf8');
const snippet=source.slice(source.indexOf('const customerSummary ='),source.indexOf('/** Applications the LMS holds'));
const summarize=new Function('APPLICATION_STATUSES','productFor','summarizeTerms','WITHDRAWABLE_STATUSES',snippet+';return customerSummary;')(APPLICATION_STATUSES,productFor,summarizeTerms,WITHDRAWABLE_STATUSES);
let s='';for await(const c of process.stdin)s+=c;
console.log(JSON.stringify(JSON.parse(s).map(a=>summarize(a,buildProducts()))));
"""
    found = golden.expectations(MODULE, "customer-summary", applications, lambda: node(script, applications))
    actual = [summary(application, product_names({})) for application in applications]
    for source, _, expected in found:
        assert actual == expected, source


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_customer_list_scopes_by_owner_or_email_and_keeps_numeric_money(monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from django.utils import timezone
    from applications import customer
    from core.json import dumps
    from integrations import effective
    from db.models import Application, User

    owner = User.objects.create(email="owner@parity.test", name="Owner", role="customer")
    other = User.objects.create(email="other@parity.test", name="Other", role="customer")
    stamp = timezone.now()
    rows = []
    for index, (person, address) in enumerate(((owner, "old-address@parity.test"), (other, owner.email), (other, other.email))):
        rows.append(Application.objects.create(customer=person, reference=f"LOS-2026-{index:06}", submission_key=f"test-{index}",
                     loan_type="personal", applicant_email=address, applicant_name="Applicant", amount=5000, tenure=6, total_repayable=6500,
                     monthly_instalment=1083.33, data={}, submitted_at=stamp - dt.timedelta(hours=index)))
    monkeypatch.setattr(customer, "require_user", lambda *args, **kwargs: {"id": str(owner.id), "email": owner.email})
    monkeypatch.setattr(customer, "get_lms", lambda: None)
    monkeypatch.setattr(customer, "get_setting", lambda key: {"personal": {"name": "Renamed salary"}})
    monkeypatch.setattr(effective, "get_setting", lambda key: {"personal": {"name": "Renamed salary"}})  # product names come through integrations/effective.py
    with CaptureQueriesContext(connection) as queries:
        result = json.loads(dumps(customer.list_mine(object())))
    assert [row["id"] for row in result["applications"]] == [str(row.id) for row in rows[:2]]
    assert result["earlier"] == []
    assert all(row["productName"] == "Renamed salary" and isinstance(row["amount"], (int, float)) for row in result["applications"])
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries)
