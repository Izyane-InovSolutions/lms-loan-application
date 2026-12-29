"""What staff and the applicant see of a case's loans, reported accounts and payments (docs/loan-buyouts.md)."""
from core.rbac import can
from .booking import bookings_of, may_book
from .buyouts import LIVE, name_of, paid_in_full, paid_to, settlements_of, verification_of
from .evidence import plain, similar_loans
from .lms import get_lms
from .loan_policy import get_policy, saved_version, switched_on
from .loan_purposes import PURPOSES
from .non_performing import describe, latest_letter, letter_status, same_account, standing
from .obligations import (affordability_views, assessments_of, case_problem, disbursement_conditions, drift_of, lifecycle, load_obligations, needs_booking, overdue_of, payment_stage, product_of, requirements, reviews_of, settlement_stage, settles_loans, split_of,
    treatment_of_account, usual_charges)
from .products import obj
from .reapprovals import open_reapproval, reapprovals_of, still_proposed
from .settlements import EXECUTION

READERS = ["cases.work", "obligations.verify", "cases.decide", "cases.disburse"]
CLOSED = ("declined", "withdrawn", "expired")


def staff_buyout(viewer, buyout, case):
    paid, whole = paid_to(buyout, case["settlements"]), paid_in_full(buyout, case["settlements"])
    return {"id": buyout["id"], "kind": buyout["kind"], "status": buyout["status"], "institution": buyout["institution"], "contact": buyout["institutionContact"], "accountReference": buyout["accountReference"],
        "loanApplicationId": buyout["facilityApplicationId"], "lmsReference": buyout["lmsReference"], "accountId": buyout["accountId"], "originalAmount": buyout["originalAmount"], "remainingTenure": buyout["remainingTenure"],
        "stated": {"balance": buyout["statedBalance"], "settlement": buyout["statedSettlement"], "repayment": buyout["statedRepayment"]}, "recorded": buyout["recorded"],
        "quotation": {"documentId": buyout["quotationDocumentId"], "issuedOn": buyout["quotationIssuedOn"], "expiresOn": buyout["quotationExpiresOn"]} if buyout["kind"] != "internal" else None,
        "verification": {"status": buyout["verificationStatus"] if whole else verification_of(buyout), "balance": buyout["verifiedBalance"], "settlement": buyout["verifiedSettlement"], "repayment": buyout["verifiedRepayment"], "creditorAccepts": buyout["creditorAccepts"],
            "byName": buyout["verifiedByName"], "at": buyout["verifiedAt"], "until": buyout["verifiedUntil"], "comments": buyout["verificationNote"]},
        "paid": paid, "owing": None if buyout["verifiedSettlement"] is None else max(buyout["verifiedSettlement"] - paid, paid * 0), "stage": settlement_stage(buyout, case["settlements"]),
        "warnings": [] if buyout["status"] != "active" else [*[line[0].upper() + line[1:] + "." for line in similar_loans(viewer, buyout)], *bureau_matches(buyout, case)],
        "closed": {"byName": buyout["closedByName"], "at": buyout["closedAt"], "reference": buyout["closingReference"]} if buyout["closedAt"] else None, "createdByName": buyout["createdByName"], "createdAt": buyout["createdAt"]}


def bureau_matches(buyout, case):
    """A reported account that looks like this loan: one commitment, shown in two places."""
    if buyout["kind"] != "external" or not plain(buyout["accountReference"]):
        return []
    return [f"The credit report shows an account that looks like this loan: {describe(account)}." for account in case["accounts"] if account["bureau"] and same_account(account["accountReference"], buyout["accountReference"])]


def staff_letter(letter):
    return {**{key: letter[key] for key in ("id", "documentId", "issuer", "referenceNo", "issuedOn", "clearedOn", "expiresOn", "uploadedByName", "verifiedByName", "verifiedAt", "comments", "createdAt")}, "status": letter_status(letter)}


def staff_account(account, case, product_id):
    return {**{key: account[key] for key in ("id", "source", "institution", "accountReference", "classification", "category", "currency", "balance", "classifiedOn", "crbReportId", "bureau", "latest", "createdAt")},
        "treatment": treatment_of_account(case, account, product_id), "standing": standing(account, case["letters"], case["buyouts"]),
        "assessment": {"outcome": account["assessment"], "note": account["assessmentNote"], "byName": account["assessedByName"], "at": account["assessedAt"]} if account["assessment"] else None,
        "letters": [staff_letter(letter) for letter in case["letters"] if letter["accountId"] == account["id"]]}


def staff_payment(row):
    return {**{key: row[key] for key in ("id", "buyoutId", "component", "status", "amount", "confirmedAmount", "beneficiary", "beneficiaryAccount", "paymentReference", "paymentDate", "confirmationReference", "proofDocumentId", "confirmationDocumentId",
        "initiatedByName", "initiatedAt", "confirmedByName", "confirmedAt", "failureReason", "failedByName", "failedAt", "reconciledByName", "reconciledAt", "reconciliationReference")}, "stage": payment_stage(row), "execution": EXECUTION}


def staff_reapproval(row):
    return {key: row[key] for key in ("id", "status", "before", "proposed", "reason", "requestedByName", "createdAt", "decidedByName", "decidedAt", "decisionNote", "answeredAt")}


def staff_booking(row):
    return {key: row[key] for key in ("id", "status", "lmsReference", "bookedOn", "amount", "documentId", "note", "recordedByName", "createdAt", "decidedByName", "decidedAt", "decisionNote")}


def booking_view(application, case):
    """Where the new loan stands in the LMS, as this system knows it."""
    status, refusal = application["lmsSyncStatus"], may_book(application, case)
    return {"needed": needs_booking(case), "connected": bool(get_lms()), "status": status, "reference": application.get("lmsReference"), "bookedAt": application.get("lmsSyncedAt"), "error": application.get("lmsError"),
        "manual": {"allowed": refusal is None, "reason": refusal}, "records": [staff_booking(row) for row in bookings_of(application["id"])]}


def rules_view(case):
    """What the pages need of the rules the case is judged by."""
    rules, letters = case["policy"], case["policy"]["clearanceLetters"]
    current = saved_version("current")
    return {"version": obj(case["chosen"]).get("policyVersion"), "currentVersion": current["version"] if current else None, "requireCreditorConfirmation": rules["buyouts"]["requireCreditorConfirmation"], "requireIssuerConfirmation": letters["requireIssuerConfirmation"],
        "provisionalTreatment": rules["affordability"]["provisionalTreatment"], "separateReconciler": rules["settlements"]["separateReconciler"], "letterFileTypes": letters["fileTypes"], "letterMaximumKb": letters["maximumFileKb"]}


def split_view(application, case, split=None):
    split = split or split_of(application, case)
    problem = case_problem(application, case, split) if split["complete"] else None
    return {**split, "usualCharges": usual_charges(application, split["amount"]), "problem": {"code": problem[0], "message": problem[1]} if problem else None}


def staff_view(viewer, application):
    case = load_obligations(application["id"])
    needs, settles = requirements(application, case), settles_loans(case)
    credit = any(can(viewer, permission) for permission in READERS[:3])  # whoever only pays loans out sees the payments, not the bureau's data
    product_id = product_of(application)["id"]
    return {"applicationId": application["id"], "reference": application["reference"], "status": application["status"], "enabled": switched_on(get_policy()), "purpose": case["purpose"], "purposeLabel": PURPOSES[case["purpose"]]["label"],
        "rules": rules_view(case), "approved": {"amount": application["approvedAmount"], "tenure": application["approvedTenure"]} if application.get("approvedAmount") is not None else None,
        "buyouts": [staff_buyout(viewer, buyout, case) for buyout in case["buyouts"]], "accounts": [staff_account(account, case, product_id) for account in case["accounts"]] if credit else [], "payments": [staff_payment(row) for row in case["settlements"]],
        "split": split_view(application, case) if settles else None, "drift": drift_of(application, case), "reapprovals": [staff_reapproval(row) for row in reapprovals_of(application["id"])], "affordability": affordability_views(application, case) if settles and credit else None,
        "requirements": needs if credit else [need for need in needs if need["subject"] == "buyout"], "conditions": disbursement_conditions(application, case), "overdue": overdue_of(application, case), "booking": booking_view(application, case) if settles else None,
        "lifecycle": lifecycle(application, case, needs), "reviews": reviews_of(application["id"]) if credit else [], "assessments": assessments_of(application["id"]) if credit else []}


def applicant_split(application, case):
    """Where the applicant's loan goes, in their figures. Until every settlement is verified it is an estimate on their own."""
    split = split_of(application, case)
    if not split["complete"]:
        return None
    return {**{key: split[key] for key in ("amount", "settlements", "deductions", "deductionsTotal")}, "usualCharges": usual_charges(application, split["amount"]), "youReceive": max(split["additionalFunds"], split["additionalFunds"] * 0), "approved": application.get("approvedAmount") is not None and not drift_of(application, case)}


def question_for(application, case):
    """A changed split the applicant still has to accept or refuse."""
    row = open_reapproval(application["id"])
    drift = drift_of(application, case) if row and row["status"] == "awaiting_applicant" else None
    return {"id": row["id"], "youReceive": drift["now"]["additionalFunds"], "insteadOf": drift["before"]["additionalFunds"], "settlements": drift["now"]["settlements"]} if drift and still_proposed(row, drift) else None


def applicant_view(application):
    """What the applicant is told: their own figures, where each thing stands and what is still needed from them. No
    officer's comments, names or bureau references."""
    case = load_obligations(application["id"])
    needs = requirements(application, case)
    open_case = application["status"] not in (*CLOSED, "disbursed")

    def loan(buyout):
        mine = [row for row in case["settlements"] if row["buyoutId"] == buyout["id"]]
        whole = paid_in_full(buyout, case["settlements"])
        payment = "settled" if buyout["status"] == "settled" else "paid" if whole else "started" if any(row["status"] in LIVE for row in mine) else "not_started"
        return {"id": buyout["id"], "kind": buyout["kind"], "institution": buyout["institution"], "accountReference": buyout["accountReference"], "statedSettlement": buyout["statedSettlement"], "verifiedSettlement": buyout["verifiedSettlement"],
            "quotationExpiresOn": buyout["quotationExpiresOn"], "verification": buyout["verificationStatus"] if whole else verification_of(buyout), "payment": payment, "paid": paid_to(buyout, case["settlements"])}

    def account(entry):
        letter = latest_letter(entry, case["letters"])
        return {"id": entry["id"], "name": describe(entry), "institution": entry["institution"], "accountReference": entry["accountReference"], "fromCreditReport": entry["bureau"] is not None, "balance": entry["balance"],
            "letter": {"id": letter["id"], "status": letter_status(letter), "referenceNo": letter["referenceNo"], "issuedOn": letter["issuedOn"], "documentId": letter["documentId"], "uploadedAt": letter["createdAt"]} if letter else None}

    top_up = next((row for row in reversed(settlements_of(application["id"])) if row["component"] == "top_up" and row["status"] == "confirmed"), None)
    product_id = product_of(application)["id"]
    shown = [entry for entry in case["accounts"] if entry["source"] == "declared" or treatment_of_account(case, entry, product_id) in ("clear", "letter")]  # nothing to do about the others
    return {"applicationId": application["id"], "reference": application["reference"], "purpose": case["purpose"], "purposeLabel": PURPOSES[case["purpose"]]["label"], "loans": [loan(buyout) for buyout in case["buyouts"]],
        "accounts": [account(entry) for entry in shown], "split": applicant_split(application, case) if settles_loans(case) and case["buyouts"] else None, "question": question_for(application, case) if open_case else None,
        "topUp": {"amount": top_up["confirmedAmount"], "paidOn": top_up["paymentDate"]} if top_up else None,
        "needed": [{"kind": need["code"], "subject": need["subject"], "subjectId": need["subjectId"], "message": need["customerMessage"]} for need in needs if need["customerMessage"] and need["blocksApproval"]] if open_case else [],
        "stages": lifecycle(application, case, needs)["stages"], "letterRules": {key: case["policy"]["clearanceLetters"][key] for key in ("maximumFileKb", "fileTypes", "validityDays")}}


__all__ = ["CLOSED", "READERS", "applicant_view", "name_of", "split_view", "staff_payment", "staff_view"]
