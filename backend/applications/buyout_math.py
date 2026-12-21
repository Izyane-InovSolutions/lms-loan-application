"""The sums behind a buyout: what the loan pays to whom, and what the applicant can afford once the loans it
settles are gone. Every preview, check and record uses these, so they can't disagree.

Money is Decimal to the ngwee, rounded half up. Pricing and affordability are the rules every loan already has
(eligibility.py, terms.py): only the commitments put into them differ."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from core.json import dumps
from core.security._js import js_truthy
from staff.db import execute
from .eligibility import affordability_error, eligibility_for, kwacha, price_loan
from .products import obj
from .terms import FREQUENCIES, charge_amount

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value):
    """An amount as Decimal to the ngwee, or None for nothing or for what isn't an amount."""
    if value is None or isinstance(value, bool):
        return None
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
        return amount.quantize(CENT, rounding=ROUND_HALF_UP) if amount.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def total(values):
    return sum((value for value in values if value is not None), ZERO)


def amount_and_tenure(application):
    """What is being lent: the approved terms once decided, else the saved ones, else what was asked for."""
    if application.get("approvedAmount") is not None:
        return application["approvedAmount"], application.get("approvedTenure") or application["tenure"]
    terms = obj(application.get("terms"))
    return (terms["amount"], terms["tenure"]) if terms.get("amount") else (application["amount"], application["tenure"])


def deductions_of(application, amount):
    """The charges taken from the loan before it is paid out, from its saved terms: fees, insurance and whatever
    else was agreed there. Without saved terms nothing is taken: the product's fee is then part of the repayments."""
    charges = obj(application.get("terms")).get("charges")
    return [{"name": charge["name"], "amount": money(charge_amount(charge, amount))} for charge in charges or []]


def split_loan(amount, settlements, deductions):
    """Where the money goes. `settlements` are verified amounts, or None for one nobody has verified yet, which
    leaves the split incomplete."""
    amount, settled, taken = money(amount), total(settlements), total(entry["amount"] for entry in deductions)
    return {"amount": amount, "settlements": settled, "deductions": deductions, "deductionsTotal": taken,
        "additionalFunds": amount - settled - taken, "complete": all(value is not None for value in settlements)}


def monthly_instalment(application, product, amount, tenure):
    """A month's repayment, from the saved terms where there are any, as the loan will be repaid."""
    terms = obj(application.get("terms"))
    summary = obj(terms.get("summary"))
    if js_truthy(summary.get("instalment")) and money(terms.get("amount")) == money(amount) and terms.get("tenure") == tenure:
        return money(Decimal(str(summary["instalment"])) * FREQUENCIES.get(terms.get("frequency"), 12) / 12)
    return money(price_loan(amount, tenure, product)["monthly"])


def same_split(one, other):
    """Whether two splits pay the same amounts. One may have been read back from JSON."""
    return all(money(one[key]) == money(other[key]) for key in ("amount", "settlements", "deductionsTotal", "additionalFunds"))


def assess(application, product, *, income, stated, bureau, loans, amount, tenure, policy):
    """Affordability with the loans being settled taken into account.

    Each of `loans` is {id, label, repayment, treatment, reason}, and the settlement where one is verified. Only `settled` (the payment is confirmed) and
    `provisional` (the policy allows it before that) come off the commitments. They come off once: a repayment
    the applicant left out of their commitments is added before it is taken away."""
    stated, bureau = money(stated) or ZERO, money(bureau)
    existing = max(stated, bureau) if bureau is not None and policy["commitmentsFrom"] == "higher_of_stated_and_bureau" else stated
    existing = max(existing, total(loan["repayment"] for loan in loans))
    removed = total(loan["repayment"] for loan in loans if loan["treatment"] != "counted")
    remaining = existing - removed
    figures = {"income": income, "commitments": float(remaining)}
    result, instalment = eligibility_for(product, figures), monthly_instalment(application, product, amount, tenure)
    reason = affordability_error(product, figures, amount, tenure)
    if js_truthy(obj(obj(application.get("terms")).get("summary")).get("instalment")) and result["status"] == "eligible":
        # The saved terms set the instalment, not the product's price.
        over = instalment > money(result["budget"])
        reason = f"The instalment is {kwacha(float(instalment))} a month, more than the {kwacha(result['budget'])} a month left after other commitments." if over else None
    return {"passes": reason is None, "reason": reason, "amount": money(amount), "tenure": tenure, "instalment": instalment, "income": money(income), "repaymentShare": product["eligibility"]["repaymentShare"],
        "budget": money(result.get("budget")), "commitments": {"stated": stated, "bureau": bureau, "counted": existing, "removed": removed, "remaining": remaining},
        "loans": loans, "policy": policy}


def record_assessment(application_id, stage, result, *, actor=None):
    execute("INSERT INTO affordability_assessments (application_id, stage, passes, result, assessed_by, assessed_by_name, created_at) VALUES (%s, %s, %s, %s::jsonb, %s, %s, clock_timestamp())",
        [application_id, stage, result["passes"], dumps(result), obj(actor).get("id"), obj(actor).get("name")])
