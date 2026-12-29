"""Who is told what about buyouts, clearance letters and their payments (docs/loan-buyouts.md).

An applicant is told what they can act on or what has happened to their money, in the words the settings give
(loan_policy.NOTICES): an officer's comments, a bureau status and a failed payment's reason stay with staff."""
import os

from core.after import enqueue
from core.http import report_error
from staff.links import app_origin
from staff.notify import credit_staff_ids, follower_ids
from .buyouts import name_of
from .eligibility import kwacha
from .loan_policy import get_policy, switched_on
from .non_performing import describe, record_reported
from .obligations import load_obligations, product_of, treatment_of_account


def origin_for(request):
    return app_origin(request) if request is not None else os.environ.get("APP_URL") or ""


def tell_applicant(application, notice, origin, **values):
    """One of the policy's messages, filled in. One that is switched off isn't sent; the case shows the same thing."""
    from .tasks import customer_update  # the tasks import the credit pull, which tells people about its findings
    words = get_policy()["notices"][notice]
    if not words["enabled"]:
        return False
    def filled(line):
        for name, value in values.items():
            line = line.replace("{" + name + "}", str(value))
        return line
    enqueue(customer_update, application["id"], {"headline": filled(words["headline"]), "body": filled(words["body"])}, origin)
    return True


def tell_staff(application, recipients, kind, title, body, origin, *, but=None):
    from .tasks import notify_staff
    ids = [id for id in dict.fromkeys(recipients) if id and id != (but or {}).get("id")]
    if ids:
        enqueue(notify_staff, ids, {"type": kind, "title": f"{application['reference']}: {title}", "body": body, "application_id": application["id"]}, origin)


def verifiers(application, *, but=None):
    return credit_staff_ids(permission="obligations.verify", branch_id=application.get("branchId"), except_id=(but or {}).get("id"))


def officers(application):
    """The people following a case, or the credit staff while nobody has taken it."""
    return follower_ids(application) or credit_staff_ids(branch_id=application.get("branchId"))


def ask_to_verify(application, what, origin, *, but=None):
    tell_staff(application, verifiers(application, but=but), "verification_pending", "something to verify", f"{what} is waiting to be verified.", origin)


def quotation_decided(application, buyout, origin, *, by):
    name, status = name_of(buyout), buyout["verificationStatus"]
    if buyout["kind"] != "internal":
        tell_applicant(application, {"VERIFIED": "quotationVerified", "REJECTED": "quotationRejected", "MORE_INFORMATION_REQUIRED": "quotationMoreInformation", "EXPIRED": "quotationExpired"}[status], origin, institution=name)
    said = {"VERIFIED": f"verified at {kwacha(float(buyout['verifiedSettlement'] or 0))}", "REJECTED": "rejected", "MORE_INFORMATION_REQUIRED": "needs more information", "EXPIRED": "expired"}[status]
    tell_staff(application, officers(application), "verification_decided", "settlement figures checked", f"{name}: {said}.", origin, but=by)


def letter_decided(application, account, letter, origin, *, by):
    where = account["institution"] or "that account"
    tell_applicant(application, {"VERIFIED": "letterVerified", "REJECTED": "letterRejected", "MORE_INFORMATION_REQUIRED": "letterMoreInformation", "EXPIRED": "letterExpired"}[letter["status"]], origin, institution=where)
    tell_staff(application, officers(application), "verification_decided", "clearance letter checked", f"{describe(account)}: {letter['status'].replace('_', ' ').lower()}.", origin, but=by)


def payment_started(application, row, buyout, origin, *, by):
    if buyout:
        tell_applicant(application, "settlementStarted", origin, institution=name_of(buyout), amount=kwacha(float(row["amount"])))
    tell_staff(application, credit_staff_ids(permission="cases.disburse", branch_id=application.get("branchId")), "settlement_pending", "a payment to confirm",
        f"{by['name']} started a payment of {kwacha(float(row['amount']))} to {row['beneficiary']}. Someone else must confirm it.", origin, but=by)


def payment_confirmed(application, row, buyout, origin, *, by):
    amount = kwacha(float(row["confirmedAmount"]))
    if not buyout:
        tell_applicant(application, "topUpPaid", origin, amount=amount)
    elif row["status"] == "confirmed":
        tell_applicant(application, "settlementConfirmed", origin, institution=name_of(buyout), amount=amount)
    said = f"{amount} received by {row['beneficiary']}" + (" (part of what was due: the rest must still be paid)" if row["status"] == "partial" else "") + "."
    tell_staff(application, officers(application), "settlement_confirmed", "payment confirmed", said, origin, but=by)


def payment_failed(application, row, buyout, origin, *, by):
    tell_applicant(application, "paymentProblem", origin, institution=name_of(buyout) if buyout else "you")
    everyone = [*officers(application), *credit_staff_ids(permission="cases.disburse", branch_id=application.get("branchId"))]
    tell_staff(application, everyone, "settlement_problem", f"payment {row['status']}", f"{kwacha(float(row['amount']))} to {row['beneficiary']}. {row['failureReason']}", origin, but=by)


def accounts_found(application, found, origin):
    if not found:
        return
    listed = "; ".join(describe(account) for account in found)
    case = load_obligations(application["id"])
    wanted = [account for account in found if treatment_of_account(case, account, product_of(application)["id"]) in ("clear", "letter")]
    if wanted:  # one that is only shown to the officer asks nothing of the applicant
        tell_applicant(application, "accountsFound", origin, accounts="; ".join(describe(account) for account in wanted))
    tell_staff(application, officers(application), "bureau_account", "non-performing accounts on the credit report", listed, origin)


def split_changed(application, reapproval, origin, *, by):
    """A changed split: who has to approve it, and then the applicant when it leaves them less."""
    amount, before = (kwacha(float(reapproval[key]["split"]["additionalFunds"])) for key in ("proposed", "before"))
    status, said = reapproval["status"], f"The top-up would be {amount} instead of {before}."
    if status == "pending":
        tell_staff(application, credit_staff_ids(permission="cases.decide", branch_id=application.get("branchId")), "awaiting_decision", "a changed split to approve", f"{by['name']} asked for it. {said}", origin, but=by)
    elif status == "awaiting_applicant":
        tell_applicant(application, "answerNeeded", origin, amount=amount, before=before)
    else:
        told = {"approved": "The new split is approved, so payments can go on.", "rejected": "The new split was rejected.", "refused": "The applicant refused the new split."}[status]
        tell_staff(application, [*officers(application), *credit_staff_ids(permission="cases.disburse", branch_id=application.get("branchId"))], "split_decided", "changed split " + status, f"{told} {said}", origin, but=by)


def booking_recorded(application, booking, origin, *, by):
    tell_staff(application, credit_staff_ids(permission="cases.disburse", branch_id=application.get("branchId")), "settlement_pending", "an LMS booking to check",
        f"{by['name']} recorded {booking['lmsReference']} as booked in the LMS. Someone else must check it there.", origin, but=by)


def booking_decided(application, booking, origin, *, by):
    tell_staff(application, [booking["recordedBy"], *officers(application)], "settlement_confirmed" if booking["status"] == "confirmed" else "settlement_problem", f"LMS booking {booking['status']}",
        f"{booking['lmsReference']}: {booking['decisionNote']}", origin, but=by)


def note_bureau_accounts(application, request=None):
    """After a credit report arrives: flags what needs clearing and tells those it concerns. The report is already
    stored, so a problem here is reported and never loses it: approval looks at the report again anyway."""
    try:
        policy = get_policy()
        if switched_on(policy):
            accounts_found(application, record_reported(application, policy), origin_for(request))
    except Exception as error:  # noqa: BLE001
        report_error(source="crb", message=f"Non-performing accounts not recorded: {error}", route="credit bureau check", detail={"applicationId": application["id"]})
