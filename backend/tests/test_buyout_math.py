"""The sums behind a buyout (applications/buyout_math.py), and the rules that set them (loan_policy.validate)."""
from decimal import Decimal

import pytest

from applications import loan_policy, loan_purposes
from applications.buyout_math import amount_and_tenure, assess, deductions_of, money, monthly_instalment, split_loan
from applications.eligibility import price_loan
from applications.products import build_products

PRODUCT = next(product for product in build_products({}) if product["id"] == "personal")  # 40% of income, 5% flat, K175 fee
NONE = {"provisionalTreatment": "none", "commitmentsFrom": "stated"}
BUREAU = {**NONE, "commitmentsFrom": "higher_of_stated_and_bureau"}


def loan(repayment, treatment="counted"):
    return {"id": "a", "label": "Zambezi Bank", "repayment": Decimal(str(repayment)), "treatment": treatment, "reason": ""}


def worked(*loans, stated=3000, bureau=None, income=25000, amount=65000, tenure=24, application=None, policy=NONE):
    return assess(application or {}, PRODUCT, income=income, stated=stated, bureau=bureau, loans=list(loans), amount=amount, tenure=tenure, policy=policy)


# --- the split -------------------------------------------------------------


def test_the_additional_funds_are_what_is_left_after_settlements_and_deductions():
    # The example in the brief: K100,000 - K65,000 = K35,000 before deductions.
    assert split_loan(100000, [Decimal("65000")], [])["additionalFunds"] == Decimal("35000.00")
    split = split_loan(100000, [Decimal("65000"), Decimal("4999.99")], [{"name": "Facility fee", "amount": Decimal("175.00")}, {"name": "Insurance", "amount": Decimal("1250.505").quantize(Decimal("0.01"))}])
    assert (split["settlements"], split["deductionsTotal"], split["complete"]) == (Decimal("69999.99"), Decimal("1425.50"), True)
    assert split["additionalFunds"] == Decimal("28574.51")


def test_a_split_with_an_unverified_loan_is_incomplete_and_a_shortfall_is_negative():
    assert split_loan(1000, [Decimal("400"), None], [])["complete"] is False
    assert split_loan(1000, [Decimal("1200")], [])["additionalFunds"] == Decimal("-200.00")


@pytest.mark.parametrize("value, expected", [(0.1 + 0.2, "0.30"), (2.675, "2.68"), ("1.005", "1.01"), (Decimal("33.335"), "33.34"), (1e6, "1000000.00"), ("12", "12.00")])
def test_money_is_decimal_to_the_ngwee_rounded_half_up(value, expected):
    assert str(money(value)) == expected


@pytest.mark.parametrize("value", [None, True, "", "ten", float("nan"), float("inf"), [], {}])
def test_what_isnt_an_amount_is_none_never_zero(value):
    assert money(value) is None


def test_deductions_are_the_charges_agreed_in_the_saved_terms_and_nothing_else():
    assert deductions_of({}, 50000) == []
    application = {"terms": {"charges": [{"name": "Facility fee", "type": "fixed", "value": 175}, {"name": "Insurance", "type": "percent", "value": 1.25}]}}
    assert deductions_of(application, 50000) == [{"name": "Facility fee", "amount": Decimal("175.00")}, {"name": "Insurance", "amount": Decimal("625.00")}]


def test_the_amount_lent_is_the_approved_one_then_the_terms_then_what_was_asked():
    application = {"amount": 60000, "tenure": 12}
    assert amount_and_tenure(application) == (60000, 12)
    assert amount_and_tenure({**application, "terms": {"amount": 65000, "tenure": 18}}) == (65000, 18)
    assert amount_and_tenure({**application, "terms": {"amount": 65000, "tenure": 18}, "approvedAmount": 64000, "approvedTenure": 24}) == (64000, 24)


# --- affordability ---------------------------------------------------------


def test_a_loan_being_settled_still_counts_until_its_settlement_is_confirmed():
    before = worked(loan(3000))
    assert before["commitments"] == {"stated": Decimal("3000.00"), "bureau": None, "counted": Decimal("3000.00"), "removed": Decimal("0.00"), "remaining": Decimal("3000.00")}
    after = worked(loan(3000, "settled"))
    assert (after["commitments"]["removed"], after["commitments"]["remaining"]) == (Decimal("3000.00"), Decimal("0.00"))
    assert (before["budget"], after["budget"]) == (Decimal("7000.00"), Decimal("10000.00"))  # 40% of K25,000, less what still counts


def test_only_the_commitment_being_settled_comes_off_and_only_once():
    result = worked(loan(3000, "settled"), loan(1200), stated=5000)
    assert (result["commitments"]["counted"], result["commitments"]["remaining"]) == (Decimal("5000.00"), Decimal("2000.00"))
    # One the applicant left out is counted before it is taken away, so it can't make their other commitments vanish.
    missed = worked(loan(3000, "settled"), stated=1000)
    assert (missed["commitments"]["counted"], missed["commitments"]["remaining"]) == (Decimal("3000.00"), Decimal("0.00"))
    assert worked(loan(3000), loan(1200), stated=1000)["commitments"]["remaining"] == Decimal("4200.00")


def test_the_bureaus_commitments_are_used_only_where_the_policy_says_and_never_added_to_the_stated_ones():
    assert worked(stated=3000, bureau=4500)["commitments"]["counted"] == Decimal("3000.00")
    assert worked(stated=3000, bureau=4500, policy=BUREAU)["commitments"]["counted"] == Decimal("4500.00")
    assert worked(stated=5000, bureau=4500, policy=BUREAU)["commitments"]["counted"] == Decimal("5000.00")


def test_the_products_own_rules_decide_and_settling_a_loan_can_be_what_makes_it_affordable():
    # 40% of K16,000 is K6,400. The K4,200 loan leaves K2,200 a month, and K65,000 over 24 months needs more.
    held, freed = (worked(loan(4200, treatment), stated=4200, income=16000) for treatment in ("counted", "settled"))
    assert held["passes"] is False and held["reason"]
    assert freed["passes"] is True and freed["reason"] is None
    assert held["repaymentShare"] == freed["repaymentShare"] == 0.4


def test_the_instalment_is_the_products_price_or_the_saved_terms():
    assert monthly_instalment({}, PRODUCT, 65000, 24) == money(price_loan(65000, 24, PRODUCT)["monthly"])
    terms = {"amount": 65000, "tenure": 24, "frequency": "weekly", "summary": {"instalment": 700}}
    assert monthly_instalment({"terms": terms}, PRODUCT, 65000, 24) == Decimal("3033.33")  # 52 a year, over 12 months
    assert monthly_instalment({"terms": terms}, PRODUCT, 60000, 24) == money(price_loan(60000, 24, PRODUCT)["monthly"])  # other figures than the saved ones


def test_saved_terms_dearer_than_the_product_are_held_to_the_same_budget():
    terms = {"amount": 65000, "tenure": 24, "frequency": "monthly", "summary": {"instalment": 7500}}
    result = worked(loan(3000), application={"terms": terms})
    assert result["passes"] is False and "K7,500" in result["reason"]
    assert worked(loan(3000, "settled"), application={"terms": terms})["passes"] is True


# --- the rules -------------------------------------------------------------


def test_nothing_is_open_until_it_is_switched_on():
    policy = loan_policy.over_defaults({})
    assert loan_purposes.purposes_for(PRODUCT, policy) == ["NORMAL_LOAN"]
    everything = loan_purposes.purposes_for(PRODUCT, {**policy, "enabled": True})
    assert everything == list(loan_purposes.LOAN_PURPOSES) and everything[0] == "NORMAL_LOAN" and len(everything) == 7


def test_a_purpose_can_be_closed_or_kept_to_some_products():
    policy = loan_policy.over_defaults({"enabled": True, "purposes": {"BUYOUT_WITH_TOPUP": {"enabled": False}, "INTERNAL_LOAN_BUYOUT": {"products": ["business"]}}})
    assert loan_purposes.purposes_for(PRODUCT, policy) == ["NORMAL_LOAN", "EXTERNAL_LOAN_BUYOUT", "NON_PERFORMING_ACCOUNT_CLEARANCE", "NON_PERFORMING_ACCOUNT_BUYOUT", "LOAN_CONSOLIDATION"]


@pytest.mark.django_db
@pytest.mark.parametrize("change, said", [
    ({"buyouts": {"maximumLoans": 0}}, "between 1 and 20"), ({"buyouts": {"quotationDays": 2.5}}, "whole number"), ({"buyouts": {"maximumTopUp": -1}}, "largest top-up"), ({"lms": {"balanceMethod": "https://elsewhere.test/x"}}, "starting with /"),
    ({"affordability": {"provisionalTreatment": "always"}}, "none or after_verification"), ({"affordability": {"commitmentsFrom": "guess"}}, "Where commitments come from"),
    ({"nonPerforming": {"treatment": {"written_off": "forgive"}}}, "Treatment"), ({"nonPerforming": {"products": {"nothing-like-it": {"written_off": "flag"}}}}, "loan products"), ({"clearanceLetters": {"fileTypes": ["application/x-msdownload"]}}, "choose from"),
    ({"clearanceLetters": {"maximumFileKb": 999999}}, "between 50 and"), ({"purposes": {"EXTERNAL_LOAN_BUYOUT": {"products": ["no-such-product"]}}}, "loan products")])
def test_a_rule_that_makes_no_sense_is_refused(change, said):
    with pytest.raises(ValueError, match=said):
        loan_policy.validate(change)


@pytest.mark.django_db
def test_the_rules_are_saved_whole_and_only_with_known_fields():
    saved = loan_policy.validate({"buyouts": {"maximumTopUp": "50000", "surprise": 1}, "clearanceLetters": {"validityDays": None}})
    assert saved["buyouts"]["maximumTopUp"] == 50000 and "surprise" not in saved["buyouts"]
    assert saved["clearanceLetters"]["validityDays"] is None and set(saved) == set(loan_policy.DEFAULTS)
    assert loan_policy.validate({"enabled": True})["enabled"] is False  # the rules never switch themselves on
