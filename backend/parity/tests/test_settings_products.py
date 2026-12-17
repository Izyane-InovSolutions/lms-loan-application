"""PUT /settings/products (a per-id upsert), PUT /settings/loanTypes and
DELETE /settings/products/{id}."""

import pytest

from _settings_helpers import cases, API, SETTINGS, scrub_stub_urls, settings_of  # noqa: F401

PRODUCTS = f"{SETTINGS}/products"

PRICING = {
    "enabled": True,
    "minAmount": 500,
    "maxAmount": 20000,
    "exampleAmount": 2000,
    "minTenure": 1,
    "maxTenure": 6,
    "defaultTenure": 3,
    "interestRate": 0.08,
    "interestBasis": "month",
    "facilityFee": 0.02,
    "facilityFeeType": "percent",
}

ADVANCE = {
    **PRICING,
    "form": "personal",
    "name": "Salary advance",
    "loanType": "personal",
    "subcategory": "non-asset",
    "purpose": "other",
    "customPurpose": "Bridging to payday",
    "interestType": "variable",
    "guarantors": {"requirement": "optional"},
    "eligibility": {"minIncome": 3000, "repaymentShare": 0.5},
    "tagline": "Until payday",
    "description": "A short loan against your next salary.",
    "documents": [{"slot": "payslips", "required": True}, {"slot": "custom.employer-letter", "label": "Employer letter", "description": "On letterhead."}],
    "collateral": {"requirement": "amount", "types": ["motor_vehicle", "nope", "motor_vehicle"], "requiredFrom": 10000, "mustCover": True},
}


def test_products_upsert_one_id(signed_in, anon):
    admin = signed_in("admin")
    saved = admin.put(PRODUCTS, json={"salary-advance": ADVANCE}, expect=200).json()["products"]
    # The built-in products are kept as they were.
    assert set(saved) == {"personal", "business", "salary-advance"}
    assert settings_of(admin)["products"] == saved
    product = saved["salary-advance"]
    assert product["collateral"]["types"] == ["motor_vehicle"]
    assert (product["form"], product["subcategory"], product["interestType"]) == ("personal", "non-asset", "variable")
    # Unknown choices fall back; documents left out are kept.
    changed = {k: v for k, v in ADVANCE.items() if k != "documents"}
    changed.update({"interestType": "weird", "guarantors": {"requirement": "many"}, "collateral": {"requirement": "always"}, "interestBasis": "year", "purpose": "nonsense"})
    product = admin.put(PRODUCTS, json={"salary-advance": changed}, expect=200).json()["products"]["salary-advance"]
    assert product["documents"] == saved["salary-advance"]["documents"]
    anon.get(f"{API}/products", expect=200)


def test_products_pre_approval(signed_in):
    admin = signed_in("admin")
    admin.put(f"{SETTINGS}/partners", json={"list": [{"name": "Zambia Sugar", "mouReference": "M-1", "mouEndsOn": "2027-06-30"}]}, record=False, expect=200)
    product = {**ADVANCE, "preApproval": {"enabled": True, "partnerId": "zambia-sugar", "maxAmount": ""}}
    saved = admin.put(PRODUCTS, json={"salary-advance": product}, expect=200).json()["products"]["salary-advance"]
    assert saved["preApproval"] == {"enabled": True, "partnerId": "zambia-sugar", "maxAmount": None}


@pytest.mark.parametrize(
    "products, message",
    cases([
        ({"Bad Id": ADVANCE}, "\"Bad Id\" can’t be a product id: use lower-case letters, numbers and dashes."),
        ({"match-personal": ADVANCE}, "Product ids can’t start with \"match-\": it is kept for “we’ll match you” applications."),
        ({"salary-advance": {**ADVANCE, "form": "nonsense"}}, "Choose the application form \"Salary advance\" uses."),
        ({"salary-advance": {**ADVANCE, "name": "SA"}}, "Every loan product needs a name of at least 3 characters."),
        ({"salary-advance": {**ADVANCE, "loanType": "mortgages"}}, "Salary advance: choose the loan category it belongs to."),
        ({"salary-advance": {**ADVANCE, "loanType": "business"}}, "Salary advance uses the individual form, so it can only belong to a loan category that uses that form."),
        ({"salary-advance": {**ADVANCE, "subcategory": "nonsense"}}, "Salary advance: choose one of the sub categories of Personal loans."),
        ({"salary-advance": {**ADVANCE, "minAmount": 0}}, "Salary advance: minimum amount must be a number from 1."),
        ({"salary-advance": {**ADVANCE, "minAmount": 30000}}, "Salary advance: the minimum amount is above the maximum."),
        ({"salary-advance": {**ADVANCE, "minTenure": 7}}, "Salary advance: the shortest tenure is above the longest."),
        ({"salary-advance": {**ADVANCE, "defaultTenure": 400}}, "Salary advance: default tenure must be a whole number from 1 to 360."),
        ({"salary-advance": {**ADVANCE, "maxTenure": 361}}, "Salary advance: longest tenure must be a whole number from 1 to 360."),
        ({"salary-advance": {**ADVANCE, "defaultTenure": 2, "minTenure": 3}}, "Salary advance: the default tenure must be within the tenure range."),
        ({"salary-advance": {**ADVANCE, "exampleAmount": 100}}, "Salary advance: the example amount must be within the amount range."),
        ({"salary-advance": {**ADVANCE, "interestRate": 1.5}}, "Salary advance: interest rate must be a number from 0 to 1."),
        ({"salary-advance": {**ADVANCE, "facilityFee": 2}}, "Salary advance: a percentage fee is a fraction, e.g. 0.02 for 2%."),
        ({"salary-advance": {**ADVANCE, "purpose": "other", "customPurpose": ""}}, "Salary advance: say what the loan is for, or choose one of the listed purposes."),
        ({"salary-advance": {**ADVANCE, "eligibility": {"repaymentShare": 2}}}, "Salary advance: the share of income for repayments must be a number from 0.05 to 1."),
        ({"salary-advance": {**ADVANCE, "documents": [{"slot": "nonsense"}]}}, "Salary advance: unknown document \"nonsense\"."),
        ({"salary-advance": {**ADVANCE, "documents": [{"slot": "payslips"}, {"slot": "payslips"}]}}, "Salary advance: \"Latest three payslips\" is listed twice."),
        ({"salary-advance": {**ADVANCE, "documents": [{"slot": "custom.letter"}]}}, "Salary advance: every document needs a name."),
        ({"salary-advance": {**ADVANCE, "collateral": {"requirement": "amount", "requiredFrom": 0}}}, "Salary advance: the amount collateral is required from must be a number from 1."),
        ({"salary-advance": {**ADVANCE, "preApproval": {"enabled": True, "partnerId": "nobody"}}}, "Salary advance: choose the partner whose employees it is pre-approved for."),
        ({"business": {**PRICING, "name": "Business loan", "preApproval": {"enabled": True}}}, "Business loan: only personal loans can be pre-approved for a partner's employees."),
    ]),
)
def test_products_invalid(signed_in, products, message):
    r = signed_in("admin").put(PRODUCTS, json=products, expect=400)
    assert r.json() == {"code": "invalid_input", "message": message}


def test_products_keep_one_switched_on(signed_in):
    admin = signed_in("admin")
    current = settings_of(admin)["products"]
    body = {key: {**current[key], "name": f"{key.title()} loan", "enabled": False} for key in ("personal", "business")}
    r = admin.put(PRODUCTS, json=body, expect=400)
    assert r.json()["message"] == "Keep at least one loan product switched on."


def test_delete_product_never_used(signed_in):
    admin = signed_in("admin")
    admin.put(PRODUCTS, json={"salary-advance": ADVANCE}, record=False, expect=200)
    body = admin.delete(f"{PRODUCTS}/salary-advance", expect=200).json()
    assert (body["kept"], body["applications"], body["products"]["salary-advance"]) == (False, 0, None)
    assert settings_of(admin)["products"]["salary-advance"] is None
    # Gone from every list, so a second delete is a 404, and the id can be used again.
    assert admin.delete(f"{PRODUCTS}/salary-advance", expect=404).json()["code"] == "not_found"
    admin.put(PRODUCTS, json={"salary-advance": ADVANCE}, expect=200)


def test_delete_product_with_applications_is_kept(signed_in, baseline):
    admin = signed_in("admin")
    admin.put(PRODUCTS, json={"salary-advance": ADVANCE}, record=False, expect=200)
    conn = baseline[0]
    conn.execute(
        "INSERT INTO applications (reference, submission_key, loan_type, product_id, applicant_email, applicant_name, amount, tenure, total_repayable, monthly_instalment, data, state)"
        " VALUES ('PAR-0001', 'parity-kept', 'personal', 'salary-advance', 'kept@parity.test', 'Kept Applicant', 5000, 3, 5400, 1800, '{}'::jsonb, 'declined')"
    )
    body = admin.delete(f"{PRODUCTS}/salary-advance", expect=200).json()
    assert (body["kept"], body["applications"]) == (True, 1)
    assert body["products"]["salary-advance"]["deleted"] is True and body["products"]["salary-advance"]["enabled"] is False
    r = admin.put(PRODUCTS, json={"salary-advance": ADVANCE}, expect=400)
    assert r.json()["message"] == "The product \"salary-advance\" was deleted. Give a new product another id."


def test_delete_the_last_product_switched_on(signed_in):
    admin = signed_in("admin")
    business = settings_of(admin)["products"]["business"]
    admin.put(PRODUCTS, json={"business": {**business, "name": "Business loan", "enabled": False}}, record=False, expect=200)
    r = admin.delete(f"{PRODUCTS}/personal", expect=400)
    assert r.json()["code"] == "invalid_input"


def test_delete_product_refusals(anon, signed_in):
    assert anon.delete(f"{PRODUCTS}/personal", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("loan_officer").delete(f"{PRODUCTS}/personal", expect=403).json()["code"] == "forbidden"
    admin = signed_in("admin")
    assert admin.delete(f"{PRODUCTS}/personal", headers={"Origin": "http://evil.example"}, expect=403).json()["code"] == "cross_origin"
    assert admin.delete(f"{PRODUCTS}/no-such-product", expect=404).json()["code"] == "not_found"


# ---------------------------------------------------------------------------
# Loan categories
# ---------------------------------------------------------------------------


def test_loan_types(signed_in):
    admin = signed_in("admin")
    current = settings_of(admin)["loanTypes"]["types"]
    added = {"key": "agri", "label": "Agricultural loans", "form": "business", "description": "Farming."}
    saved = admin.put(f"{SETTINGS}/loanTypes", json={"types": [*current, added]}, expect=200).json()["loanTypes"]
    assert saved == settings_of(admin)["loanTypes"]
    # Subcategories left out of a new category get the defaults; a form change is ignored.
    assert saved["types"][-1]["subcategories"]
    renamed = [{**current[0], "label": "Personal", "form": "business"}, current[1], saved["types"][-1]]
    saved = admin.put(f"{SETTINGS}/loanTypes", json={"types": renamed}, expect=200).json()["loanTypes"]
    assert saved["types"][0]["form"] == "personal"
    # An unused category can be removed.
    admin.put(f"{SETTINGS}/loanTypes", json={"types": current}, expect=200)


@pytest.mark.parametrize(
    "change, message",
    cases([
        (lambda t: [{**t[0], "key": "Personal"}, t[1]], "\"Personal\" can’t be a loan category key: use lower-case letters, numbers and dashes."),
        (lambda t: [t[0], t[0], t[1]], "The loan category \"personal\" is listed twice."),
        (lambda t: [{**t[0], "label": "P"}, t[1]], "Every loan category needs a name."),
        (lambda t: [*t, {"key": "agri", "label": "Agri", "form": "nonsense"}], "Choose the application form “Agri” uses."),
        (lambda t: [{**t[0], "subcategories": [{"key": "Bad Key", "label": "Bad"}]}, t[1]], "\"Bad Key\" can’t be a sub category key: use lower-case letters, numbers and dashes."),
        (lambda t: [{**t[0], "subcategories": [{"key": "asset", "label": "A1"}, {"key": "asset", "label": "A2"}]}, t[1]], "Personal loans: the sub category \"asset\" is listed twice."),
        (lambda t: [{**t[0], "subcategories": [{"key": "asset", "label": "A"}]}, t[1]], "Personal loans: every sub category needs a name."),
        (lambda t: [{**t[0], "subcategories": []}, t[1]], "Personal loans: keep at least one sub category."),
        (lambda t: [], "Keep at least one loan category."),
        (lambda t: [t[0]], "“Business loans” still has 8 products. Move them to another loan category first."),
        (lambda t: [{**t[0], "subcategories": [t[0]["subcategories"][0]]}, t[1]], "“Non-asset loans” still has 6 products. Move them to another sub category first."),
    ]),
)
def test_loan_types_invalid(signed_in, change, message):
    admin = signed_in("admin")
    current = settings_of(admin)["loanTypes"]["types"]
    r = admin.put(f"{SETTINGS}/loanTypes", json={"types": change(current)}, expect=400)
    assert r.json() == {"code": "invalid_input", "message": message}
