"""The endpoints for loan buyouts, non-performing accounts, clearance letters and their payments
(docs/loan-buyouts.md). Django only: Node has none of them.

Each route checks who is asking, calls one service and keeps its audit entry in the same transaction, so neither is
ever stored without the other. People are told once that transaction has committed."""
import uuid

from django.db import transaction

from configuration.blob import delete_blobs, put_blob
from configuration.upload import check_upload, read_single_upload
from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.rbac import require_user
from core.security.client_ip import client_ip
from core.security._js import js_truthy, now_ms
from core.settings_store import get_setting
from staff.db import fetch_one
from staff.views.users import js_to_number
from workflow.runtime import case_workflow
from . import booking, buyouts, non_performing, reapprovals, settlements
from .buyout_math import amount_and_tenure
from .buyouts import name_of
from .eligibility import kwacha
from .evidence import hash_of
from .loan_policy import FILE_TYPES, UPLOAD_LIMIT_KB, policy_of
from .loan_purposes import PURPOSES, get_policy, purposes_for, switched_on
from .non_performing import accounts_of, describe, record_reported
from .obligation_notices import accounts_found, ask_to_verify, booking_decided, booking_recorded, letter_decided, origin_for, payment_confirmed, payment_failed, payment_started, quotation_decided, split_changed
from .obligation_views import CLOSED, READERS, applicant_view, split_view, staff_payment, staff_view
from .obligations import affordability_views, load_obligations, settles_loans, split_of
from .own_loans import loans_of_application, with_balance
from .preapproval import assert_not_held
from .products import build_products, obj, product_for
from .records import find_application, find_visible_application


# ---------------------------------------------------------------------------
# Shared by the routes
# ---------------------------------------------------------------------------


def require_open(application):
    if application["status"] in (*CLOSED, "disbursed"):
        fail(409, "This application is closed.", "invalid_state")
    return application


def worked_case(viewer, id):
    """A case this officer has taken, at a stage their role works on."""
    application = require_open(find_visible_application(viewer, id, change=True))
    assert_not_held(viewer, application)
    return application


def settling_case(viewer, id):
    """A case whose figures can still be checked: an open one, or a paid-out one where a payment came back and has to
    be made again on up-to-date figures."""
    paid_out = not application_is_open(viewer, id)
    application = find_visible_application(viewer, id) if paid_out else worked_case(viewer, id)
    if paid_out and viewer["role"] != "admin" and "cases.disburse" not in (viewer.get("permissions") or []):
        fail(403, "Only someone who pays loans out can change this after the payout.", "forbidden")
    return application


# Left out of the audit trail, which outlives the person's own records when they are erased. The row it names has them.
UNAUDITED = ("quotationHash", "fileHash", "proofHash", "confirmationHash", "updatedAt", "version", "accountReference", "accountKey", "facilityKey", "institutionContact", "bureau", "latest")


def note(request, viewer, application, action, detail=None, *, before=None, after=None):
    """The audit entry, with what changed. Called inside the change's own transaction."""
    changed = {key: value for key, value in (after or {}).items() if key not in UNAUDITED and value != (before or {}).get(key)}
    record_audit(request=request, actor=viewer, action=f"application.{action}", entity_type="application", entity_id=application["id"],
        detail={"reference": application["reference"], **(detail or {}), **({"before": {key: before.get(key) for key in changed} if before else None, "after": changed} if after else {})})


def with_file(request, application, viewer, *, doc_type, label, allowed, limit_kb, work, source=None):
    """Stores one uploaded file as a document of the case and gives its id and hash to `work`, in one transaction. The file goes
    again if anything is refused. `label` can use the form's fields, and so can `work`."""
    uploaded = read_single_upload(request)
    fields, file = uploaded["fields"], uploaded["file"]
    check_upload(file["data"], list(allowed))
    if file["size"] > limit_kb * 1024:
        fail(413, f"That file is too large. Upload a file of {limit_kb} KB or less.", "file_too_large")
    # A name of its own: the store replaces a file of the same name, which would lose the evidence already there.
    stored = put_blob(f"applications/{application['id']}/{doc_type}-{uuid.uuid4().hex}-{file['filename']}", file["data"], contentType=file["contentType"])
    try:
        with transaction.atomic():
            buyouts.lock_case(application["id"])
            document = fetch_one("""INSERT INTO application_documents(application_id,slot,doc_type,label,pathname,url,filename,content_type,size,source,uploaded_by)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""", [application["id"], f"{doc_type}.{now_ms()}", doc_type, label, stored["pathname"], stored["url"], file["filename"], file["contentType"], file["size"],
                source or ("applicant" if viewer["role"] == "customer" else "staff"), viewer["id"]])
            return work(document["id"], fields, hash_of(file["data"]))
    except Exception:
        delete_blobs([stored])
        raise


def new_quotation(request, viewer, application, buyout_id):
    buyout = buyouts.buyout_of(application["id"], buyout_id)
    def work(document_id, fields, file_hash):
        before, after = buyouts.attach_quotation(viewer, application, buyout["id"], document_id, fields, policy_of(application["id"]), file_hash)
        note(request, viewer, application, "quotation_uploaded", {"buyoutId": buyout["id"]}, before=before, after=after)
    with_file(request, application, viewer, doc_type="settlementQuotation", label=f"Settlement quotation, {buyout['institution']}", allowed=FILE_TYPES, limit_kb=UPLOAD_LIMIT_KB, work=work)
    ask_to_verify(application, f"A settlement quotation from {name_of(buyout)}", origin_for(request), but=viewer)


def new_letter(request, viewer, application, account_id):
    account, rules = non_performing.account_of(application["id"], account_id), policy_of(application["id"])["clearanceLetters"]
    def work(document_id, fields, file_hash):
        before, letter = non_performing.add_letter(viewer, application, account["id"], document_id, fields, file_hash)
        note(request, viewer, application, "clearance_letter_replaced" if before else "clearance_letter_uploaded", {"accountId": account["id"], "replaces": obj(before).get("id")}, after=letter)
    with_file(request, application, viewer, doc_type="clearanceLetter", label=f"Clearance letter, {describe(account)}", allowed=rules["fileTypes"], limit_kb=rules["maximumFileKb"], work=work)
    ask_to_verify(application, f"A clearance letter for {describe(account)}", origin_for(request), but=viewer)


# ---------------------------------------------------------------------------
# The applicant
# ---------------------------------------------------------------------------


@documented("GET", "/api/v1/me/applications/{id}/obligations")
def my_obligations(request, id):
    return applicant_view(find_visible_application(require_user(request, roles=["customer"]), id))


@documented("POST", "/api/v1/me/applications/{id}/buyouts/{buyoutId}/quotation")
def my_quotation(request, id, buyoutId):
    viewer = require_user(request, roles=["customer"])
    application = require_open(find_visible_application(viewer, id))
    new_quotation(request, viewer, application, buyoutId)
    return applicant_view(application)


@documented("POST", "/api/v1/me/applications/{id}/non-performing-accounts/{accountId}/letters")
def my_letter(request, id, accountId):
    viewer = require_user(request, roles=["customer"])
    application = require_open(find_visible_application(viewer, id))
    new_letter(request, viewer, application, accountId)
    return applicant_view(application)


# ---------------------------------------------------------------------------
# The case: purpose, loans and accounts
# ---------------------------------------------------------------------------


@documented("GET", "/api/v1/applications/{id}/obligations")
def read_obligations(request, id):
    viewer = require_user(request, any_permission=READERS)
    application = find_visible_application(viewer, id)
    product = product_for(application, build_products(get_setting("products")))
    return {**staff_view(viewer, application), "purposes": [{"key": key, "label": PURPOSES[key]["label"]} for key in purposes_for(product, get_policy())]}


@documented("PUT", "/api/v1/applications/{id}/purpose")
def change_purpose(request, id):
    viewer = require_user(request, permission="cases.work")
    application = worked_case(viewer, id)
    product = product_for(application, build_products(get_setting("products")))
    with transaction.atomic():
        before, after = buyouts.change_purpose(viewer, application, body(request), get_policy(), product)
        note(request, viewer, application, "purpose_changed", before=before, after=after)
    return staff_view(viewer, application)


@documented("GET", "/api/v1/applications/{id}/own-loans")
def read_own_loans(request, id):
    """What an officer can choose from when adding one of our own loans. It stores nothing."""
    viewer = require_user(request, permission="cases.work")
    application = find_visible_application(viewer, id)
    policy = policy_of(application["id"])
    return {"loans": [with_balance(loan, policy) for loan in loans_of_application(application, policy)]}


@documented("POST", "/api/v1/applications/{id}/buyouts")
def add_buyout(request, id):
    viewer = require_user(request, permission="cases.work")
    application = worked_case(viewer, id)
    with transaction.atomic():
        _, buyout = buyouts.add_loan(viewer, application, body(request), policy_of(application["id"]))
        note(request, viewer, application, "buyout_added", {"buyoutId": buyout["id"]}, after=buyout)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/buyouts/{buyoutId}/quotation")
def add_quotation(request, id, buyoutId):
    viewer = require_user(request, any_permission=["cases.work", "cases.disburse"])
    application = settling_case(viewer, id)
    new_quotation(request, viewer, application, buyoutId)
    return staff_view(viewer, application)


@documented("PUT", "/api/v1/applications/{id}/buyouts/{buyoutId}/figures")
def record_figures(request, id, buyoutId):
    viewer = require_user(request, any_permission=["cases.work", "cases.disburse"])
    application = settling_case(viewer, id)
    with transaction.atomic():
        before, after = buyouts.record_figures(viewer, application, buyoutId, body(request))
        note(request, viewer, application, "settlement_figures_recorded", {"buyoutId": after["id"]}, before=before, after=after)
    ask_to_verify(application, f"The LMS figures for {name_of(after)}", origin_for(request), but=viewer)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/buyouts/{buyoutId}/decision")
def decide_buyout(request, id, buyoutId):
    viewer = require_user(request, permission="obligations.verify")
    application = find_visible_application(viewer, id)
    if application["status"] != "disbursed":  # a payment that came back is made again on figures checked again
        require_open(application)
    with transaction.atomic():
        before, after = buyouts.decide_buyout(viewer, application, buyoutId, body(request), policy_of(application["id"]))
        note(request, viewer, application, "settlement_verification", {"buyoutId": after["id"], "decision": after["verificationStatus"]}, before=before, after=after)
    quotation_decided(application, after, origin_for(request), by=viewer)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/buyouts/{buyoutId}/release")
def release_buyout(request, id, buyoutId):
    viewer = require_user(request, permission="cases.work")
    application = worked_case(viewer, id)
    with transaction.atomic():
        before, after = buyouts.release_buyout(viewer, application, buyoutId, body(request).get("reason"))
        note(request, viewer, application, "buyout_released", {"buyoutId": after["id"]}, before=before, after=after)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/buyouts/{buyoutId}/close")
def close_buyout(request, id, buyoutId):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before, after = buyouts.close_buyout(viewer, application, buyoutId, body(request), policy_of(application["id"]))
        note(request, viewer, application, "facility_settled", {"buyoutId": after["id"], "facility": after["facilityApplicationId"]}, before=before, after=after)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/non-performing-accounts")
def add_account(request, id):
    """With an account in the body, declares it. Without one, looks at the latest stored report again: it asks the
    bureau nothing."""
    viewer = require_user(request, permission="cases.work")
    application, value, policy = worked_case(viewer, id), body(request), get_policy()
    if not switched_on(policy):
        fail(409, "Non-performing accounts aren’t tracked in this workspace yet. An administrator can switch it on.", "purpose_unavailable")
    if value:
        with transaction.atomic():
            buyouts.lock_case(application["id"])
            account = non_performing.add_account(application["id"], non_performing.read_account(value))
            buyouts.add_event(application_id=application["id"], actor=viewer, type="bureau_account", message=f"Account added: {describe(account)}")
            note(request, viewer, application, "bureau_account_added", {"accountId": account["id"]}, after=account)
    else:
        with transaction.atomic():
            found = record_reported(application, policy)
            note(request, viewer, application, "bureau_accounts_checked", {"found": len(found), "tracked": len(accounts_of(application["id"]))})
        accounts_found(application, found, origin_for(request))
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/non-performing-accounts/{accountId}/letters")
def add_letter(request, id, accountId):
    viewer = require_user(request, permission="cases.work")
    application = worked_case(viewer, id)
    new_letter(request, viewer, application, accountId)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/non-performing-accounts/{accountId}/assessment")
def assess_account(request, id, accountId):
    viewer = require_user(request, permission="cases.work")
    application = worked_case(viewer, id)
    with transaction.atomic():
        before, after = non_performing.assess_account(viewer, application, accountId, body(request))
        note(request, viewer, application, "bureau_account_assessed", {"accountId": after["id"]}, before=before, after=after)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/clearance-letters/{letterId}/decision")
def decide_letter(request, id, letterId):
    viewer = require_user(request, permission="obligations.verify")
    application = require_open(find_visible_application(viewer, id))
    with transaction.atomic():
        before, after, account = non_performing.decide_letter(viewer, application, letterId, body(request), policy_of(application["id"]))
        note(request, viewer, application, "clearance_letter_verification", {"letterId": after["id"], "accountId": account["id"], "decision": after["status"]}, before=before, after=after)
    letter_decided(application, account, after, origin_for(request), by=viewer)
    return staff_view(viewer, application)


@documented("GET", "/api/v1/applications/{id}/affordability")
def preview_affordability(request, id):
    """The sums approval will use, for an amount and tenure to try. It stores nothing."""
    viewer = require_user(request, any_permission=READERS[:3])
    application, query = find_visible_application(viewer, id), request.search_params
    asked, figures = dict(zip(("amount", "tenure"), amount_and_tenure(application))), {}
    for key in asked:
        figures[key] = js_to_number(query.get(key)) if query.get(key) else float(asked[key])
        if not 0 < figures[key] <= 1e9 or key == "tenure" and (not figures[key].is_integer() or figures[key] > 600):
            fail(400, "Enter an amount in kwacha and a tenure in whole months.", "invalid_amount", {"field": key})
    case = load_obligations(application["id"])
    return {"affordability": affordability_views(application, case, amount=figures["amount"], tenure=int(figures["tenure"])), "split": split_view(application, case, split_of(application, case, figures["amount"])) if settles_loans(case) else None}


# ---------------------------------------------------------------------------
# The rules a case follows, and approving a changed split
# ---------------------------------------------------------------------------


@documented("POST", "/api/v1/applications/{id}/policy")
def use_current_rules(request, id):
    viewer = require_user(request, permission="cases.decide")
    application = require_open(find_visible_application(viewer, id))
    with transaction.atomic():
        before, after = buyouts.use_current_rules(viewer, application, body(request))
        note(request, viewer, application, "policy_changed", before=before, after=after)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/reapprovals")
def ask_reapproval(request, id):
    viewer = require_user(request, any_permission=["cases.work", "cases.disburse"])
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        row = reapprovals.ask(viewer, application, body(request))
        note(request, viewer, application, "split_reapproval_asked", {"reapprovalId": row["id"], "before": row["before"], "proposed": row["proposed"], "reason": row["reason"]})
    split_changed(application, row, origin_for(request), by=viewer)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/reapprovals/{reapprovalId}/decision")
def decide_reapproval(request, id, reapprovalId):
    viewer = require_user(request, permission="cases.decide")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before, after = reapprovals.decide(viewer, application, reapprovalId, body(request))
        note(request, viewer, application, "split_reapproval_decided", {"reapprovalId": after["id"], "decision": after["status"]}, before=before, after=after)
    split_changed(application, after, origin_for(request), by=viewer)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/me/applications/{id}/reapprovals/{reapprovalId}/answer")
def answer_reapproval(request, id, reapprovalId):
    viewer = require_user(request, roles=["customer"])
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before, after = reapprovals.answer(viewer, application, reapprovalId, body(request).get("accept"), client_ip(request))
        note(request, viewer, application, "split_reapproval_answered", {"reapprovalId": after["id"], "answer": after["status"]}, before=before, after=after)
    split_changed(application, after, origin_for(request), by=viewer)
    return applicant_view(application)


@documented("POST", "/api/v1/applications/{id}/reopen-approval")
def reopen_approval(request, id):
    viewer = require_user(request, permission="cases.decide")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before, after = reapprovals.reopen(viewer, application, body(request))
        note(request, viewer, application, "approval_reopened", {"approved": before["approved"]}, before=before, after=after)
    return staff_view(viewer, find_application(application["id"]))


# ---------------------------------------------------------------------------
# Booking in the LMS by hand
# ---------------------------------------------------------------------------


@documented("POST", "/api/v1/applications/{id}/lms/bookings")
def record_booking(request, id):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    made = []
    def work(document_id, fields, file_hash):
        made.append(booking.record(viewer, application, document_id, fields, file_hash))
        note(request, viewer, application, "lms_booking_recorded", {"bookingId": made[0]["id"], "lmsReference": made[0]["lmsReference"]}, after=made[0])
    with_file(request, application, viewer, doc_type="settlementEvidence", label="Evidence of the LMS booking", allowed=FILE_TYPES, limit_kb=UPLOAD_LIMIT_KB, work=work, source="system")
    booking_recorded(application, made[0], origin_for(request), by=viewer)
    return staff_view(viewer, find_application(application["id"]))


@documented("POST", "/api/v1/applications/{id}/lms/bookings/{bookingId}/decision")
def decide_booking(request, id, bookingId):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before, after = booking.decide(viewer, application, bookingId, body(request))
        note(request, viewer, application, f"lms_booking_{after['status']}", {"bookingId": after["id"], "lmsReference": after["lmsReference"]}, before=before, after=after)
    booking_decided(application, after, origin_for(request), by=viewer)
    return staff_view(viewer, find_application(application["id"]))


# ---------------------------------------------------------------------------
# Payments
# ---------------------------------------------------------------------------


@documented("POST", "/api/v1/applications/{id}/settlements")
def start_payment(request, id):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id, change=application_is_open(viewer, id))
    with transaction.atomic():
        row, buyout, created = settlements.start_payment(viewer, application, body(request))
        if created:
            note(request, viewer, application, "settlement_started", {"settlementId": row["id"], "component": row["component"]}, after=row)
    if created:
        payment_started(application, row, buyout, origin_for(request), by=viewer)
    return {**staff_view(viewer, find_application(application["id"])), "payment": staff_payment(row), "duplicate": not created}


def application_is_open(viewer, id):
    """A paid-out loan has no stage to work on, but a payment that came back must be made again."""
    return find_visible_application(viewer, id)["status"] != "disbursed"


@documented("POST", "/api/v1/applications/{id}/settlements/{settlementId}/documents")
def add_evidence(request, id, settlementId):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    kind = request.search_params.get("kind")
    if kind not in settlements.EVIDENCE:
        fail(400, "Choose proof of payment or the creditor’s settlement confirmation.", "invalid_input")
    row = settlements.settlement_of(application["id"], settlementId)
    def work(document_id, fields, file_hash):
        after = settlements.attach_evidence(viewer, application, row["id"], kind, document_id, file_hash)
        note(request, viewer, application, "settlement_evidence_added", {"settlementId": row["id"], "kind": kind}, before=row, after=after)
    with_file(request, application, viewer, doc_type="settlementEvidence", label=f"{settlements.EVIDENCE[kind][2]}, {row['beneficiary']}", allowed=FILE_TYPES, limit_kb=UPLOAD_LIMIT_KB, work=work, source="system")
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/settlements/{settlementId}/confirm")
def confirm_payment(request, id, settlementId):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before = settlements.settlement_of(application["id"], settlementId)
        row, buyout, changed = settlements.confirm_payment(viewer, application, settlementId, body(request), policy_of(application["id"]))
        if changed:
            note(request, viewer, application, "settlement_confirmed" if buyout else "top_up_paid", {"settlementId": row["id"], "component": row["component"]}, before=before, after=row)
    if changed:
        payment_confirmed(application, row, buyout, origin_for(request), by=viewer)
        if buyout and settlements.all_creditors_paid(application["id"]):
            book_in_lms(find_application(application["id"]), viewer)
    return staff_view(viewer, application)


def book_in_lms(application, viewer):
    """The hand-off that waited for the creditors, at a stage that has one."""
    from workflow.action_routes import hand_to_lms
    if application["lmsSyncStatus"] in ("waiting", "not_configured") and js_truthy(case_workflow(application)["state"].get("handToLms")):
        hand_to_lms(application, viewer)


@documented("POST", "/api/v1/applications/{id}/settlements/{settlementId}/fail")
def fail_payment(request, id, settlementId):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before = settlements.settlement_of(application["id"], settlementId)
        row, buyout, changed = settlements.fail_payment(viewer, application, settlementId, body(request))
        if changed:
            note(request, viewer, application, f"settlement_{row['status']}", {"settlementId": row["id"], "component": row["component"], "amount": kwacha(float(row["amount"]))}, before=before, after=row)
    if changed:
        payment_failed(application, row, buyout, origin_for(request), by=viewer)
    return staff_view(viewer, application)


@documented("POST", "/api/v1/applications/{id}/settlements/{settlementId}/reconcile")
def reconcile_payment(request, id, settlementId):
    viewer = require_user(request, permission="cases.disburse")
    application = find_visible_application(viewer, id)
    with transaction.atomic():
        before, after = settlements.reconcile_top_up(viewer, application, settlementId, body(request), policy_of(application["id"]))
        note(request, viewer, application, "top_up_reconciled", {"settlementId": after["id"]}, before=before, after=after)
    return staff_view(viewer, application)


ROUTES = [
    ("GET", "/me/applications/:id/obligations", my_obligations),
    ("POST", "/me/applications/:id/reapprovals/:reapprovalId/answer", answer_reapproval),
    ("POST", "/me/applications/:id/buyouts/:buyoutId/quotation", my_quotation),
    ("POST", "/me/applications/:id/non-performing-accounts/:accountId/letters", my_letter),
    ("GET", "/applications/:id/obligations", read_obligations),
    ("PUT", "/applications/:id/purpose", change_purpose),
    ("GET", "/applications/:id/own-loans", read_own_loans),
    ("POST", "/applications/:id/buyouts", add_buyout),
    ("POST", "/applications/:id/buyouts/:buyoutId/quotation", add_quotation),
    ("PUT", "/applications/:id/buyouts/:buyoutId/figures", record_figures),
    ("POST", "/applications/:id/buyouts/:buyoutId/decision", decide_buyout),
    ("POST", "/applications/:id/buyouts/:buyoutId/release", release_buyout),
    ("POST", "/applications/:id/buyouts/:buyoutId/close", close_buyout),
    ("POST", "/applications/:id/non-performing-accounts", add_account),
    ("POST", "/applications/:id/non-performing-accounts/:accountId/letters", add_letter),
    ("POST", "/applications/:id/non-performing-accounts/:accountId/assessment", assess_account),
    ("POST", "/applications/:id/clearance-letters/:letterId/decision", decide_letter),
    ("GET", "/applications/:id/affordability", preview_affordability),
    ("POST", "/applications/:id/policy", use_current_rules),
    ("POST", "/applications/:id/reapprovals", ask_reapproval),
    ("POST", "/applications/:id/reapprovals/:reapprovalId/decision", decide_reapproval),
    ("POST", "/applications/:id/reopen-approval", reopen_approval),
    ("POST", "/applications/:id/lms/bookings", record_booking),
    ("POST", "/applications/:id/lms/bookings/:bookingId/decision", decide_booking),
    ("POST", "/applications/:id/settlements", start_payment),
    ("POST", "/applications/:id/settlements/:settlementId/documents", add_evidence),
    ("POST", "/applications/:id/settlements/:settlementId/confirm", confirm_payment),
    ("POST", "/applications/:id/settlements/:settlementId/fail", fail_payment),
    ("POST", "/applications/:id/settlements/:settlementId/reconcile", reconcile_payment),
]
