"""What a case that settles other loans, or has a non-performing account, still waits for, and the points where it is
held until that is done: approval, hand-off to the LMS, payout and withdrawal (docs/loan-buyouts.md).

A case without any of this passes straight through: the first question is always whether it has rows of its own.
Every case is judged by the rules it was filed under (loan_policy.policy_of). The database guards the same points
(migration 0003): it lets such a case through only in a transaction that `checked` has marked."""
import datetime as dt

from core.http import fail
from core.json import camelize
from core.settings_store import get_setting
from staff.db import fetch_one, now
from .applicant_rules import crb_applies
from .buyout_math import ZERO, amount_and_tenure, assess, deductions_of, money, record_assessment, same_split, split_loan, total
from .buyouts import LIVE, PAID, buyouts_of, lock_case, name_of, paid_in_full, paid_to, rows, settlements_of, verification_of
from .conditions import open_conditions
from .crb_outcome import outcome_of
from .crb_provider import get_crb
from .eligibility import amount_of, kwacha
from .lms import get_lms
from .loan_policy import policy_of, treatment_of_category
from .loan_purposes import CLEARANCE, CONSOLIDATION, NORMAL, NPA_BUYOUT, SETTLES, allows_top_up, get_policy, purpose_row, switched_on
from .non_performing import accounts_of, describe, latest_report, letters_of, record_reported, standing
from .products import build_products, obj, product_for
from .terms import default_terms


def has_obligations(application_id):
    return fetch_one("SELECT los_has_obligations(%s) AS found", [application_id])["found"]


def checked(application_id):
    """Tells the database's guard that this transaction has made the checks for this case. It lasts as long as the
    transaction does, so it must be called inside the one that makes the change."""
    fetch_one("SELECT set_config('los.obligations_checked', %s, true) AS done", [str(application_id)])


def load_obligations(application_id):
    chosen = purpose_row(application_id)
    return {"purpose": obj(chosen).get("purpose") or NORMAL, "chosen": chosen, "policy": policy_of(application_id), "buyouts": buyouts_of(application_id, active=True), "settlements": settlements_of(application_id),
        "accounts": accounts_of(application_id), "letters": letters_of(application_id)}


def settles_loans(case):
    return case["purpose"] in SETTLES


def product_of(application):
    return product_for(application, build_products(get_setting("products")))


# ---------------------------------------------------------------------------
# What is outstanding
# ---------------------------------------------------------------------------


def need(code, who, message, *, about=None, subject=None, customer=None, blocks=True):
    """One outstanding thing. `who` acts on it; `customer` is how it is put to the applicant, when it is theirs to do."""
    return {"code": code, "waitingFor": who, "message": message, "customerMessage": customer, "subject": subject, "subjectId": obj(about).get("id"), "blocksApproval": blocks}


def buyout_needs(case):
    policy = case["policy"]
    fewest = policy["consolidation"]["minimumLoans"] if case["purpose"] == CONSOLIDATION else 1
    if len(case["buyouts"]) < fewest:
        yield need("loans_missing", "officer", f"at least {fewest} loans to consolidate" if fewest > 1 else "the loans this application settles")
    accounts = {account["id"]: account for account in case["accounts"]}
    for buyout in case["buyouts"]:
        status, name, common = verification_of(buyout), name_of(buyout), {"about": buyout, "subject": "buyout"}
        if buyout["kind"] == "internal":
            by_hand = not policy["lms"]["balanceMethod"] and (status == "EXPIRED" or status == "PENDING_VERIFICATION" and not buyout["recorded"])
            if status in ("REJECTED", "MORE_INFORMATION_REQUIRED") or by_hand:
                yield need("figures_expired" if status == "EXPIRED" else "figures_missing", "officer", f"{'up-to-date' if status == 'EXPIRED' else 'the'} LMS figures for {name}", **common)
            elif status != "VERIFIED":
                yield need("figures_unverified", "verifier", f"someone to verify the settlement of {name}", **common)
        elif not buyout["quotationDocumentId"]:
            yield need("quotation_missing", "applicant", f"the settlement quotation for {name}", customer=f"Send us a settlement quotation from {name}.", **common)
        elif status == "PENDING_VERIFICATION":
            yield need("quotation_unverified", "verifier", f"someone to verify the settlement quotation for {name}", **common)
        elif status != "VERIFIED":
            put = {"REJECTED": ("quotation_rejected", "couldn’t accept the"), "EXPIRED": ("quotation_expired", "need an up-to-date"), "MORE_INFORMATION_REQUIRED": ("quotation_more_information", "need more information on the")}[status]
            yield need(put[0], "applicant", f"a new settlement quotation for {name}", customer=f"We {put[1]} settlement quotation from {name}. Send us a new one.", **common)
        if buyout["kind"] == "non_performing" and policy["nonPerforming"]["assessBuyouts"]:
            assessment = obj(accounts.get(buyout["accountId"])).get("assessment")
            if assessment != "acceptable":
                yield need("risk_unacceptable" if assessment else "risk_assessment_missing", "officer", f"an acceptable risk assessment of {name}", **common)


def treatment_of_account(case, account, product_id):
    """What this account means for this case. An application made about such accounts always has them cleared."""
    treatment = treatment_of_category(case["policy"], product_id, account["category"])
    return "clear" if treatment in ("ignore", "flag") and case["purpose"] in (CLEARANCE, NPA_BUYOUT) else treatment


def account_needs(application, case):
    product_id = product_of(application)["id"] if case["accounts"] else None
    for account in case["accounts"]:
        treatment = treatment_of_account(case, account, product_id)
        state, name, common = standing(account, case["letters"], case["buyouts"]), describe(account), {"about": account, "subject": "account", "blocks": treatment in ("clear", "letter", "refuse")}
        if state in ("UPDATED_AT_BUREAU", "BEING_SETTLED") or state == "CLEARED" and treatment != "refuse" or state == "ASSESSED" and treatment not in ("letter", "refuse"):
            continue
        if treatment == "refuse":
            yield need("account_refused", "approver", f"{name} to show as settled on a newer credit report: the rules for this product don’t allow approval while it is reported", **common)
        elif state == "UNACCEPTABLE":
            yield need("risk_unacceptable", "officer", f"the risk of {name}, which was assessed as unacceptable", **common)
        elif state == "LETTER_PENDING_VERIFICATION":
            yield need("letter_unverified", "verifier", f"someone to verify the clearance letter for {name}", **common)
        else:
            put = {"LETTER_REJECTED": ("letter_rejected", f"We couldn’t accept the clearance letter for {name}. Send us a new one."), "LETTER_EXPIRED": ("letter_expired", f"The clearance letter for {name} is too old. Send us a new one."),
                "LETTER_MORE_INFORMATION_REQUIRED": ("letter_more_information", f"We need more information about the clearance letter for {name}. Send us a new one."),
                }.get(state, ("letter_missing", f"Your credit report shows an account with {name} that isn’t up to date. If you have settled it, send us the clearance letter."))
            yield need(put[0], "applicant", f"a verified clearance letter for {name}" + ("" if treatment == "letter" else ", or an officer’s assessment"), customer=put[1], **common)


def requirements(application, case):
    """Everything the case waits for before it can be approved, in the order it is usually done."""
    found = []
    if case["purpose"] in (CLEARANCE, NPA_BUYOUT) and get_crb() and crb_applies(application["loanType"], application["data"]) and not latest_report(application["id"]):
        found.append(need("bureau_report_missing", "officer", "the credit bureau report"))
    if settles_loans(case):
        found += buyout_needs(case)
    return found + list(account_needs(application, case))


def obligations_hold(application):
    """Why approval waits, or None. For the case page: it only reads."""
    if not has_obligations(application["id"]):
        return None
    waiting = [entry["message"] for entry in requirements(application, load_obligations(application["id"])) if entry["blocksApproval"]]
    return "; ".join(waiting) or None


def reviewed_by_hand(application_id):
    """Whether the automatic decline leaves this case to an officer. A credit score or a bureau status then never
    rejects somebody whose loans or accounts still have to be looked at; the rules can say otherwise."""
    return has_obligations(application_id) and policy_of(application_id)["nonPerforming"]["automaticDecline"] == "manual_review"


# ---------------------------------------------------------------------------
# The sums for a case
# ---------------------------------------------------------------------------


def split_of(application, case, amount=None):
    amount = amount if amount is not None else amount_and_tenure(application)[0]
    return split_loan(amount, [buyout["verifiedSettlement"] if buyout["verificationStatus"] == "VERIFIED" else None for buyout in case["buyouts"]], deductions_of(application, amount))


def split_problem(purpose, split, policy):
    """Why the loan's amount doesn't fit what it has to pay: (code, message), or None."""
    over, rules = split["additionalFunds"], policy["buyouts"]
    if over < 0:
        return "settlement_shortfall", f"{kwacha(float(split['amount']))} doesn’t cover the settlements of {kwacha(float(split['settlements']))} and charges of {kwacha(float(split['deductionsTotal']))}."
    if not allows_top_up(purpose, policy):
        if over > money(rules["surplusAllowance"]):
            return "settlement_surplus", f"The loan is {kwacha(float(over))} more than the settlements and charges. Lend less, or change the purpose to settling loans and borrowing more."
        return None
    if rules["maximumTopUp"] is not None and over > money(rules["maximumTopUp"]):
        return "top_up_limit", f"The top-up of {kwacha(float(over))} is above the limit of {kwacha(rules['maximumTopUp'])}."
    if rules["maximumTopUpShare"] is not None and over * 100 > split["amount"] * rules["maximumTopUpShare"]:
        return "top_up_limit", f"The top-up of {kwacha(float(over))} is more than {rules['maximumTopUpShare']}% of the loan."
    return None


def usual_charges(application, amount):
    """What the product usually charges, while nobody has saved this loan's terms; None once they are saved. It is
    shown, never deducted: only charges agreed in the terms are."""
    if obj(application.get("terms")).get("charges") is not None:
        return None
    charges = default_terms(product_of(application), {"amount": float(amount)})["charges"]
    return total(entry["amount"] for entry in deductions_of({"terms": {"charges": charges}}, amount))


def case_problem(application, case, split):
    """`split_problem` for a case. What is left over only because the terms aren't saved yet is named as that, so
    nobody lowers a loan that is right."""
    problem = split_problem(case["purpose"], split, case["policy"])
    usual = usual_charges(application, split["amount"]) if problem and problem[0] == "settlement_surplus" else None
    if usual and split_problem(case["purpose"], {**split, "additionalFunds": split["additionalFunds"] - usual}, case["policy"]) is None:
        return "terms_needed", f"Save the loan’s terms first. The {kwacha(float(split['additionalFunds']))} left over is about what this product usually charges ({kwacha(float(usual))}), and charges count only once the terms are saved. That is done at the appraisal stage: send the case back if it is past it."
    return problem


def treatment_of(buyout, settlements, policy):
    """How one commitment counts. It comes off only when its creditor has been paid, or earlier where the policy
    says so in as many words and its figures are verified."""
    if buyout["status"] == "settled" or paid_in_full(buyout, settlements):
        return "settled", "The settlement is confirmed."
    if policy["affordability"]["provisionalTreatment"] == "after_verification" and verification_of(buyout) == "VERIFIED":
        return "provisional", "The policy takes it off once verified, as this loan pays the creditor directly."
    return "counted", "Still owed."


def bureau_commitments(application_id):
    report = obj(obj(latest_report(application_id)).get("report"))
    return report.get("commitments") if report and outcome_of(report) == "report" and not report.get("sample") else None


def affordability_of(application, case, *, amount=None, tenure=None, treat=None):
    """Affordability as the rules have it. `treat` asks another question instead: given a loan, its treatment."""
    policy, asked, stated = case["policy"], amount_and_tenure(application), {**obj(obj(application.get("data")).get("eligibility")), **obj(obj(case["chosen"]).get("stated"))}
    loans = []
    for buyout in case["buyouts"]:
        treatment, why = treatment_of(buyout, case["settlements"], policy) if treat is None else (treat(buyout), None)
        loans.append({"id": buyout["id"], "label": name_of(buyout), "repayment": buyout["verifiedRepayment"] if buyout["verifiedRepayment"] is not None else buyout["statedRepayment"] or ZERO,
            "settlement": buyout["verifiedSettlement"] if buyout["verificationStatus"] == "VERIFIED" else None, "treatment": treatment, "reason": why})
    return assess(application, product_of(application), income=amount_of(stated.get("income")), stated=amount_of(stated.get("commitments")), bureau=bureau_commitments(application["id"]), loans=loans,
        amount=asked[0] if amount is None else amount, tenure=asked[1] if tenure is None else tenure, policy=policy["affordability"])


def affordability_views(application, case, *, amount=None, tenure=None):
    """The same sum asked five ways, so nobody takes a hoped-for figure for a real one: what the rules use, the
    commitments as they stand, with every loan gone, with only the verified ones gone, and as actually settled."""
    def settled(buyout):
        return buyout["status"] == "settled" or paid_in_full(buyout, case["settlements"])

    sizes = {"amount": amount, "tenure": tenure}
    applied = affordability_of(application, case, **sizes)
    ways = {"current": lambda buyout: "counted", "projected": lambda buyout: "provisional", "verified": lambda buyout: "provisional" if settled(buyout) or verification_of(buyout) == "VERIFIED" else "counted",
        "actual": lambda buyout: "settled" if settled(buyout) else "counted"}
    views = {name: affordability_of(application, case, treat=treat, **sizes) for name, treat in ways.items()}
    return {**applied, "views": {name: {"commitments": view["commitments"]["remaining"], "budget": view["budget"], "passes": view["passes"], "reason": view["reason"]} for name, view in views.items()},
        # It passes only because commitments still owed were taken off: every creditor must then be paid before anything else.
        "conditional": applied["passes"] and not views["actual"]["passes"]}


# ---------------------------------------------------------------------------
# What was approved, against how it stands now
# ---------------------------------------------------------------------------


def approved_split(application_id):
    """The split last approved, as it was approved: {split, loans}, or None."""
    row = camelize(fetch_one("SELECT result FROM affordability_assessments WHERE application_id=%s AND stage IN ('approval','reapproval') ORDER BY created_at DESC, id DESC LIMIT 1", [application_id]))
    result = obj(obj(row).get("result"))
    return {"split": result["split"], "loans": {loan["id"]: money(loan.get("settlement")) for loan in result.get("loans") or []}} if result.get("split") else None


def drift_of(application, case, split=None):
    """How the split differs from the one that was approved, or None. Nothing is paid from a changed split until it
    has been approved again (reapprovals.py); a top-up is never quietly reduced."""
    approved = approved_split(application["id"]) if settles_loans(case) and application.get("approvedAmount") is not None else None
    split = split or split_of(application, case)
    if not approved or not split["complete"]:
        return None
    if same_split(approved["split"], split) and approved["loans"] == {buyout["id"]: buyout["verifiedSettlement"] for buyout in case["buyouts"]}:
        return None
    before, after = money(approved["split"]["additionalFunds"]), split["additionalFunds"]
    return {"before": approved["split"], "now": split, "topUpReduced": after < before,
        "loans": [{"id": buyout["id"], "label": name_of(buyout), "before": approved["loans"].get(buyout["id"]), "now": buyout["verifiedSettlement"]} for buyout in case["buyouts"]]}


# ---------------------------------------------------------------------------
# Gates
# ---------------------------------------------------------------------------


def require_ready_to_approve(viewer, application, approved):
    """Runs inside the approval's own transaction, and holds the case until it commits, so what was checked is what
    is approved. It refuses; it never approves anything itself. Returns the names of the loans this one settles, or
    None for every other loan."""
    policy = get_policy()
    if switched_on(policy):
        record_reported(application, policy)  # a report pulled before this was switched on, or by Node
    if not has_obligations(application["id"]):
        return None
    lock_case(application["id"])
    case = load_obligations(application["id"])
    waiting = [entry for entry in requirements(application, case) if entry["blocksApproval"]]
    if waiting:
        fail(409, "Approval waits for " + "; ".join(entry["message"] for entry in waiting) + ".", "obligations_open", {"requirements": waiting})
    seen = [*[buyout["verifiedBy"] for buyout in case["buyouts"]], *[letter["verifiedBy"] for letter in case["letters"]], *[account["assessedBy"] for account in case["accounts"]]]
    if viewer["id"] in seen:
        fail(403, "A different person must approve this case: you verified or assessed something on it.", "four_eyes")
    allowed = obj(case["policy"]["purposes"].get(case["purpose"])).get("approverRoles")
    if allowed and viewer["role"] not in allowed:
        fail(403, "The rules for this loan purpose name who can approve it, and your role isn’t one of them.", "approver_role")
    checked(application["id"])
    if not settles_loans(case):
        return None
    split = split_of(application, case, approved["amount"])
    problem = case_problem(application, case, split)
    if problem:
        fail(409, problem[1], problem[0])
    result = affordability_views(application, case, amount=approved["amount"], tenure=approved["tenure"])
    if not result["passes"]:
        fail(409, f"This loan isn’t affordable with the commitments that still count: {result['reason']}", "not_affordable")
    record_assessment(application["id"], "approval", {**result, "split": split}, actor=viewer)
    return ", ".join(map(name_of, case["buyouts"]))


def unpaid_buyouts(case):
    return [buyout for buyout in case["buyouts"] if buyout["status"] != "settled" and not paid_in_full(buyout, case["settlements"])]


def needs_booking(case):
    """Whether the new loan has to be in the LMS before the applicant gets any money. The creditors are paid first
    either way: the LMS pays a loan out whole, so it is booked once they have been."""
    rule = case["policy"]["lms"]["bookBeforeTopUp"]
    return rule == "always" or rule == "when_connected" and bool(get_lms())


def payments_waiting(application, case=None):
    """What has still to happen before this loan counts as paid out: a list, empty for every other loan."""
    case = case or load_obligations(application["id"])
    if not settles_loans(case):
        return []
    waiting = [f"the settlement of {name_of(buyout)}" for buyout in unpaid_buyouts(case)] or ([] if case["buyouts"] else ["the loans it settles"])
    if waiting:
        return waiting
    if drift_of(application, case):
        waiting.append("the changed split, which must be approved again")
    if needs_booking(case) and application.get("lmsSyncStatus") != "synced":
        waiting.append("the loan’s booking in the LMS")
    if split_of(application, case)["additionalFunds"] > 0 and not any(row["component"] == "top_up" and row["status"] == "confirmed" for row in case["settlements"]):
        waiting.append("the top-up")
    return waiting


def disbursement_conditions(application, case):
    """Each thing that has to be true before the money left over is released, and whether it is."""
    if not settles_loans(case) or application["status"] not in ("approved", "accepted", "disbursed"):
        return []
    unpaid = unpaid_buyouts(case)
    found = [("offer_accepted", "The offer is accepted", application["status"] != "approved"), ("conditions", "The offer’s conditions are ticked off", not open_conditions(application)),
        ("figures_verified", "Every settlement still to be paid is verified and up to date", all(verification_of(buyout) == "VERIFIED" for buyout in unpaid)), ("split_approved", "The split is the one that was approved", not drift_of(application, case)),
        ("creditors_paid", "Every creditor has confirmed full payment", bool(case["buyouts"]) and not unpaid)]
    if needs_booking(case):
        found.append(("booked", "The new loan is booked in the LMS", application.get("lmsSyncStatus") == "synced"))
    return [{"key": key, "label": label, "met": bool(met)} for key, label, met in found]


def require_paid(application):
    """Called inside the payout's own transaction: a payment can't be reversed between this check and the payout."""
    if not has_obligations(application["id"]):
        return
    lock_case(application["id"])
    waiting = payments_waiting(application)
    if waiting:
        fail(409, "Payout waits for confirmation of " + " and ".join(waiting) + ".", "settlement_incomplete")
    checked(application["id"])


def lms_hold(application):
    """The LMS pays a loan out whole, so a loan that settles others isn't booked there until their creditors are paid."""
    case = load_obligations(application["id"])
    unpaid = unpaid_buyouts(case)
    if settles_loans(case) and (unpaid or not case["buyouts"]):
        return "Booking in the LMS waits until the loans this one settles are paid" + (": " + ", ".join(map(name_of, unpaid)) if unpaid else "")
    return None


def require_no_payment(application):
    """Once money has moved for a case, it can't be withdrawn, declined or sent back: the payment is dealt with first.
    Called inside the change's own transaction, so a payment can't be started between this check and the change."""
    if not has_obligations(application["id"]):
        return
    lock_case(application["id"])
    if fetch_one("SELECT 1 AS found FROM loan_settlements WHERE application_id=%s AND status=ANY(%s) LIMIT 1", [application["id"], list(LIVE)]):
        fail(409, "A payment has been made or started on this case. Record it as failed or reversed first.", "settlement_started")


def lms_split(application):
    """The split as the LMS would get it, when the policy says the LMS understands one."""
    case = load_obligations(application["id"])
    if not case["policy"]["lms"]["sendSplit"] or not settles_loans(case):
        return {}
    split = split_of(application, case)
    return {"loan_purpose_type": case["purpose"], "additional_funds": float(split["additionalFunds"]), "settlements": [{"institution": buyout["institution"], "account": buyout["accountReference"], "loan": buyout["lmsReference"],
        "amount": float(buyout["verifiedSettlement"]), "paid": float(paid_to(buyout, case["settlements"]))} for buyout in case["buyouts"]]}


# ---------------------------------------------------------------------------
# Where it stands
# ---------------------------------------------------------------------------


def payment_stage(row):
    """Where one payment stands. `initiated` says only that somebody started it outside this system; money counts as
    moved once a second person has confirmed it against evidence."""
    if row["status"] in ("failed", "reversed"):
        return row["status"]
    if row["status"] == "initiated":
        return "awaiting_confirmation" if row["proofDocumentId"] else "initiated"
    return "reconciled" if row["reconciledAt"] else "confirmed_full" if row["status"] == "confirmed" else "confirmed_partial"


def settlement_stage(buyout, settlements):
    """The same for everything owed to one creditor."""
    mine = [row for row in settlements if row["buyoutId"] == buyout["id"]]
    if buyout["status"] == "settled":
        return "reconciled"
    if paid_in_full(buyout, settlements):
        return "confirmed_full"
    waiting = next((row for row in mine if row["status"] == "initiated"), None)
    if waiting:
        return payment_stage(waiting)
    if any(row["status"] in PAID for row in mine):
        return "confirmed_partial"
    return mine[-1]["status"] if mine else "pending"


def overdue_of(application, case):
    """Payments that should have been started or confirmed by now, by the days the rules give."""
    rules, found = case["policy"]["settlements"], []
    if not settles_loans(case) or application["status"] not in ("accepted", "disbursed"):
        return found
    for row in case["settlements"]:
        if row["status"] == "initiated" and row["initiatedAt"] < now() - dt.timedelta(days=rules["confirmWithinDays"]):
            found.append({"kind": "confirm", "id": row["id"], "label": row["beneficiary"], "since": row["initiatedAt"]})
    accepted = application.get("acceptedAt")
    if accepted and accepted < now() - dt.timedelta(days=rules["startWithinDays"]):
        found += [{"kind": "start", "id": buyout["id"], "label": name_of(buyout), "since": accepted} for buyout in unpaid_buyouts(case) if settlement_stage(buyout, case["settlements"]) in ("pending", "confirmed_partial", "failed", "reversed")]
    return found


def lifecycle(application, case, needs):
    """The stages of a buyout or clearance case. They are worked out from its rows, so they can't drift from them."""
    paid = [row for row in case["settlements"] if row["component"] == "settlement"]
    top_up = [row for row in case["settlements"] if row["component"] == "top_up"]
    waiting, decided = {entry["subject"] for entry in needs}, application["status"] in ("approved", "accepted", "disbursed")
    stages = [("APPLICATION_SUBMITTED", True)]
    if settles_loans(case):
        stages.append(("BUYOUT_INFORMATION_VERIFIED", bool(case["buyouts"]) and all(buyout["verificationStatus"] == "VERIFIED" for buyout in case["buyouts"])))
    if case["accounts"]:
        stages.append(("CLEARANCE_DOCUMENTS_VERIFIED", "account" not in waiting))
    stages += [("CREDIT_ASSESSMENT_COMPLETED", decided or application["status"] == "pending_approval"), ("APPROVED", decided)]
    if settles_loans(case):
        kinds = {settlement_stage(buyout, case["settlements"]) for buyout in case["buyouts"]}
        stages += [("SETTLEMENT_INITIATED", bool(kinds) and not kinds & {"pending", "failed", "reversed"}), ("SETTLEMENT_CONFIRMED", bool(kinds) and kinds <= {"confirmed_full", "reconciled"}), ("EXISTING_FACILITY_UPDATED", kinds == {"reconciled"})]
        if needs_booking(case):
            stages.append(("NEW_LOAN_BOOKED", application.get("lmsSyncStatus") == "synced"))
        if top_up or split_of(application, case)["additionalFunds"] > 0 and allows_top_up(case["purpose"], case["policy"]):
            stages.append(("TOP_UP_DISBURSED", any(row["status"] == "confirmed" for row in top_up)))
    # A payment that failed, was reversed or fell short stays in view until the creditor has the whole amount.
    trouble = [row["id"] for row in paid if row["status"] in ("failed", "reversed", "partial") and not any(buyout["id"] == row["buyoutId"] and paid_in_full(buyout, case["settlements"]) for buyout in case["buyouts"])]
    trouble += [row["id"] for row in top_up if row["status"] in ("failed", "reversed") and not any(other["status"] == "confirmed" for other in top_up)]
    return {"stages": [{"stage": stage, "done": done} for stage, done in stages], "needsReconciliation": trouble}


def reviews_of(application_id):
    return rows("obligation_reviews", application_id)


def assessments_of(application_id):
    return rows("affordability_assessments", application_id)
