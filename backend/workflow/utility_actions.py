"""Actions that work within a stage rather than taking one graph edge."""
from core.http import fail
from core.security._js import iso_string, js_string, js_truthy
from core.security.otp import check_otp
from staff.db import execute, fetch_one, is_uuid, now
from staff.inputs import text
from applications.conditions import parse_conditions
from applications.crb_usable import credit_report_check, require_usable_report
from applications.customer import vocabulary
from applications.documents import requestable_slots
from applications.eligibility import format_number, price_loan
from applications.offer_documents import date_value
from applications.partners import ACTIVE_STAGES
from applications.products import obj, product_for
from applications.records import application_row
from applications.stage_documents import outstanding_documents, stage_documents_of
from applications.terms import check_terms, default_terms, summarize_terms
from .action_helpers import left_route, progress_without, reason, require_assignment_range, require_case, stage_assignees, step_name, terms
from .case_view import later_states, offer_approval, offer_target_of, route_blocker
from .definition import state_by_id
from .graph_actions import record_appraisal
from .runtime import case_holder, claiming_branch, entry_changes, legal_holder_of, legal_only, sees_branch, works_on, works_on_stage


def require_status(application, allowed, message):
    if application["status"] not in allowed:
        fail(409, message, "invalid_state")


def issue_offer(viewer, application, input, ctx, context):
    require_case(viewer, "offers.issue")
    blocker = route_blocker(viewer, application, ctx["flow"])
    if blocker:
        four_eyes = blocker.startswith("A different person")
        fail(403 if four_eyes else 409, blocker, "four_eyes" if four_eyes else "invalid_state")
    report_id = require_usable_report(application)["reportId"]
    settings = ctx["settings"]
    product = product_for(application, settings["products"])
    approved = terms(application, input, settings)
    cap = obj(product.get("preApproval")).get("maxAmount")
    if cap and approved["amount"] > cap:
        fail(400, f"The pre-approved limit is K{format_number(cap)}.", "invalid_amount")
    from applications.obligations import require_ready_to_approve  # it imports the case view
    require_ready_to_approve(viewer, application, approved)
    pre_approval = application["preApproval"]
    partner, mou = pre_approval.get("partnerName"), pre_approval.get("mouReference")
    conditions = text(input.get("conditions"), 2000) or None
    rationale = f"Pre-approved under the {partner} MoU" + (f" ({mou})" if mou else "") + f"; employment confirmed by {obj(pre_approval.get('partnerDecision')).get('byName') or partner}."
    record_appraisal(application, viewer, kind="decision", verdict="approve", **approved, conditions=conditions, rationale=rationale)
    target = offer_target_of(ctx["flow"]["definition"], application)
    entry = entry_changes(ctx["flow"], application, target["id"], settings)
    changes = {**entry["changes"], "decided_at": now(), "approved_amount": approved["amount"], "approved_tenure": approved["tenure"], "assigned_officer": application.get("assignedOfficer") or viewer["id"],
        "checks": {**obj(application.get("checks")), "conditions": parse_conditions(conditions)}, "pre_approval": {**pre_approval, "stage": "issued", "issued": {"by": viewer["id"], "byName": viewer["name"], "at": iso_string(now())}}}
    if approved["amount"] != application["amount"] or approved["tenure"] != application["tenure"]:
        price = price_loan(approved["amount"], approved["tenure"], product)
        changes.update({"total_repayable": price["total"], "monthly_instalment": price["monthly"]})
    description = f"K{format_number(approved['amount'])} over {format_number(approved['tenure'])} months"
    return {"changes": changes, "event": {"type": "decision", "message": f"Offer issued: {description}, pre-approved under the {partner} MoU" + (f". Conditions: {conditions}" if conditions else ""), "visible_to_customer": True},
        "kind": "issue_offer", "decided": "approved", "approved": True, "handToLms": js_truthy(target.get("handToLms")), "enteredOffer": True, "auditDetail": {"creditReportId": report_id}, "notify": {"headline": "Your loan has been approved", "body": f"Good news: your application has been approved for {description}. Sign in to review and accept the offer within {settings['offers']['expiryDays']} days."}}


def leave_pre_approval(viewer, application, input, ctx, context):
    require_case(viewer, "offers.issue")
    if obj(application.get("preApproval")).get("stage") not in ACTIVE_STAGES:
        fail(409, "This case isn’t on the pre-approval route.", "invalid_state")
    why = reason(input.get("rationale") if input.get("rationale") is not None else input.get("reason"), "Say why it needs the full review.")
    refusal = credit_report_check(application)["refusal"]
    return {"changes": {"pre_approval": left_route(application, why, viewer)}, "event": {"type": "status", "message": f"Taken off the pre-approval route for the usual review: {why}"},
        "auditDetail": {"creditReport": refusal} if refusal else {}}  # whether the credit report would have allowed the offer, for the audit only


def assign(viewer, application, input, ctx, context):
    if ctx["state"]["type"] == "final":
        fail(409, "This case is closed.", "invalid_state")
    officer_id = input.get("officerId") or viewer["id"]
    require_case(viewer, "cases.work" if officer_id == viewer["id"] else "cases.assign")
    person = application_row(fetch_one("SELECT * FROM users WHERE id=%s LIMIT 1", [officer_id]))
    if not person or person["status"] != "active":
        fail(400, "Choose an active member of staff.", "invalid_officer")
    require_assignment_range(person, application)
    branch = application.get("branchId") or claiming_branch(viewer, application, "assign") or (person.get("branchId") if person["role"] != "admin" else None)
    if not sees_branch(person, branch):
        fail(400, f"{person['name']} works at another branch and can’t see this case.", "invalid_officer")
    if officer_id == viewer["id"]:
        if not works_on(viewer, ctx["state"]):
            fail(403, f"Your role doesn’t work on “{step_name(ctx['state'])}”.", "forbidden")
    elif not any(entry["id"] == person["id"] for entry in stage_assignees(application, state=ctx["state"], branch_id=branch)["people"]):
        fail(400, f"{person['name']} can’t act on “{step_name(ctx['state'])}” for this case. Choose someone who works on this stage.", "invalid_officer")
    return {"changes": {"assigned_officer": person["id"], "state_assignee": person["id"], **({"branch_id": branch} if not application.get("branchId") and branch else {})}, "event": {"type": "assignment", "message": f"{viewer['name']} took the case" if person["id"] == viewer["id"] else f"Assigned to {person['name']}"}}


def take(viewer, application, input, ctx, context):
    state = ctx["state"]
    if state["type"] == "final":
        fail(409, "This case is closed.", "invalid_state")
    if legal_only(viewer) and works_on_stage(viewer, state, ctx["flow"]["definition"]):
        holder = legal_holder_of(application)
        if holder and holder != viewer["id"]:
            fail(409, "Someone else has taken the legal checks here.", "taken")
        return {"changes": {"checks": {**obj(application.get("checks")), "legalHolder": {"id": viewer["id"], "state": application["state"]}}}, "event": {"type": "assignment", "message": f"{viewer['name']} took the legal checks ({step_name(state)})"}}
    if not works_on(viewer, state):
        fail(403, f"Your role doesn’t work on “{step_name(state)}”.", "forbidden")
    holder = case_holder(application, state)
    if holder and holder != viewer["id"]:
        fail(409, "Someone else has taken this case here.", "taken")
    require_assignment_range(viewer, application)
    return {"changes": {"state_assignee": viewer["id"], "assigned_officer": application.get("assignedOfficer") or viewer["id"]}, "event": {"type": "assignment", "message": f"{viewer['name']} took the case ({step_name(state)})"}}


def request_info(viewer, application, input, ctx, context):
    require_case(viewer, "cases.work")
    if not ctx["state"].get("askApplicant") or application["status"] == "info_requested":
        fail(409, "Information can only be requested while a case is being reviewed.", "invalid_state")
    wanted = [js_string(value) for value in input["documents"]] if isinstance(input.get("documents"), list) else []
    documents = [{"slot": entry["slot"], "label": entry["label"]} for entry in requestable_slots(product_for(application, ctx["settings"]["products"]), application.get("data")) if entry["slot"] in wanted]
    message = "Please send a new copy of: " + ", ".join(entry["label"] for entry in documents) + "." if documents and not text(input.get("message"), 2000) else reason(input.get("message"), "Say what the applicant needs to send or explain.")
    return {"changes": {"status": "info_requested", "info_request": {"message": message, "documents": documents, "requestedBy": viewer["name"], "requestedAt": iso_string(now())}}, "event": {"type": "info_request", "message": message, "visible_to_customer": True}, "notify": {"headline": "We need something from you", "body": f"Please send us the following so we can continue with your application: {message}"}}


def save_terms(viewer, application, input, ctx, context):
    require_case(viewer, "cases.work")
    if ctx["state"].get("work") != "terms":
        fail(409, "The loan terms are set at the appraisal stage.", "invalid_state")
    product = product_for(application, ctx["settings"]["products"])
    source = input["terms"] if isinstance(input.get("terms"), (dict, list)) else default_terms(product, application)
    checked = check_terms(source, product)
    if checked["errors"]:
        fail(400, "Check the loan terms.", "invalid_terms", {"errors": checked["errors"]})
    terms = checked["terms"]
    summary = summarize_terms(terms)
    return {"changes": {"terms": {**terms, "summary": summary, "savedBy": viewer["id"], "savedByName": viewer["name"], "savedAt": iso_string(now())}},
        "event": {"type": "note", "message": f"Loan terms saved: K{format_number(terms['amount'])} over {format_number(terms['tenure'])} months, {format_number(terms['annualRate'])}% a year ({'reducing balance' if terms['calculation'] == 'reducing' else 'flat'}), {summary['periods']} instalments of K{format_number(summary['instalment'])}"},
        "auditDetail": {"amount": terms["amount"], "tenure": terms["tenure"]}}


def cancel_request(viewer, application, input, ctx, context):
    require_case(viewer, "cases.work")
    require_status(application, ("info_requested",), "Nothing is waiting on the applicant.")
    why = text(input.get("reason"), 500)
    return {"changes": {"status": ctx["flow"]["analysis"]["categories"][ctx["state"]["id"]], "info_request": None}, "event": {"type": "info_request", "message": "Request to the applicant withdrawn" + (f": {why}" if why else ""), "customerMessage": "We no longer need anything from you for now.", "visible_to_customer": True}}


def check(viewer, application, input, ctx, context):
    require_case(viewer, "cases.work")
    listed = [*(ctx["state"].get("requiredChecks") or []), *[key for action in ctx["state"].get("actions") or [] for key in obj(action.get("options")).get("checks") or []]]
    if application["status"] not in ("submitted", "in_review", "info_requested") and input.get("check") not in listed:
        fail(409, "The checklist is locked once a recommendation is made.", "invalid_state")
    item = next((check for check in ctx["flow"]["definition"].get("checklist") or [] if check["key"] == input.get("check")), None)
    if not item:
        fail(400, "Unknown check.", "invalid_input")
    done, note = js_truthy(input.get("done")), text(input.get("note"), 500)
    return {"changes": {"checks": {**obj(application.get("checks")), input["check"]: {"done": done, "note": note, "by": viewer["name"], "at": iso_string(now())}}}, "event": {"type": "check", "message": f"{item['label']}: {'done' if done else 'reopened'}" + (f" ({note})" if note else "")}}


def record_acceptance(viewer, application, input, ctx, context):
    require_case(viewer, "offers.record")
    if ctx["state"]["type"] != "offer":
        fail(409, "There is no offer waiting to be accepted.", "invalid_state")
    if application.get("offerExpiresAt") and date_value(application["offerExpiresAt"]) < now():
        fail(409, "This offer has expired.", "offer_expired")
    if not context.get("codeVerified"):
        code = text(input.get("code"), 12)
        if not code:
            fail(400, "Enter the code the customer received by email.", "invalid_input")
        error = check_otp(email=application["applicantEmail"], code=code, purpose="offer")
        if error:
            fail(error["status"], error["message"].replace("The code entered", "The customer’s code"), "invalid_code")
    signature = application_row(fetch_one("SELECT * FROM signatures WHERE id=%s AND application_id=%s LIMIT 1", [input["signatureId"], application["id"]])) if ctx["settings"]["offers"].get("requireSignature") and is_uuid(input.get("signatureId")) else None
    if ctx["settings"]["offers"].get("requireSignature") and not signature:
        fail(400, "The customer needs to sign the offer first.", "signature_required")
    entry = entry_changes(ctx["flow"], application, ctx["state"]["offer"]["onAccept"], ctx["settings"])
    return {"changes": {**entry["changes"], "accepted_at": now()}, "event": {"type": "status", "message": f"Offer accepted and signed by {signature['signerName']}, in person with {viewer['name']}" if signature else f"Offer accepted by the customer, recorded by {viewer['name']}", "visible_to_customer": True}, "accepted": True, "handToLms": js_truthy(entry["target"].get("handToLms")), "consumeOtpFor": application["applicantEmail"]}


def approve_offer(viewer, application, input, ctx, context):
    require_case(viewer, "offers.record")
    if ctx["state"]["type"] != "offer":
        fail(409, "There is no offer waiting here.", "invalid_state")
    outstanding = outstanding_documents(application, ctx["state"], ctx["settings"]["documentKinds"], ctx["flow"]["definition"])
    approval = offer_approval(application, ctx["state"], ctx["flow"]["definition"], outstanding)
    if approval["expired"]:
        fail(409, "This offer has expired.", "offer_expired")
    if approval["offerLetter"]:
        fail(409, "This stage sends the offer letter: the customer accepts it (or record their acceptance).", "invalid_state")
    if outstanding:
        fail(409, "These documents must be signed or received first: " + ", ".join(outstanding) + ".", "documents_outstanding")
    signed_names = [document["label"] for document in stage_documents_of(application["id"]) if document["done"]]
    entry = entry_changes(ctx["flow"], application, ctx["state"]["offer"]["onAccept"], ctx["settings"])
    amount, tenure = (application.get(approved) if application.get(approved) is not None else application[key] for approved, key in (("approvedAmount", "amount"), ("approvedTenure", "tenure")))
    version = f"offer:K{js_string(amount)}x{js_string(tenure)}m:total K{js_string(application['totalRepayable'])}" + (":signed " + ", ".join(signed_names) if signed_names else "")
    execute("INSERT INTO consents(application_id,type,granted,notice_version,method,captured_by,ip) VALUES (%s,'offer',true,%s,'staff_approved',%s,NULL)", [application["id"], version, viewer["id"]])
    return {"changes": {**entry["changes"], "accepted_at": now()}, "event": {"type": "status", "message": f"Offer approved by {viewer['name']}" + (" (signed: " + ", ".join(signed_names) + ")" if signed_names else ""), "visible_to_customer": True}, "accepted": True, "handToLms": js_truthy(entry["target"].get("handToLms"))}


def withdraw(viewer, application, input, ctx, context):
    require_case(viewer, "offers.record")
    require_status(application, vocabulary()["withdrawable"], "This application can no longer be withdrawn.")
    from applications.obligations import require_no_payment  # it imports the case view
    require_no_payment(application)
    why = reason(input.get("reason"), "Note why the customer is withdrawing.")
    entry = entry_changes(ctx["flow"], application, "withdrawn", ctx["settings"])
    return {"changes": {**entry["changes"], "withdrawn_at": now(), "closed_reason": why}, "event": {"type": "status", "message": f"Withdrawn at the customer’s request: {why}", "customerMessage": "The application was withdrawn at your request.", "visible_to_customer": True}}


def note(viewer, application, input, ctx, context):
    require_case(viewer, "applications.note")
    return {"changes": {}, "event": {"type": "note", "message": reason(input.get("message"), "Write the note.")}}


def reopen_stage(viewer, application, input, ctx, context):
    require_case(viewer, "cases.work")
    stage = state_by_id(ctx["flow"]["definition"], input.get("stage"))
    if not stage or not obj(obj(application.get("stageProgress")).get(stage["id"])).get("done"):
        fail(400, "This stage isn’t done.", "invalid_input")
    phases = ctx["flow"]["analysis"]["phases"]
    if phases.get(stage["id"]) != phases.get(ctx["state"]["id"]) or ctx["state"]["id"] not in later_states(ctx["flow"]["definition"], stage["id"], application["loanType"]):
        fail(409, "This part of the flow is over; the stage can no longer be reopened.", "invalid_state")
    why = reason(input.get("reason"), "Say why the stage is being reopened.")
    entry = entry_changes(ctx["flow"], application, stage["id"], ctx["settings"])
    return {"changes": {**entry["changes"], "status": "info_requested" if application["status"] == "info_requested" else entry["changes"]["status"], "stage_progress": progress_without(ctx["flow"], application, stage["id"])}, "event": {"type": "stage", "message": f"{step_name(stage)}: reopened ({why})"}}


UTILITY = {function.__name__: function for function in (issue_offer, leave_pre_approval, assign, take, request_info, save_terms, cancel_request, check, record_acceptance, approve_offer, withdraw, note, reopen_stage)}
