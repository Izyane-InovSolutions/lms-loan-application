"""Forward/recommend/decide/return transitions of the pinned case workflow."""
from core.http import fail
from core.security._js import iso_string, js_truthy
from staff.db import execute, fetch_all, now
from staff.inputs import text
from applications.appraisal import approval_hold, asset_hold, underwriting_status, valuation_hold
from applications.conditions import open_conditions, parse_conditions
from applications.crb_usable import require_usable_report
from applications.eligibility import format_number, price_loan
from applications.lms_payload import lusaka_date
from applications.partners import on_pre_approval_route
from applications.products import obj, product_for
from applications.records import application_row
from applications.stage_documents import outstanding_documents
from applications.terms import terms_hold
from .action_helpers import assert_four_eyes, latest_recommendation, left_route, progress_without, reason, require_assignment_range, require_case, step_name, terms
from .case_view import action_target, case_subject
from .definition import KINDS
from .runtime import action_permission, entry_changes, works_on


def record_appraisal(application, viewer, *, kind, verdict, amount=None, tenure=None, conditions=None, rationale):
    execute("INSERT INTO appraisals(application_id,kind,verdict,amount,tenure,conditions,rationale,officer_id,officer_name) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)", [application["id"], kind, verdict, amount, tenure, conditions, rationale, viewer["id"], viewer["name"]])


def documents_for(application):
    return [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s", [application["id"]])]


def valuation_hold_for(flow, application, settings):
    if any(entry.get("work") == "underwriting" for entry in flow["definition"].get("states") or []):
        return asset_hold(application, settings["collateralCatalog"], settings["workflow"], only="valuation")
    return valuation_hold(application, settings["collateralCatalog"], settings["workflow"])


def approval_hold_for(flow, application, documents, settings):
    if any(entry.get("work") == "underwriting" for entry in flow["definition"].get("states") or []):
        return asset_hold(application, settings["collateralCatalog"], settings["workflow"], documents=documents)
    return approval_hold(application, documents, settings["collateralCatalog"], settings["workflow"])


def decision(viewer, application, action, input, rationale, settings, flow, changes):
    from applications.obligations import require_no_payment, require_ready_to_approve  # it imports the case view
    single_step = js_truthy(obj(action.get("options")).get("singleStep"))
    recommendation = None if single_step else latest_recommendation(application["id"])
    conditions = text(input.get("conditions"), 2000) or obj(recommendation).get("conditions") or None
    def record(verdict, approved=None):
        record_appraisal(application, viewer, kind="recommendation" if single_step else "decision", verdict=verdict, amount=obj(approved).get("amount"), tenure=obj(approved).get("tenure"), conditions=conditions, rationale=rationale)
    if action["kind"] == "reject":
        require_no_payment(application)
        record("decline")
        changes["decided_at"] = now()
        if single_step:
            changes["assigned_officer"] = application.get("assignedOfficer") or viewer["id"]
        return {"decided": "declined", "event": {"type": "decision", "message": f"Declined: {rationale}", "customerMessage": "We were not able to approve this application.", "visible_to_customer": True}, "notify": {"headline": "An update on your application", "body": "We were not able to approve your application this time. You are welcome to apply again in future."}}
    hold = approval_hold_for(flow, application, documents_for(application), settings)
    if hold:
        fail(409, f"Approval waits for {hold}.", "approval_held")
    approved = terms(application, {key: input.get(key) if input.get(key) is not None else obj(recommendation).get(key) for key in ("amount", "tenure")}, settings)
    minimum, maximum = viewer.get("approvalMin") or 0, viewer.get("approvalMax")
    if approved["amount"] < minimum:
        fail(403, f"You can only approve amounts of K{format_number(minimum)} or more.", "under_limit")
    if maximum is not None and approved["amount"] > maximum:
        fail(403, f"Approvals above K{format_number(maximum)} are outside your limit.", "over_limit")
    settles = require_ready_to_approve(viewer, application, approved)  # None unless this loan settles others
    record("approve", approved)
    changes.update({"decided_at": now(), "approved_amount": approved["amount"], "approved_tenure": approved["tenure"], "checks": {**obj(application.get("checks")), "conditions": parse_conditions(conditions)}})
    if single_step:
        changes["assigned_officer"] = application.get("assignedOfficer") or viewer["id"]
    summary = obj(application.get("terms")).get("summary")
    if summary:
        changes.update({"total_repayable": summary["totalRepayable"], "monthly_instalment": summary["instalment"]})
    elif approved["amount"] != application["amount"] or approved["tenure"] != application["tenure"]:
        price = price_loan(approved["amount"], approved["tenure"], product_for(application, settings["products"]))
        changes.update({"total_repayable": price["total"], "monthly_instalment": price["monthly"]})
    to_offer = obj(action_target(flow["definition"], action, case_subject(application))).get("type") == "offer"
    detail = f"K{format_number(approved['amount'])} over {format_number(approved['tenure'])} months"
    body = f"Good news: your application has been approved for {detail}. " + (f"It settles {settles}: we pay that directly, before anything is paid to you. " if settles else "") + (f"Sign in to review and accept the offer within {settings['offers']['expiryDays']} days." if to_offer else "We will contact you about the next steps.")
    return {"decided": "approved", "approved": True, "event": {"type": "decision", "message": f"Approved {detail}" + (f". Conditions: {conditions}" if conditions else ""), "visible_to_customer": True}, "notify": {"headline": "Your loan has been approved", "body": body}}


def run_transition(viewer, application, flow, state, action, input, settings):
    if not action:
        fail(400, "Unknown action.", "invalid_input")
    kind, options = action["kind"], obj(action.get("options"))
    spec = KINDS.get(kind, {})
    if viewer["role"] != "admin":
        if state.get("roles") and viewer["role"] not in state["roles"]:
            fail(403, f"Your role can’t complete “{step_name(state)}”.", "forbidden")
        require_case(viewer, action_permission(action))
    if application["status"] == "info_requested":
        fail(409, "This case is waiting on the applicant. Cancel the request, or wait for their reply.", "invalid_state")
    verdict = input.get("verdict") if kind == "recommend" else None
    if kind == "recommend" and verdict not in ("approve", "decline"):
        fail(400, "Choose approve or decline.", "invalid_input")
    if kind == "recommend":
        rationale = reason(input.get("rationale"), "Explain the recommendation for the approver.")
    elif kind in ("approve", "reject"):
        rationale = reason(input.get("rationale"), "Explain the decision.")
    elif kind == "return" or options.get("requireNote"):
        value = next((input[key] for key in ("rationale", "reason", "note") if input.get(key) is not None), None)
        rationale = reason(value, "Say why the case is being sent back.")
    else:
        rationale = text(input.get("note") if input.get("note") is not None else input.get("reference"), 1000)
    recommend_terms = terms(application, input, settings) if kind == "recommend" and verdict == "approve" else None
    if state.get("appraisal") and spec.get("forward") and kind != "reject" or recommend_terms:
        hold = valuation_hold_for(flow, application, settings)
        if hold:
            fail(409, ("Recommending approval" if recommend_terms else "Moving on") + f" waits for {hold}.", "valuation_incomplete")
    declining = kind == "reject" or kind == "recommend" and verdict == "decline"
    if state.get("work") == "terms" and spec.get("forward") and not declining and terms_hold(application, product_for(application, settings["products"])):
        fail(409, "Moving on waits for the loan terms.", "terms_incomplete")
    if state.get("work") == "underwriting" and spec.get("forward") and not declining:
        hold = underwriting_status(application, documents_for(application), product_for(application, settings["products"]), settings["collateralCatalog"], settings["workflow"])["hold"]
        if hold:
            fail(409, f"Moving on waits for: {hold}.", "underwriting_incomplete")
    needed = [*(state.get("requiredChecks") or []), *([] if kind == "recommend" and verdict != "approve" else options.get("checks") or [])]
    missing = [key for key in dict.fromkeys(needed) if not obj(obj(application.get("checks")).get(key)).get("done")]
    if missing:
        labels = {check["key"]: check["label"].lower() for check in flow["definition"].get("checklist") or []}
        fail(400, "Complete these checks first: " + ", ".join(labels.get(key, key) for key in missing) + ".", "checks_incomplete")
    if options.get("fourEyes"):
        assert_four_eyes(viewer, application)
    # A workflow may let the first stage approve: there, a case still on the pre-approval route gets its offer
    # without a review, so it needs the same credit report as issue_offer.
    if kind == "approve" and state["id"] == flow["definition"]["start"] and on_pre_approval_route(application):
        require_usable_report(application)
    if spec.get("forward") and kind != "reject" and not (kind == "recommend" and verdict == "decline"):
        outstanding = outstanding_documents(application, state, settings["documentKinds"], flow["definition"])
        if outstanding:
            fail(409, "These documents must be signed or received before the case moves on: " + ", ".join(outstanding) + ".", "documents_outstanding")
    from applications.obligations import require_no_payment, require_paid  # it imports the case view
    changes, result = {}, {"kind": kind}
    if state.get("trackProgress") and spec.get("forward"):
        changes["stage_progress"] = {**obj(application.get("stageProgress")), state["id"]: {"done": True, "note": rationale or None, "by": viewer["id"], "byName": viewer["name"], "at": iso_string(now())}}
    if kind == "move":
        if options.get("claim"):
            if not application.get("assignedOfficer"):
                require_assignment_range(viewer, application)
            changes["assigned_officer"] = application.get("assignedOfficer") or viewer["id"]
            event = {"type": "status", "message": "Review started", "visible_to_customer": True}
            if on_pre_approval_route(application):
                changes["pre_approval"] = left_route(application, "An officer started the usual review.", viewer)
                event["message"] = "Review started (taken off the pre-approval route)"
        else:
            event = {"type": "stage" if state.get("trackProgress") else "status", "message": (step_name(state) + ": done" if state.get("trackProgress") else action["label"]) + (f" ({rationale})" if rationale else "")}
    elif kind == "return":
        require_no_payment(application)
        changes["stage_progress"] = progress_without(flow, application, action_target(flow["definition"], action, case_subject(application))["id"])
        event = {"type": "decision", "message": f"Sent back for more work: {rationale}"}
    elif kind == "recommend":
        record_appraisal(application, viewer, kind="recommendation", verdict=verdict, amount=obj(recommend_terms).get("amount"), tenure=obj(recommend_terms).get("tenure"), conditions=text(input.get("conditions"), 2000) or None, rationale=rationale)
        changes["assigned_officer"] = application.get("assignedOfficer") or viewer["id"]
        event = {"type": "recommendation", "message": "Recommended " + (f"approval of K{format_number(recommend_terms['amount'])} over {format_number(recommend_terms['tenure'])} months" if verdict == "approve" else "decline") + f": {rationale}"}
        result["recommended"] = True
    elif kind in ("approve", "reject"):
        result.update(decision(viewer, application, action, input, rationale, settings, flow, changes))
        event = result["event"]
    elif kind == "pay_out":
        conditions = open_conditions(application)
        if conditions:
            fail(409, "Tick off the offer’s conditions first: " + "; ".join(condition["text"] for condition in conditions) + ".", "conditions_open")
        require_paid(application)
        if application.get("terms"):
            changes["terms"] = {**application["terms"], "paidOutOn": lusaka_date()}
        event = {"type": "status", "message": f"Paid out ({rationale})" if rationale else "Paid out", "visible_to_customer": True}
    target = action_target(flow["definition"], action, case_subject(application))
    entry = entry_changes(flow, application, obj(target).get("id") or action.get("to"), settings)
    target = entry["target"]
    result.update({"handToLms": js_truthy(target.get("handToLms")), "enteredOffer": target["type"] == "offer"})
    if options.get("claim") and target.get("roles") and works_on(viewer, target):
        entry["changes"]["state_assignee"] = viewer["id"]
    return {"changes": {**changes, **entry["changes"]}, "event": event, "result": result, "target": target}
