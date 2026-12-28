"""The kinds of configuration that can come from another system, and our own names for what each one says.

This is the LOS's side of every mapping. A category belongs to a product, a collateral type or the institution as a
whole, and lists its fields with their types and limits. `path` is where the value goes in the product (or collateral
type) the rest of the LOS reads. `effect` says what the LOS does with a category today:

- `applied`: products, prices and checks follow it;
- `proposed`: it is filed as a draft of the loan buyout rules, which keep their own second approval;
- `recorded`: it is kept, shown and stored with each application, but no calculation uses it. The LOS has no
  penalty, insurance, grace period or restructuring calculation, and this doesn't pretend otherwise.

Amounts and rates are decimals, stored as text: nothing here goes through binary floating point until a product is
handed to the pricing code, which is Node's and uses it. A rate is a fraction (0.18 is 18%)."""
import datetime as dt
import re
from dataclasses import dataclass, field as dataclass_field
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone

PRODUCT, COLLATERAL, INSTITUTION = "product", "collateral", "institution"
DEFAULT_KEY = "default"  # the one internal key of a category about the institution
NUMBER = re.compile(r"[+-]?[0-9]{1,15}(\.[0-9]{1,12})?")
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class Invalid(ValueError):
    """A value that can't be used, with the reason in words for a person."""


@dataclass(frozen=True)
class Field:
    name: str
    type: str  # text, long_text, boolean, integer, amount, rate, choice, choices, texts
    label: str
    required: bool = False
    path: tuple = ()
    low: str | None = None
    high: str | None = None
    choices: tuple = ()
    longest: int = 120

    def described(self):
        return {"name": self.name, "type": self.type, "label": self.label, "required": self.required, "minimum": self.low, "maximum": self.high, "choices": list(self.choices)}


@dataclass(frozen=True)
class Category:
    key: str
    label: str
    scope: str
    effect: str
    fields: tuple
    home: str | None = None  # the setting that holds it while the LOS is its source
    check: object = None
    by_name: dict = dataclass_field(init=False, repr=False, compare=False, default=None)

    def __post_init__(self):
        object.__setattr__(self, "by_name", {entry.name: entry for entry in self.fields})

    def described(self):
        return {"key": self.key, "label": self.label, "appliesTo": self.scope, "effect": self.effect, "managedIn": self.home or "integrations", "fields": [entry.described() for entry in self.fields]}


# ---------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------


def decimal_of(value):
    """Exactly the number that was sent, or Invalid. A JSON float is read by its shortest text, never its binary value."""
    number = None
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        number = Decimal(str(value))
    elif isinstance(value, str) and NUMBER.fullmatch(value.strip()):
        number = Decimal(value.strip())
    if number is None or not number.is_finite() or abs(number) >= 10**15:
        raise Invalid("isn’t a number")
    return number


def plain(number):
    """A decimal as text without an exponent or trailing zeros: 5000, 0.18."""
    written = format(number.normalize(), "f")
    return "0" if written == "-0" else written


def within(entry, number):
    if entry.low is not None and number < Decimal(entry.low):
        raise Invalid(f"must be at least {entry.low}")
    if entry.high is not None and number > Decimal(entry.high):
        raise Invalid(f"must be at most {entry.high}")
    return number


def words(value, longest, *, lines=False):
    if isinstance(value, (dict, list, bool)) or value is None:
        raise Invalid("isn’t text")
    written = CONTROL.sub(" ", str(value)).strip()
    if not lines:
        written = re.sub(r"\s+", " ", written)
    if len(written) > longest:
        raise Invalid(f"is longer than {longest} characters")
    return written


def several(entry, value):
    if not isinstance(value, list) or not 0 < len(value) <= 50:
        raise Invalid("isn’t a list of 1 to 50 values")
    if entry.type == "texts":
        return list(dict.fromkeys(words(item, entry.longest) for item in value))
    wrong = next((item for item in value if not isinstance(item, str) or item not in entry.choices), None)
    if wrong is not None:
        raise Invalid(f"has “{str(wrong)[:40]}”, which isn’t one of: {', '.join(entry.choices)}")
    return [choice for choice in entry.choices if choice in value]


def clean_value(entry, value):
    """`value` in the form it is stored in, or Invalid. Nothing is rounded or cut to fit."""
    if entry.type in ("text", "long_text"):
        return words(value, entry.longest, lines=entry.type == "long_text")
    if entry.type == "boolean":
        if not isinstance(value, bool):
            raise Invalid("isn’t true or false")
        return value
    if entry.type == "choice":
        if not isinstance(value, str) or value not in entry.choices:
            raise Invalid(f"isn’t one of: {', '.join(entry.choices)}")
        return value
    if entry.type in ("choices", "texts"):
        return several(entry, value)
    number = decimal_of(value)
    if entry.type == "integer":
        if number != number.to_integral_value():
            raise Invalid("isn’t a whole number")
        return int(within(entry, number))
    places = 2 if entry.type == "amount" else 8
    if number != round(number, places):
        raise Invalid(f"has more than {places} decimal places")
    return plain(within(entry, number))


def clean(category, values):
    """(the values to store, {field: what is wrong}). An optional field that wasn't sent is left out."""
    kept, errors = {}, {name: "isn’t a field of this category" for name in values if name not in category.by_name}
    for entry in category.fields:
        value = values.get(entry.name)
        if value is None or isinstance(value, str) and not value.strip():
            if entry.required:
                errors[entry.name] = "is missing"
            continue
        try:
            kept[entry.name] = clean_value(entry, value)
        except Invalid as error:
            errors[entry.name] = str(error)
        except InvalidOperation:
            errors[entry.name] = "isn’t a number"
    if not errors and category.check:
        errors.update(category.check(kept))
    return kept, errors


def number_of(written):
    """What the pricing code reads: a whole number when it is one."""
    number = Decimal(str(written))
    return int(number) if number == number.to_integral_value() else float(number)


def parse_moment(value):
    """An aware time from ISO text (a date is the start of that day in the institution's time zone)."""
    try:
        found = value if isinstance(value, dt.datetime) else dt.datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    except ValueError:
        raise Invalid("isn’t a date") from None
    if not 1900 <= found.year <= 9000:
        raise Invalid("isn’t a date")
    return timezone.make_aware(found) if timezone.is_naive(found) else found


def our_currency():
    return settings.LOS_CURRENCY


# ---------------------------------------------------------------------------
# Checks between the fields of one category
# ---------------------------------------------------------------------------


def amounts(values):
    low, high = Decimal(values["minAmount"]), Decimal(values["maxAmount"])
    if low > high:
        return {"minAmount": "is above the maximum"}
    return {"exampleAmount": "is outside the amount range"} if "exampleAmount" in values and not low <= Decimal(values["exampleAmount"]) <= high else {}


def tenures(values):
    if values["minTenure"] > values["maxTenure"]:
        return {"minTenure": "is above the longest"}
    return {"defaultTenure": "is outside the tenure range"} if "defaultTenure" in values and not values["minTenure"] <= values["defaultTenure"] <= values["maxTenure"] else {}


def share_of(kind, amount):
    def check(values):
        return {amount: "is a share, so it can’t be above 1 (0.02 is 2%)"} if values[kind] == "percent" and Decimal(values[amount]) > 1 else {}
    return check


def collateral_from(values):
    return {"requiredFrom": "is missing: collateral is required from an amount"} if values["collateralRequirement"] == "amount" and "requiredFrom" not in values else {}


def currency_code(values):
    return {} if re.fullmatch(r"[A-Z]{3}", values["currency"]) else {"currency": "isn’t a three-letter currency code"}


# ---------------------------------------------------------------------------
# The categories
# ---------------------------------------------------------------------------


def described(longest=600):
    return Field("description", "long_text", "Description", longest=longest)


BILLION = "1000000000"
BASES = ("fixed", "percent")
NEEDS = ("none", "optional", "required")
CATEGORIES = {entry.key: entry for entry in (
    Category("loan_products", "Loan products", PRODUCT, "applied", (
        Field("name", "text", "Name", True, ("name",), longest=80),
        Field("form", "choice", "Application form", True, choices=("personal", "business")),
        Field("tagline", "text", "Tagline", path=("tagline",)),
        Field("description", "long_text", "Description", path=("description",), longest=600),
        Field("available", "boolean", "Open to new applications")), "products"),
    Category("interest_rates", "Interest rates", PRODUCT, "applied", (
        Field("interestRate", "rate", "Interest rate", True, ("interestRate",), "0", "1"),
        Field("interestBasis", "choice", "What the rate is charged on: the whole loan, or each month", True, ("interestBasis",), choices=("loan", "month")),
        Field("interestType", "choice", "Fixed or variable", path=("interestType",), choices=("fixed", "variable"))), "products"),
    Category("interest_methods", "Interest calculation methods", PRODUCT, "applied", (
        Field("calculations", "choices", "Methods allowed", True, ("calculations",), choices=("flat", "reducing")),)),
    Category("amount_limits", "Minimum and maximum amounts", PRODUCT, "applied", (
        Field("minAmount", "amount", "Minimum amount", True, ("minAmount",), "1", BILLION),
        Field("maxAmount", "amount", "Maximum amount", True, ("maxAmount",), "1", BILLION),
        Field("exampleAmount", "amount", "Example amount", path=("exampleAmount",), low="1", high=BILLION)), "products", amounts),
    Category("tenures", "Minimum and maximum tenures", PRODUCT, "applied", (
        Field("minTenure", "integer", "Shortest tenure, in months", True, ("minTenure",), "1", "360"),
        Field("maxTenure", "integer", "Longest tenure, in months", True, ("maxTenure",), "1", "360"),
        Field("defaultTenure", "integer", "Default tenure, in months", path=("defaultTenure",), low="1", high="360")), "products", tenures),
    Category("repayment_frequencies", "Repayment frequencies", PRODUCT, "applied", (
        Field("frequencies", "choices", "Frequencies allowed", True, ("frequencies",), choices=("monthly", "fortnightly", "weekly", "quarterly")),)),
    Category("fees", "Fees and charges", PRODUCT, "applied", (
        Field("facilityFee", "rate", "Facility fee", True, ("facilityFee",), "0", BILLION),
        Field("facilityFeeType", "choice", "How it is charged", True, ("facilityFeeType",), choices=BASES)), "products", share_of("facilityFeeType", "facilityFee")),
    Category("penalties", "Penalties", PRODUCT, "recorded", (
        Field("lateFee", "rate", "Late payment charge", True, low="0", high=BILLION),
        Field("lateFeeType", "choice", "How it is charged", True, choices=BASES),
        Field("afterDays", "integer", "Days late before it applies", low="0", high="365"), described()), check=share_of("lateFeeType", "lateFee")),
    Category("grace_periods", "Grace periods", PRODUCT, "recorded", (
        Field("graceMonths", "integer", "Months before the first repayment", True, low="0", high="60"),
        Field("interestAccrues", "boolean", "Interest is charged meanwhile"), described())),
    Category("eligibility_criteria", "Product eligibility criteria", PRODUCT, "applied", (
        Field("minIncome", "amount", "Minimum monthly income", True, ("eligibility", "minIncome"), "0", BILLION),), "products"),
    Category("affordability_rules", "Affordability rules", PRODUCT, "applied", (
        Field("minimumDisposableIncome", "amount", "Least income left after every repayment", True, ("eligibility", "minimumDisposableIncome"), low="0", high=BILLION),)),
    Category("debt_service_ratios", "Debt service ratios", PRODUCT, "applied", (
        Field("repaymentShare", "rate", "Share of income that can go to repayments", True, ("eligibility", "repaymentShare"), "0.05", "1"),), "products"),
    Category("repayment_methods", "Repayment methods", PRODUCT, "recorded", (Field("methods", "texts", "Ways to repay", True, longest=80), described())),
    Category("insurance_requirements", "Insurance requirements", PRODUCT, "recorded", (
        Field("required", "boolean", "Insurance is required", True), Field("kind", "text", "Kind of insurance"),
        Field("premium", "rate", "Premium, as a share of the loan", low="0", high="1"), described())),
    Category("currencies", "Currency configurations", PRODUCT, "applied", (Field("currency", "text", "Currency code", True, longest=3),), check=currency_code),
    Category("product_requirements", "Product-specific requirements", PRODUCT, "applied", (
        Field("collateralRequirement", "choice", "Collateral", True, ("collateral", "requirement"), choices=(*NEEDS, "amount")),
        Field("requiredFrom", "amount", "Amount collateral is required from", path=("collateral", "requiredFrom"), low="1", high=BILLION),
        Field("mustCover", "boolean", "Collateral must cover the loan", path=("collateral", "mustCover")),
        Field("guarantorRequirement", "choice", "Guarantors", path=("guarantors", "requirement"), choices=NEEDS)), "products", collateral_from),
    Category("terms_and_conditions", "Terms and conditions", PRODUCT, "recorded", (
        Field("title", "text", "Title", True, longest=160), Field("version", "text", "Version", True, longest=40), Field("body", "long_text", "Text", True, longest=100000))),
    Category("collateral_types", "Collateral types", COLLATERAL, "applied", (
        Field("label", "text", "Name", True, ("label",), longest=60), Field("available", "boolean", "Can be pledged on new applications")), "collateral"),
    Category("collateral_valuation_rules", "Collateral valuation rules", COLLATERAL, "recorded", (
        Field("description", "long_text", "Rule", True, longest=2000), Field("methods", "texts", "Valuation methods accepted", longest=80),
        Field("validForMonths", "integer", "Months a valuation is good for", low="1", high="120"))),
    Category("haircuts", "Haircut percentages", COLLATERAL, "applied", (Field("haircut", "rate", "Haircut", True, ("haircut",), "0", "0.99"),), "collateral"),
    Category("ltv_ratios", "Loan-to-value ratios", COLLATERAL, "applied", (Field("ltv", "rate", "Loan-to-value ratio", True, ("ltv",), "0.01", "1"),), "collateral"),
    Category("loan_buyout_rules", "Loan buyout rules", INSTITUTION, "proposed", (
        Field("maximumLoans", "integer", "Most loans one application settles", True, ("buyouts", "maximumLoans"), "1", "20"),
        Field("maximumInternalLoans", "integer", "Most loans of our own", path=("buyouts", "maximumInternalLoans"), low="1", high="20"),
        Field("maximumExternalLoans", "integer", "Most loans at other institutions", path=("buyouts", "maximumExternalLoans"), low="1", high="20"),
        Field("quotationDays", "integer", "Days a quotation is good for", path=("buyouts", "quotationDays"), low="1", high="180"),
        Field("verificationDays", "integer", "Days verified figures are good for", path=("buyouts", "verificationDays"), low="1", high="365"),
        Field("surplusAllowance", "amount", "Amount a buyout may leave over", path=("buyouts", "surplusAllowance"), low="0", high="10000"),
        Field("maximumTopUp", "amount", "Largest top-up", path=("buyouts", "maximumTopUp"), low="1", high=BILLION),
        Field("maximumTopUpShare", "integer", "Largest top-up, as a percentage of the loan", path=("buyouts", "maximumTopUpShare"), low="1", high="100")), "loanPurposes"),
    Category("consolidation_rules", "Consolidation rules", INSTITUTION, "proposed", (
        Field("minimumLoans", "integer", "Fewest loans a consolidation settles", True, ("consolidation", "minimumLoans"), "2", "20"),
        Field("allowTopUp", "boolean", "A consolidation can pay out more", path=("consolidation", "allowTopUp"))), "loanPurposes"),
    Category("restructuring_rules", "Restructuring rules", INSTITUTION, "recorded", (
        Field("allowed", "boolean", "Loans can be restructured", True), Field("maximumTimes", "integer", "Most times one loan can be", low="0", high="20"),
        Field("minimumPaidShare", "rate", "Share repaid first", low="0", high="1"), described(2000))),
)}
# What a product can't be offered without. One that only another system has must get each of these from somewhere
# real: the starting values of the application form are never used as its price.
ESSENTIAL = (("interestRate",), ("interestBasis",), ("minAmount",), ("maxAmount",), ("minTenure",), ("maxTenure",), ("facilityFee",), ("facilityFeeType",), ("eligibility", "repaymentShare"))


def categories_of(scope):
    return [entry for entry in CATEGORIES.values() if entry.scope == scope]
