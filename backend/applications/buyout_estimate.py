"""A first look at a loan that settles others, while the application is being filled in (docs/loan-buyouts.md).

Nothing here is stored, approved or promised, and nothing is trusted later: the same sums are made again when the
application is submitted, and from verified figures before it is approved. The page shows these amounts and never
works one out itself."""
import math
from decimal import Decimal, ROUND_CEILING

from core.contract import documented
from core.http import body, fail
from core.settings_store import get_setting
from staff.inputs import text
from staff.views.users import js_to_number
from .buyout_math import ZERO, assess, deductions_of, money, split_loan, total
from .eligibility import amount_of, kwacha, price_loan
from .lms import LmsError
from .loan_policy import get_policy
from .loan_purposes import CLEARANCE, NORMAL, SETTLES, allows_top_up, purposes_for
from .obligations import split_problem
from .own_loans import lms_figures, loans_of_request
from .products import build_products, obj
from .terms import default_terms


def least_amount(product, settlements):
    """The smallest loan that covers these settlements and the product's own charge, in whole kwacha."""
    fee = Decimal(str(product["facilityFee"] or 0))
    needed = settlements / (1 - fee) if product.get("facilityFeeType") == "percent" and fee < 1 else settlements + (fee if product.get("facilityFeeType") != "percent" else 0)
    return float(needed.to_integral_value(rounding=ROUND_CEILING))


def figure(entry, key):
    amount = money(amount_of(entry.get(key)))
    return amount if amount is not None and 0 <= amount <= 1_000_000_000 else None


def read_entries(request, entries, kinds, policy):
    """What was filled in so far. A loan of ours is found by whoever is asking, and its settlement comes from the LMS."""
    own, read = None, []
    for entry in map(obj, entries[:policy["buyouts"]["maximumLoans"]]):
        kind = entry.get("kind") or (kinds[0] if len(kinds) == 1 else None)
        if kind not in kinds:
            continue
        if kind != "internal":
            read.append({"label": text(entry.get("institution"), 160) or "The other institution", "settlement": figure(entry, "settlementAmount"), "repayment": figure(entry, "monthlyRepayment")})
            continue
        own = loans_of_request(request, policy) if own is None else own
        loan = next((loan for loan in own if loan["id"] == entry.get("loanId")), None)
        if not loan:
            continue
        try:
            figures = obj(lms_figures(loan["lmsReference"], policy, loan["borrower"]))
        except (LmsError, OSError):
            figures = {}
        read.append({"label": f"Our own loan ({loan['reference']})", "settlement": figures.get("settlement"), "repayment": figures.get("repayment") or loan["monthlyRepayment"]})
    return read


@documented("POST", "/api/v1/loan-purposes/estimate")
def estimate(request):
    value, policy = body(request), get_policy()
    product = next((product for product in build_products(get_setting("products")) if product["id"] == text(value.get("productId"), 40) and product["enabled"]), None)
    purpose, amount, tenure = value.get("purpose"), js_to_number(value.get("amount")), js_to_number(value.get("tenure"))
    if not product or purpose == NORMAL or purpose not in purposes_for(product, policy):
        fail(400, "That loan purpose isn’t available for this loan.", "purpose_unavailable")
    if not math.isfinite(amount) or not product["minAmount"] <= amount <= product["maxAmount"]:
        fail(400, f"Choose an amount between {kwacha(product['minAmount'])} and {kwacha(product['maxAmount'])}.", "invalid_amount")
    if not math.isfinite(tenure) or not float(tenure).is_integer() or not product["minTenure"] <= tenure <= product["maxTenure"]:
        fail(400, f"Choose a tenure between {product['minTenure']} and {product['maxTenure']} months.", "invalid_tenure")
    entries = value.get("loans") if isinstance(value.get("loans"), list) and purpose != CLEARANCE else []
    loans = read_entries(request, entries, SETTLES.get(purpose, ()), policy)
    charged = {"terms": {"charges": default_terms(product, {"amount": amount, "tenure": tenure})["charges"]}}
    split = split_loan(amount, [loan["settlement"] for loan in loans], deductions_of(charged, amount))
    problem = split_problem(purpose, split, policy) if loans and split["complete"] else None
    income, stated = amount_of(value.get("income")), amount_of(value.get("commitments"))

    def afford(treatment):
        rows = [{"id": None, "label": loan["label"], "repayment": loan["repayment"] or ZERO, "treatment": treatment, "reason": None} for loan in loans]
        found = assess({}, product, income=income, stated=stated, bureau=None, loans=rows, amount=amount, tenure=int(tenure), policy=policy["affordability"])
        return {"passes": found["passes"], "reason": found["reason"], "commitments": found["commitments"]["remaining"], "budget": found["budget"]}

    current, projected = afford("counted"), afford("provisional")
    settled = total(loan["settlement"] for loan in loans)
    return {"amount": split["amount"], "tenure": int(tenure), "instalment": money(price_loan(amount, int(tenure), product)["monthly"]), "loans": loans, "settlements": settled, "charges": split["deductions"], "chargesTotal": split["deductionsTotal"],
        "netPayable": split["additionalFunds"], "complete": bool(loans) and split["complete"], "topUpAllowed": allows_top_up(purpose, policy), "smallestAmount": max(least_amount(product, settled), product["minAmount"]) if settled else None,
        "problem": {"code": problem[0], "message": problem[1]} if problem else None, "affordability": {"current": current, "projected": projected, "applied": "projected" if policy["affordability"]["provisionalTreatment"] == "after_verification" else "current"}}


ROUTES = [("POST", "/loan-purposes/estimate", estimate)]
