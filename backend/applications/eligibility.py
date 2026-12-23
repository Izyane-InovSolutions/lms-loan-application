"""Applicant figures, pricing and affordability (src/config/eligibility.js).

Negative monetary text is refused under owner-approved fix #12.
"""
from decimal import Decimal, ROUND_HALF_UP
import math
import re

from core.security._js import js_string, js_truthy
from staff.views.users import js_to_number
from .products import obj

INCOME_LABELS = {"personal": "net pay", "business": "monthly revenue"}


def round2(value):
    return math.floor(value * 100 + .5) / 100 if math.isfinite(value) else value


def format_number(value):
    number = js_to_number(value)
    if not math.isfinite(number):
        return "NaN" if math.isnan(number) else "∞" if number > 0 else "-∞"
    # Intl's default en locale: grouping and at most three fractional digits,
    # ties away from zero. Decimal from the shortest number string avoids bankers' rounding.
    rounded = Decimal(str(number)).quantize(Decimal(".001"), rounding=ROUND_HALF_UP)
    return format(rounded, ",f").rstrip("0").rstrip(".") if rounded % 1 else format(rounded, ",.0f")


def kwacha(value):
    return "K" + format_number(value)


def price_loan(amount, tenure, pricing):
    principal, number = js_to_number(amount), js_to_number(tenure)
    principal = principal if js_truthy(principal) else 0
    months = max(1, number if js_truthy(number) else 1)
    interest = principal * pricing["interestRate"] * (months if pricing.get("interestBasis") == "month" else 1)
    fee = principal * pricing["facilityFee"] if pricing.get("facilityFeeType") == "percent" else pricing["facilityFee"]
    total = principal + interest + fee
    return {"interest": round2(interest), "fee": round2(fee), "total": round2(total), "monthly": round2(total / months)}


def amount_of(value):
    raw = js_string("" if value is None else value)
    if re.search(r"[-−]", raw):
        return None
    number = js_to_number(re.sub(r"[^0-9.]", "", raw))
    return number if math.isfinite(number) and number >= 0 else None


def read_figures(figures):
    figures = obj(figures)
    income = amount_of(figures.get("income"))
    return {"income": income, "commitments": amount_of(figures.get("commitments")) or 0} if income else None


def monthly_budget(product, figures):
    share = figures["income"] * product["eligibility"]["repaymentShare"]
    left = product["eligibility"].get("minimumDisposableIncome")  # only where an integration supplies an affordability rule
    return math.floor((share if left is None else min(share, figures["income"] - left)) - figures["commitments"])


def largest_affordable(product, budget, tenure=None):
    if budget <= 0:
        return 0
    months = max(1, js_to_number(product["maxTenure"] if tenure is None else tenure) or 1)
    times = months if product.get("interestBasis") == "month" else 1
    percentage = product.get("facilityFeeType") == "percent"
    fixed, share = (0, js_to_number(product.get("facilityFee")) or 0) if percentage else (js_to_number(product.get("facilityFee")) or 0, 0)
    amount = (budget * months - fixed) / (1 + product["interestRate"] * times + share)
    return max(0, min(product["maxAmount"], math.floor(amount / 100) * 100))


def eligibility_for(product, raw_figures):
    figures = read_figures(raw_figures)
    if figures is None:
        return {"status": "unknown"}
    words = INCOME_LABELS[product["form"]]
    minimum = product["eligibility"].get("minIncome", 0)
    budget = monthly_budget(product, figures)
    maximum = largest_affordable(product, budget)
    result = {"status": "ineligible", "budget": budget, "maxAmount": maximum}
    if minimum and figures["income"] < minimum:
        return {**result, "reason": f"Needs {words} of at least {kwacha(minimum)} a month."}
    if budget <= 0:
        return {**result, "maxAmount": 0, "reason": f"Your existing repayments already use what this loan allows of your {words}."}
    if maximum < product["minAmount"]:
        return {**result, "reason": f"Your budget of {kwacha(budget)} a month covers up to {kwacha(maximum)}; the smallest loan is {kwacha(product['minAmount'])}."}
    return {**result, "status": "eligible"}


def affordability_error(product, raw_figures, amount, tenure):
    result = eligibility_for(product, raw_figures)
    if result["status"] == "unknown":
        return f"Enter your {INCOME_LABELS[product['form']]} so we can check what you qualify for."
    if result["status"] == "ineligible":
        return result["reason"]
    monthly = price_loan(amount, tenure, product)["monthly"]
    if monthly > result["budget"]:
        maximum = largest_affordable(product, result["budget"], tenure)
        suggestion = f"Borrow up to {kwacha(maximum)}, or choose a longer tenure." if maximum >= product["minAmount"] else "Choose a longer tenure."
        return f"At {kwacha(amount)} over {js_string(tenure)} months the instalment is {kwacha(math.ceil(monthly))}, more than your budget of {kwacha(result['budget'])} a month. {suggestion}"
    return None


def compare_income(stated, found):
    typed, read = amount_of(stated), amount_of(found)
    return {"stated": typed, "found": read, "differs": abs(typed - read) / read > .05} if typed and read else None


def product_tags(product):
    collateral = obj(product.get("collateral"))
    secured = "Secured" if collateral.get("requirement") == "required" else f"Secured from {kwacha(collateral.get('requiredFrom'))}" if collateral.get("requirement") == "amount" else "Unsecured"
    term = "Short-term" if product["maxTenure"] <= 12 else "Medium-term" if product["maxTenure"] <= 60 else "Long-term"
    return [secured, term, "Variable rate" if product.get("interestType") == "variable" else "Fixed rate"]
