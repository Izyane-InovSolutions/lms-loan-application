"""The loans someone already has with us, for an internal buyout (docs/loan-buyouts.md).

A paid-out application here is the loan's record; its balance is in the LMS, which books and services it. The LMS
connection so far only lists a person's applications, so the balance comes from the method the policy names
(`lms.balanceMethod`) once the LMS has one, and loans the LMS has but this system never took from `lms.loansMethod`.
docs/LOAN_BUYOUT_LMS_INTEGRATION.md is the contract for both. Until then a balance is unknown here: an officer records
what the LMS shows and a second person verifies it. Nothing the applicant sends is ever a balance."""
import datetime as dt
import logging
import re

from core.contract import documented
from core.http import fail
from core.json import camelize
from core.kv import kv
from core.rbac import require_user
from core.security._js import iso_string, js_string
from core.settings_store import get_setting
from staff.db import fetch_all, now
from .buyout_math import money
from .draft_public import resolve_token_auth
from .evidence import plain
from .identity import ID_SQL, PHONE_SQL, applicant_id, phone_key
from .lms import LmsError, get_lms, list_from
from .loan_policy import get_policy
from .products import build_products, obj, product_for

log = logging.getLogger(__name__)
LMS_ONLY = "lms:"  # starts the id of a loan that only the LMS knows


def same_id(one, other):
    return plain(one) == plain(other) != ""


def written_id(number):
    """An ID as the hand-off writes it, so the LMS can find it: our own matching has dropped an NRC's slashes."""
    number = js_string(number)
    return f"{number[:6]}/{number[6:8]}/{number[8]}" if re.fullmatch(r"[0-9]{9}", number) else number.upper()


def day_of(value):
    """A date of the LMS as YYYY-MM-DD, or None. A date it gives that can't be read is an error: it limits a payment."""
    if value in (None, ""):
        return None
    try:
        return dt.date.fromisoformat(js_string(value)[:10]).isoformat()
    except ValueError:
        raise LmsError("The LMS gave a date that can’t be read.") from None


def lms_figures(reference, policy, borrower=None):
    """What the LMS says is owed on a loan now, or None where it can't say: no method is set, or the loan was
    never booked. An answer without all three figures, or about somebody else, is an error, never a zero."""
    method = policy["lms"]["balanceMethod"]
    lms = get_lms() if method and reference else None
    if not lms:
        return None
    answer = obj(lms.request(method, params={"loan": reference})).get("message")
    found = obj(obj(answer).get("data") or answer)
    figures = {key: money(found.get(name)) for key, name in (("balance", "outstanding_balance"), ("settlement", "settlement_amount"), ("repayment", "monthly_repayment"))}
    if any(value is None or value < 0 for value in figures.values()):
        raise LmsError("The LMS didn’t give this loan’s balance, settlement amount and repayment.")
    if borrower and found.get("id_number") and not same_id(borrower, found["id_number"]):
        raise LmsError("The LMS has this loan under another borrower.")
    until = day_of(found.get("valid_until"))
    return {**figures, "source": "lms", "reference": reference, "asAt": iso_string(now()), **({"validUntil": until} if until else {}), **({"status": js_string(found["status"])[:80]} if found.get("status") else {})}


def lms_loans(number, email, policy):
    """This borrower's running loans that only the LMS knows. The LMS is asked by ID number, and an
    answer about any other ID is dropped. One this system booked is left out: it is found by our own record, with its own checks."""
    method = policy["lms"]["loansMethod"]
    lms = get_lms() if method and number else None
    if not lms:
        return []
    listed = [entry for entry in map(obj, list_from(lms.request(method, params={"id_number": written_id(number), "email": email or ""}))) if js_string(entry.get("name") or "") and same_id(number, entry.get("id_number"))]
    names = [js_string(entry["name"]) for entry in listed]
    ours = {row["lms_reference"] for row in fetch_all("SELECT lms_reference FROM applications WHERE lms_reference=ANY(%s)", [names])}
    taken = {row["facility_key"]: row["status"] for row in fetch_all("SELECT facility_key, status FROM loan_buyouts WHERE facility_key=ANY(%s) AND status<>'released'", [[f"internal:{name}" for name in names]])}
    found = []
    for entry, name in zip(listed, names):
        amount, held = money(entry.get("loan_amount")), taken.get(f"internal:{name}")
        if name in ours or held == "settled" or amount is None or entry.get("closed") is True:
            continue
        found.append({"id": LMS_ONLY + name, "reference": name, "lmsReference": name, "productName": js_string(entry.get("product") or "Loan")[:80], "originalAmount": amount, "tenure": entry.get("tenure"), "monthlyRepayment": money(entry.get("monthly_repayment")),
            "available": not held, "unavailableReason": "Another open application already settles this loan." if held else None, "borrower": number})
    return found


def loans_found(conditions, number, email, policy):
    """Every loan of ours this borrower is repaying: our own records first, then what only the LMS has."""
    ours = [{**loan, "borrower": number} for loan in paid_out_loans(*conditions)]
    try:
        return ours + lms_loans(number, email, policy)
    except (LmsError, OSError) as error:
        log.warning("[buyout] the LMS didn’t list its loans: %s", error)
        return ours


def same_borrower(form, data, company):
    """The condition that a paid-out loan is this borrower's: the same kind of borrower with the same ID, and for a
    business the same company, since one director can run two."""
    number = applicant_id(form, data)
    if not number:
        return "false", []
    sql, params = f"loan_type=%s AND ({ID_SQL})=%s", [form, number]
    if form == "business":
        sql += " AND lower(btrim(coalesce(company_name,'')))=%s"
        params.append(js_string(company or "").strip().lower())
    return sql, params


def same_contact(verified):
    """The condition that a loan was taken with this confirmed email address or phone number."""
    channel, value = obj(verified).get("channel"), obj(verified).get("value")
    if channel == "email" and value:
        return "lower(applicant_email)=%s", [js_string(value).lower()]
    key = phone_key(value) if channel == "phone" else ""
    return (f"{PHONE_SQL}=%s", [key]) if key else ("false", [])


def loan_of(row, names):
    in_use = row["inBuyout"]
    return {"id": row["id"], "reference": row["reference"], "lmsReference": row["lmsReference"], "productName": product_for(row, names)["name"],
        "originalAmount": money(row["approvedAmount"] if row["approvedAmount"] is not None else row["amount"]), "tenure": row["approvedTenure"] or row["tenure"], "monthlyRepayment": money(row["monthlyInstalment"]),
        "available": not in_use, "unavailableReason": "Another open application already settles this loan." if in_use else None}


def paid_out_loans(*conditions):
    """Paid-out loans matching every condition, without those a buyout has already settled."""
    where, params = " AND ".join(f"({sql})" for sql, _ in conditions), [value for _, values in conditions for value in values]
    rows = fetch_all(f"""SELECT id, reference, lms_reference, product_id, loan_type, amount, approved_amount, tenure, approved_tenure, monthly_instalment,
        EXISTS (SELECT 1 FROM loan_buyouts WHERE facility_application_id=applications.id AND status='active') AS in_buyout FROM applications
        WHERE status='disbursed' AND {where} AND NOT EXISTS (SELECT 1 FROM loan_buyouts WHERE facility_application_id=applications.id AND status='settled')
        ORDER BY updated_at DESC, id LIMIT 50""", params)
    names = build_products(get_setting("products"))
    return [loan_of(camelize(row), names) for row in rows]


def with_balance(loan, policy):
    try:
        figures = lms_figures(loan["lmsReference"], policy, loan["borrower"])
    except (LmsError, OSError) as error:
        log.warning("[buyout] no LMS balance for %s: %s", loan["reference"], error)
        figures = None
    return {**{key: value for key, value in loan.items() if key != "borrower"}, "balance": obj(figures).get("balance"), "settlementAmount": obj(figures).get("settlement"), "balanceAsAt": obj(figures).get("asAt")}


def loans_of_request(request, policy):
    """Our loans to whoever is asking. With a draft token, the person whose contact is confirmed and whose ID is on the
    draft; signed in as a customer, the loans on their account. Neither can name somebody else's."""
    auth = resolve_token_auth(request)
    if auth:
        draft = obj(kv.get(f"draft:{auth['email']}"))
        form = draft.get("loanType")
        data = obj(draft.get("businessData" if form == "business" else "personalData"))
        if not draft.get("verified"):
            fail(409, "Confirm your email address or phone number first.", "verification_required")
        if form not in ("personal", "business") or not applicant_id(form, data):
            fail(409, "Fill in your ID number first, so we can find your loans.", "identity_required")
        conditions = [same_contact(draft["verified"]), same_borrower(form, data, obj(data.get("businessInfo")).get("companyName"))]
        return loans_found(conditions, applicant_id(form, data), auth["email"], policy)
    viewer = require_user(request, roles=["customer"])
    # What only the LMS has is found by ID number, which an account alone doesn't prove: it is offered on a draft.
    return loans_found([("customer_id=%s OR applicant_email=%s", [viewer["id"], viewer["email"]])], None, viewer["email"], policy)


def loans_of_application(application, policy):
    """The loans of ours that this application's borrower has, for an officer: found by the email address and the ID on
    the case, as they are for the applicant."""
    conditions = [same_contact({"channel": "email", "value": application["applicantEmail"]}), same_borrower(application["loanType"], application["data"], application.get("companyName"))]
    return loans_found(conditions, applicant_id(application["loanType"], application["data"]), application["applicantEmail"], policy)


@documented("GET", "/api/v1/own-loans")
def list_own_loans(request):
    """The loans an application could settle. Each is checked again when the application is submitted."""
    policy = get_policy()
    return {"loans": [with_balance(loan, policy) for loan in loans_of_request(request, policy)]}


ROUTES = [("GET", "/own-loans", list_own_loans)]
