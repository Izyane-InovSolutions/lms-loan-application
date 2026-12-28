"""The parts of the integrations that need no other system, and the two rules an integration can put on a product
(applications/terms.py and applications/eligibility.py), on their own."""
import math
from decimal import Decimal

import pytest

from applications import eligibility, terms
from applications.products import build_products
from integrations.categories import CATEGORIES, Invalid
from integrations.mapping import MISSING, TRANSFORMS, normalise, parse_path, read_path, translate
from integrations.providers.soap_xml import as_value, parse

BASE = {"amount": 5000, "tenure": 6, "annualRate": 48, "interestType": "fixed", "frequency": "monthly", "calculation": "flat", "effectiveDate": "2026-12-07", "charges": []}


def personal(**changes):
    return {**next(entry for entry in build_products() if entry["id"] == "personal"), **changes}


def as_decimal(value):
    return Decimal(str(value))


# --- what an integration says a product allows --------------------------------------


def test_a_product_without_a_list_of_its_own_allows_what_it_always_did():
    product = personal()
    assert "frequencies" not in product and "calculations" not in product
    for frequency in terms.FREQUENCIES:
        tenure = 6 if frequency == "quarterly" else 5
        assert "frequency" not in terms.check_terms({**BASE, "tenure": tenure, "frequency": frequency}, product)["errors"]
    for calculation in terms.CALCULATIONS:
        assert "calculation" not in terms.check_terms({**BASE, "calculation": calculation}, product)["errors"]


def test_a_product_that_lists_what_it_allows_refuses_anything_else():
    product = personal(frequencies=["monthly", "quarterly"], calculations=["reducing"])
    errors = terms.check_terms({**BASE, "frequency": "weekly"}, product)["errors"]
    assert errors["frequency"] == "This product is repaid monthly or quarterly." and errors["calculation"] == "Interest on this product is calculated as a reducing balance."
    assert terms.check_terms({**BASE, "calculation": "reducing"}, product)["errors"] == {}
    # What it can never be is still refused for that reason first.
    assert terms.check_terms({**BASE, "frequency": "daily", "calculation": None}, product)["errors"] == {"frequency": "Choose how often the loan is repaid.", "calculation": "Choose how interest is calculated."}


def test_the_terms_offered_first_are_ones_the_product_allows():
    application = {"amount": 5000, "tenure": 6}
    assert {key: terms.default_terms(personal(), application, "2026-12-07")[key] for key in ("frequency", "calculation")} == {"frequency": "monthly", "calculation": "flat"}
    offered = terms.default_terms(personal(frequencies=["weekly"], calculations=["reducing", "flat"]), application, "2026-12-07")
    assert (offered["frequency"], offered["calculation"]) == ("weekly", "flat")


def test_the_monthly_budget_leaves_what_the_affordability_rule_says():
    figures = {"income": 10000, "commitments": 1000}
    product = personal()
    share = product["eligibility"]["repaymentShare"]
    assert eligibility.monthly_budget(product, figures) == math.floor(10000 * share - 1000)  # without the rule: unchanged
    strict = personal(eligibility={**product["eligibility"], "repaymentShare": 0.5, "minimumDisposableIncome": 7000})
    assert eligibility.monthly_budget(strict, figures) == 10000 - 7000 - 1000  # it would leave too little otherwise
    loose = personal(eligibility={**product["eligibility"], "repaymentShare": 0.5, "minimumDisposableIncome": 1000})
    assert eligibility.monthly_budget(loose, figures) == 5000 - 1000  # the share is the smaller


# --- reading their records -----------------------------------------------------------


@pytest.mark.parametrize(("path", "expected"), [
    ("pricing.rate", "2.5"), ("charges[code=FAC].value", 3), ("charges[1].code", "FAC"), ("months[0]", 1), ("months[5]", MISSING), ("pricing.none", MISSING), ("charges[code=NONE].value", MISSING), ("title.inside", MISSING)])
def test_a_path_only_reads(path, expected):
    record = {"title": "Salary Advance", "pricing": {"rate": "2.5"}, "charges": [{"code": "INS", "value": 1}, {"code": "FAC", "value": 3}], "months": [1, 24]}
    assert read_path(record, path) == expected


@pytest.mark.parametrize("path", ["", "a..b", "a[", "a[b]", "a[=x]", "a[12345]", "a" * 301])
def test_anything_else_isnt_a_path(path):
    with pytest.raises(ValueError):
        parse_path(path)


def test_what_looks_like_code_in_a_path_is_only_a_name():
    assert read_path({"__import__('os')": 1, "a": [{"x": "y=z", "v": 2}]}, "__import__('os')") == 1
    assert read_path({"a": [{"x": "y=z", "v": 2}]}, "a[x=y=z].v") == 2


@pytest.mark.parametrize(("name", "value", "expected"), [
    ("percent_to_fraction", "18", "0.18"), ("percent_to_fraction", "2.5", "0.025"), ("basis_points_to_fraction", 1800, "0.18"), ("annual_percent_to_monthly_fraction", "10", "0.00833333"),
    ("annual_fraction_to_monthly_fraction", "0.24", "0.02"), ("minor_units", "500000", "5000"), ("thousands", "5", "5000"), ("years_to_months", "2", "24"), ("days_to_months", "90", "3"), ("number", "1,234,567.50", "1234567.50"),
    ("number", "1,5", None), ("yes_no", "Y", True), ("yes_no", "no", False), ("upper", "zmw", "ZMW"), ("list", "M, W;Q", ["M", "W", "Q"])])
def test_each_transform_does_one_thing_exactly(name, value, expected):
    convert = TRANSFORMS[name][1]
    if expected is None:
        with pytest.raises((Invalid, ArithmeticError, ValueError)):
            convert(value)
        return
    found = convert(value)
    assert found == expected if isinstance(expected, (bool, list, str)) and not isinstance(found, Decimal) else as_decimal(found) == Decimal(expected)


@pytest.mark.parametrize(("name", "value"), [("years_to_months", "1.05"), ("days_to_months", "45"), ("minor_units", "100.5"), ("yes_no", "maybe"), ("text", {"a": 1})])
def test_a_transform_doesnt_guess(name, value):
    with pytest.raises(Invalid):
        TRANSFORMS[name][1](value)


def test_their_words_are_translated_only_when_the_mapping_lists_them():
    assert translate(["M", "Q"], {"M": "monthly", "Q": "quarterly"}) == ["monthly", "quarterly"]
    with pytest.raises(Invalid, match="doesn’t list"):
        translate("W", {"M": "monthly"})


def test_a_record_that_cant_be_used_says_why_field_by_field():
    category, mapping = CATEGORIES["interest_rates"], {"record": {"id": "id", "status": "state", "discontinued": ["CLOSED"]}, "fields": [{"target": "interestRate", "source": "rate", "transform": "percent_to_fraction"}, {"target": "interestBasis", "constant": "month"}]}
    good = normalise(category, mapping, {"id": 7, "state": "ACTIVE", "rate": "2.5"})
    assert (good.external_id, good.errors, as_decimal(good.values["interestRate"])) == ("7", {}, Decimal("0.025"))
    bad = normalise(category, mapping, {"state": "ACTIVE", "rate": "lots"})
    assert set(bad.errors) == {"id", "interestRate"}
    gone = normalise(category, mapping, {"id": 7, "state": "closed", "rate": "2.5"})
    assert gone.discontinued and gone.errors == {}
    assert normalise(category, mapping, {"id": 7, "state": "ACTIVE", "rate": "2.5"}).checksum == good.checksum != normalise(category, mapping, {"id": 7, "state": "ACTIVE", "rate": "2.6"}).checksum


def test_xml_is_read_as_a_mapping_sees_it():
    root = parse(b'<r xmlns:p="urn:x" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><p:item code="A">1</p:item><p:item>2</p:item><p:none xsi:nil="true"/><p:empty/></r>')
    assert as_value(root) == {"item": [{"@code": "A", "#text": "1"}, "2"], "none": None, "empty": ""}
