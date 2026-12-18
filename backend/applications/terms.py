"""Repayment schedules and totals (src/config/loanTerms.js)."""
import calendar
import datetime as dt
import math
import re

from staff.views.users import js_to_number
from core.json import OMIT
from core.security._js import js_string, js_truthy
from staff.inputs import js_slice

FREQUENCIES = {"monthly": 12, "fortnightly": 26, "weekly": 52, "quarterly": 4}
CALCULATIONS = {"flat": "a flat rate", "reducing": "a reducing balance"}
# A product lists the `frequencies` and `calculations` it allows only where an integration says so (integrations/categories.py).


def check_terms(input, product):
    from .eligibility import format_number
    from .products import obj
    source = obj(input)
    raw_charges = source.get("charges")
    charges = []
    for raw in raw_charges if isinstance(raw_charges, list) else []:
        charge = obj(raw)
        name = js_string(charge.get("name") if js_truthy(charge.get("name")) else "")
        name = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", name)
        name = js_slice(re.sub(r"\s+", " ", name).strip(), 60).strip()
        if name:
            charges.append({"name": name, "type": charge.get("type", OMIT), "value": js_to_number(charge.get("value")) if "value" in charge else math.nan})
    def number(key):
        return js_to_number(source[key]) if key in source else math.nan
    amount = number("amount")
    terms = {"amount": round2(amount), "tenure": number("tenure"), "frequency": source.get("frequency", OMIT), "annualRate": number("annualRate"), "interestType": source.get("interestType", OMIT), "calculation": source.get("calculation", OMIT), "effectiveDate": source.get("effectiveDate", OMIT), "charges": charges}
    errors = {}
    if not product["minAmount"] <= terms["amount"] <= product["maxAmount"]:
        errors["amount"] = f"Choose an amount between K{format_number(product['minAmount'])} and K{format_number(product['maxAmount'])}."
    if not math.isfinite(terms["tenure"]) or not terms["tenure"].is_integer() or not product["minTenure"] <= terms["tenure"] <= product["maxTenure"]:
        errors["tenure"] = f"Choose a whole number of months between {product['minTenure']} and {product['maxTenure']} months."
    if not .1 <= terms["annualRate"] <= 300:
        errors["annualRate"] = "Enter a rate between 0.1% and 300%."
    if not isinstance(terms["frequency"], str) or terms["frequency"] not in FREQUENCIES:
        errors["frequency"] = "Choose how often the loan is repaid."
    elif terms["frequency"] == "quarterly" and "tenure" not in errors and terms["tenure"] % 3:
        errors["frequency"] = "Quarterly repayments need a tenure in whole quarters (3, 6, 9… months)."
    elif terms["frequency"] not in product.get("frequencies", FREQUENCIES):
        errors["frequency"] = f"This product is repaid {' or '.join(product['frequencies'])}."
    if not isinstance(terms["calculation"], str) or terms["calculation"] not in CALCULATIONS:
        errors["calculation"] = "Choose how interest is calculated."
    elif terms["calculation"] not in product.get("calculations", CALCULATIONS):
        errors["calculation"] = f"Interest on this product is calculated as {' or '.join(CALCULATIONS[key] for key in product['calculations'])}."
    if terms["interestType"] not in ("fixed", "variable"):
        errors["interestType"] = "Choose an interest type."
    try:
        valid_date = isinstance(terms["effectiveDate"], str) and bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", terms["effectiveDate"])) and dt.date.fromisoformat(terms["effectiveDate"]).year >= 100
    except ValueError:
        valid_date = False
    if not valid_date:
        errors["effectiveDate"] = "Enter the date the loan takes effect."
    if len(charges) > 10:
        errors["charges"] = "Up to 10 charges."
    elif any(charge["type"] not in ("fixed", "percent") or not charge["value"] >= 0 for charge in charges):
        errors["charges"] = "Each charge needs a type and an amount of zero or more."
    elif "amount" not in errors and sum(charge_amount(charge, terms["amount"]) for charge in charges) >= terms["amount"]:
        errors["charges"] = "Charges can’t be the whole loan or more."
    return {"terms": terms, "errors": errors}


def terms_hold(application, product):
    saved = application.get("terms")
    return None if js_truthy(saved) and not check_terms(saved, product)["errors"] else "the loan terms"


def default_terms(product, application, today=None):
    from .lms_payload import lusaka_date
    tenure = js_to_number(application.get("tenure")) or product.get("defaultTenure") or product.get("minTenure") or 1
    percent = product.get("facilityFeeType") == "percent"
    def usual(key, value):
        return value if value in product.get(key, [value]) else product[key][0]
    return {"amount": js_to_number(application.get("amount")) or 0, "tenure": tenure, "frequency": usual("frequencies", "monthly"), "annualRate": math.floor(1e4 * product["interestRate"] * 100 * (12 if product.get("interestBasis") == "month" else 12 / tenure) + .5) / 1e4,
            "interestType": product.get("interestType") or "fixed", "calculation": usual("calculations", "flat"), "effectiveDate": today or lusaka_date(), "charges": [{"name": "Facility fee", "type": "percent" if percent else "fixed", "value": round2(product["facilityFee"] * 100) if percent else product["facilityFee"]}]}


def round2(value):
    return math.floor(value * 100 + 0.5) / 100 if math.isfinite(value) else value


def periods_for(tenure, frequency):
    return max(1, math.floor(js_to_number(tenure) * FREQUENCIES.get(frequency, 12) / 12 + 0.5))


def charge_amount(charge, amount):
    value = js_to_number(charge["value"]) if "value" in charge else math.nan
    return round2(js_to_number(amount) * value / 100 if charge.get("type") == "percent" else value)


def due_date(start, frequency, number):
    if frequency in ("monthly", "quarterly"):
        month_index = start.year * 12 + start.month - 1 + number * (3 if frequency == "quarterly" else 1)
        year, month = divmod(month_index, 12)
        month += 1
        return dt.date(year, month, min(start.day, calendar.monthrange(year, month)[1]))
    return start + dt.timedelta(days=number * (14 if frequency == "fortnightly" else 7))


def schedule_for(terms, start=None):
    periods = periods_for(terms["tenure"], terms["frequency"])
    date = dt.date.fromisoformat(start if start is not None else terms["effectiveDate"])
    if date.year < 100:
        raise ValueError("Invalid effective date")
    amount, tenure, annual_rate = (js_to_number(terms[key]) for key in ("amount", "tenure", "annualRate"))
    rate = annual_rate / 100 / FREQUENCIES[terms["frequency"]]
    flat = terms.get("calculation") != "reducing"
    total_interest = round2(amount * annual_rate * tenure / 1200)
    level = round2((amount + total_interest) / periods) if flat else round2(amount / periods if rate == 0 else amount * rate / (1 - (1 + rate) ** -periods))
    balance, interest_left, rows = amount, total_interest, []
    for index in range(periods):
        last = index == periods - 1
        interest = (interest_left if last else round2(total_interest / periods)) if flat else round2(balance * rate)
        principal = balance if last else round2(level - interest)
        interest_left = round2(interest_left - interest)
        balance = round2(balance - principal)
        rows.append({"number": index + 1, "due": due_date(date, terms["frequency"], index + 1).isoformat(), "instalment": round2(principal + interest), "principal": principal, "interest": interest, "balance": max(0, balance)})
    return rows


def summarize_terms(terms):
    rows = schedule_for(terms)
    interest = round2(sum(row["interest"] for row in rows))
    charges = round2(sum(charge_amount(charge, terms["amount"]) for charge in terms.get("charges", [])))
    return {"periods": len(rows), "instalment": rows[0]["instalment"], "totalInterest": interest, "totalCharges": charges,
            "totalRepayable": round2(terms["amount"] + interest), "netDisbursed": round2(terms["amount"] - charges), "firstDue": rows[0]["due"], "lastDue": rows[-1]["due"]}
