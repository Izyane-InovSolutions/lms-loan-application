"""Shared submission rules against JS, including gaps unreachable with default products."""
import itertools

import pytest

from applications import collateral as c, eligibility as e, guarantors as g
from applications.products import build_products, build_collateral_catalog
from applications import applicant_rules as a, documents as d
from .test_application_helpers import node


def test_affordability_prices_and_messages_match_node():
    products = build_products()
    samples = [{"product": product, "figures": {"income": income, "commitments": commitments}, "amount": amount, "tenure": tenure}
               for product, income, commitments, amount, tenure in itertools.product(products, ("", "K1,000.50", "6000", 125000), (0, 1200), (500, 12000), (1, 12))]
    script = """
import {eligibilityFor,affordabilityError,readFigures,productTags} from './frontend/src/domain/eligibility.js';
import {priceLoan} from './frontend/src/domain/loanProducts.js';let s='';for await(const x of process.stdin)s+=x;
console.log(JSON.stringify(JSON.parse(s).map(x=>({figures:readFigures(x.figures),eligibility:eligibilityFor(x.product,x.figures),error:affordabilityError(x.product,x.figures,x.amount,x.tenure),price:priceLoan(x.amount,x.tenure,x.product),tags:productTags(x.product)}))));
"""
    expected = node(script, samples)
    for index, sample in enumerate(samples):
        product, figures, amount, tenure = (sample[key] for key in ("product", "figures", "amount", "tenure"))
        assert {"figures": e.read_figures(figures), "eligibility": e.eligibility_for(product, figures), "error": e.affordability_error(product, figures, amount, tenure), "price": e.price_loan(amount, tenure, product), "tags": e.product_tags(product)} == expected[index], index


def test_locale_currency_and_income_comparison_match_node():
    values = [0, -0.0, 1, 10, 100, 1000, 1000.5, 1234.5678, -1234.5675, 99999.9999, .0005, 1.0005]
    expected = node("import {formatKwacha} from './frontend/src/domain/loanProducts.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(formatKwacha)));", values)
    assert [e.kwacha(value) for value in values] == expected
    samples = [["K1,000", "1000"], ["1050", 1000], [1051, 1000], [None, 0], ["1.2.3", "5"]]
    expected = node("import {compareIncome} from './frontend/src/domain/eligibility.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>compareIncome(...x))));", samples)
    assert [e.compare_income(*sample) for sample in samples] == expected


@pytest.mark.fixed("#12")
@pytest.mark.parametrize("value", ["-5", -5, "K -5", "−5", "-0.5"])
def test_negative_amounts_are_refused(value):
    assert e.amount_of(value) is None
    assert e.read_figures({"income": value}) is None


def test_guarantor_required_optional_invalid_and_cleaned_match_node():
    valid = {"name": " Ada Banda ", "nrc": " 123456/78/9 ", "phone": "+260 977 123 456", "email": " ada@example.test ", "relationship": "Sibling", "address": " House 12, Lusaka "}
    samples = [{"product": {"guarantors": {"requirement": requirement}}, "data": {"guarantors": people}}
               for requirement, people in itertools.product(("none", "optional", "required", "unknown"), (None, [], [{}], [{"email": "ignored@example.test"}], [{"name": "A"}], [valid], [valid] * 4, [{**valid, "phone": "0977123456", "nrc": "not-nrc", "address": "", "relationship": "stranger"}]))]
    expected = node("import {guarantorsOf,guarantorErrors,cleanGuarantors,describeGuarantors,asksForGuarantors} from './frontend/src/domain/guarantors.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>({people:guarantorsOf(x.data),errors:guarantorErrors(x.product,x.data),clean:cleanGuarantors(x.data),description:describeGuarantors(x.data),asked:asksForGuarantors(x.product)}))));", samples)
    for index, sample in enumerate(samples):
        product, data = sample["product"], sample["data"]
        assert {"people": g.guarantors_of(data), "errors": g.guarantor_errors(product, data), "clean": g.clean_guarantors(data), "description": g.describe_guarantors(data), "asked": g.asks_for_guarantors(product)} == expected[index], index


def test_collateral_rules_terms_and_appraisal_match_node():
    catalog = build_collateral_catalog()
    valid = {"code": "MV-CAR", "type": "motor_vehicle", "description": " Toyota Hilux ABC 1234 ", "value": "180000"}
    samples = [{"product": {"collateral": {"requirement": requirement, "types": types, "requiredFrom": 10000, "mustCover": cover}}, "data": {"collateral": {"items": items}}, "amount": amount}
               for requirement, types, cover, items, amount in itertools.product(("none", "optional", "required", "amount"), ([], ["land_buildings"]), (False, True), ([], [{}], [valid], [{**valid, "value": -1, "description": "x"}], [valid] * 6), (5000, 100000))]
    script = """
import * as c from './frontend/src/domain/collateral.js';let s='';for await(const x of process.stdin)s+=x;
console.log(JSON.stringify(JSON.parse(s).map(x=>({requirement:c.collateralRequirement(x.product,x.amount),asked:c.asksForCollateral(x.product),label:c.describeRequirement(x.product),accepted:c.acceptedItems(x.product),items:c.collateralItems(x.data),errors:c.collateralErrors(x.product,x.data,x.amount),value:c.collateralValue(c.collateralItems(x.data)),lending:c.collateralLendingValue(c.collateralItems(x.data)),description:c.describeCollateral(x.data),appraised:c.appraisedItems(x.data,{'0':{marketValue:130000}})}))));
"""
    expected = node(script, samples)
    for index, sample in enumerate(samples):
        product, data, amount = (sample[key] for key in ("product", "data", "amount"))
        items = c.collateral_items(data)
        assert {"requirement": c.collateral_requirement(product, amount), "asked": c.asks_for_collateral(product), "label": c.describe_requirement(product), "accepted": c.accepted_items(product), "items": items, "errors": c.collateral_errors(product, data, amount), "value": c.collateral_value(items), "lending": c.collateral_lending_value(items), "description": c.describe_collateral(data), "appraised": c.appraised_items(data, {"0": {"marketValue": 130000}})} == expected[index], index
    data = {"collateral": {"items": [valid, {**valid, "code": "CD-FD", "value": 100.55}]}}
    expected = node("import {stampCollateral,pledgeTerms,describeTerms,DEFAULT_COLLATERAL_CATALOG as c} from './frontend/src/domain/collateral.js';let s='';for await(const x of process.stdin)s+=x;const d=JSON.parse(s);console.log(JSON.stringify({stamped:stampCollateral(d,c),terms:describeTerms(pledgeTerms(d.collateral.items[0]))}));", data)
    assert {"stamped": c.stamp_collateral(data, catalog), "terms": c.describe_terms(c.pledge_terms(valid))} == expected


def test_conditional_documents_and_director_slots_match_node():
    samples = [{"product": product, "data": {"employmentInfo": {"occupation": occupation, "nationality": nationality}, "businessInfo": {"businessType": structure}, "directorInfo": {"applicantNationality": nationality, "directors": [{}, {}]}, "collateral": {"items": [{}]}}}
               for product, occupation, nationality, structure in itertools.product(build_products(), (None, "Employed", "Self-employed", "Retired", "Student", "Legacy free text"), ("", "Zambia", "Malawi"), ("Sole Proprietorship", "Partnership", "Corporation", "Legacy free text"))]
    script = """
import * as a from './frontend/src/domain/applicantRules.js';import * as d from './frontend/src/domain/applications.js';let s='';for await(const c of process.stdin)s+=c;
console.log(JSON.stringify(JSON.parse(s).map(x=>({present:a.presentDocuments(x.product,x.data),crb:a.crbApplies(x.product.form,x.data),required:d.requiredSlots(x.product,x.data),requestable:d.requestableSlots(x.product,x.data),people:a.businessPeople(x.data.businessInfo.businessType),positions:a.positionsFor(x.data.businessInfo.businessType),employer:a.employerField(x.data.employmentInfo.occupation)}))));
"""
    expected = node(script, samples)
    for index, sample in enumerate(samples):
        product, data = sample["product"], sample["data"]
        assert {"present": a.present_documents(product, data), "crb": a.crb_applies(product["form"], data), "required": d.required_slots(product, data), "requestable": d.requestable_slots(product, data), "people": a.business_people(data["businessInfo"]["businessType"]), "positions": a.positions_for(data["businessInfo"]["businessType"]), "employer": a.employer_field(data["employmentInfo"]["occupation"])} == expected[index], index


def test_slot_labels_and_file_supersession_match_node():
    slots = ["nrcCopy", "passportCopy", "payslips", "custom.title-deed", "director.0.nrc", "director.2.passportPhoto", "valuation.0", "collateral.0", "collateral.1.2", "unknown", "boardResolution"]
    samples = [{"product": product, "slot": slot} for product, slot in itertools.product(build_products(), slots)]
    expected = node("import {describeSlot} from './frontend/src/domain/applications.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(x=>describeSlot(x.product,x.slot))));", samples)
    assert [d.describe_slot(sample["product"], sample["slot"]) for sample in samples] == expected
    paths = ["personal.documents.payslips", "business.documents.directorUploads.0.nrc", "personal.documents.custom.title-deed", "personal.documents.collateral.0.1", "invalid", "personal.documents."]
    expected = node("import {slotFromDraftPath} from './frontend/src/domain/applications.js';let s='';for await(const c of process.stdin)s+=c;console.log(JSON.stringify(JSON.parse(s).map(slotFromDraftPath)));", paths)
    assert [d.slot_from_draft_path(path) for path in paths] == expected
    rows = [{"id": str(index), "slot": slot, "createdAt": stamp, **({"source": source} if source else {})} for index, (slot, source, stamp) in enumerate([
        ("payslips", "applicant", "2026-12-01T00:00:00Z"), ("payslips", "staff", "2026-12-03T00:00:00Z"), ("payslips", "info_response", "2026-12-02T00:00:00Z"), ("payslips", "signed", "2026-12-04T00:00:00Z"), ("nrcCopy", None, "2026-12-01T00:00:00Z"), ("nrcCopy", "staff", "2026-12-01T00:00:00Z"), ("offer", "generated", "2026-12-01T00:00:00Z"), ("offer", "generated", "2026-12-02T00:00:00Z")])]
    expected = node("import {supersededDocuments,currentDocuments} from './frontend/src/domain/applications.js';let s='';for await(const c of process.stdin)s+=c;const d=JSON.parse(s);console.log(JSON.stringify({replaced:supersededDocuments(d),current:currentDocuments(d)}));", rows)
    assert {"replaced": d.superseded_documents(rows), "current": d.current_documents(rows)} == expected
