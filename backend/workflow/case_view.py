"""The workflow state, steps and available actions shown on a staff case."""
from configuration.templates import document_kinds
from core.json import OMIT
from core.roles import list_roles
from core.security._js import js_truthy
from core.settings_store import get_setting
from staff.db import fetch_all, fetch_one, now
from applications.appraisal import approval_hold, asset_hold, underwriting_status, valuation_hold
from applications.collateral import collateral_items
from applications.conditions import open_conditions
from applications.crb_usable import credit_report_check
from applications.offer_documents import date_value
from applications.products import product_for
from applications.records import application_row
from applications.stage_documents import is_offer_document, outstanding_documents
from applications.terms import terms_hold
from integrations.effective import configuration_for, products_in_force
from .definition import KINDS, applies_to, forward_edges, obj, resolve_return, resolve_state, state_by_id, state_documents
from .runtime import action_permission, case_workflow, works_on, works_on_stage


def case_subject(application):
    return {"form": application["loanType"], "collateral": bool(collateral_items(application.get("data")))}


def action_target(definition, action, subject):
    return (resolve_return if action.get("kind") == "return" else resolve_state)(definition, action.get("to"), subject)


def later_states(definition, id, subject):
    found, stack = set(), [id]
    while stack:
        state = resolve_state(definition, stack.pop(), subject)
        for edge in forward_edges(state):
            next_state = resolve_state(definition, edge.get("to"), subject)
            if next_state and next_state["id"] not in found:
                found.add(next_state["id"])
                stack.append(next_state["id"])
    return found


def offer_target_of(definition, application):
    for state in definition.get("states") or []:
        for action in state.get("actions") or []:
            if action.get("kind") == "approve":
                target = action_target(definition, action, case_subject(application))
                if target and target.get("type") == "offer":
                    return target
    return None


def route_blocker(viewer, application, flow):
    pre_approval = obj(application.get("preApproval"))
    stage = pre_approval.get("stage")
    if stage == "prescreen":
        return "Pre-screening hasn’t finished yet."
    if stage == "partner":
        return f"Waiting for {pre_approval.get('partnerName')} to confirm the applicant works there."
    if stage != "issue" or application["status"] != "submitted" or application["state"] != flow["definition"]["start"]:
        return "This case isn’t waiting for its offer."
    if not offer_target_of(flow["definition"], application):
        return "The workflow has no offer to send: approvals here don’t lead to an offer."
    if application.get("sourcedBy") and application["sourcedBy"] == viewer["id"]:
        return "A different person must issue the offer on a case you brought in."
    prescreen = fetch_one("SELECT outcome FROM prescreens WHERE application_id=%s LIMIT 1", [application["id"]])
    if not prescreen:
        return "Pre-screening hasn’t finished yet."
    if prescreen["outcome"] == "decline":
        return "The credit rules recommend a decline: send it to full review."
    return None


def issue_blocker(viewer, application, flow):
    """Why the offer can't be issued yet: the route's own steps, the latest credit report (crb_usable.py), then
    anything on that report, or any loan being settled, that approval waits for (obligations.py)."""
    from applications.obligations import obligations_hold  # it imports the bureau modules, which import this one
    blocker = route_blocker(viewer, application, flow) or credit_report_check(application)["message"]
    hold = None if blocker else obligations_hold(application)
    return blocker or (f"The offer waits for {hold}." if hold else None)


def role_cannot(viewer, state, action):
    if viewer["role"] == "admin":
        return False
    return bool(state.get("roles") and viewer["role"] not in state["roles"]) or action_permission(action) not in (viewer.get("permissions") or [])


def blocked_reason(viewer, application, state, action, recommendation, role_name, outstanding, holds):
    if application["status"] == "info_requested":
        return "Waiting on the applicant."
    if role_cannot(viewer, state, action):
        return "Waiting for " + " or ".join(role_name(role).lower() for role in state["roles"]) + "." if state.get("roles") and viewer["role"] not in state["roles"] else "Your role can’t do this."
    if obj(action.get("options")).get("fourEyes") and (obj(recommendation).get("officerId") == viewer["id"] or application.get("sourcedBy") == viewer["id"]):
        return "You recommended this case, so a colleague makes the decision." if obj(recommendation).get("officerId") == viewer["id"] else "You brought this case in, so a colleague makes the decision."
    kind = action["kind"]
    forward = KINDS.get(kind, {}).get("forward")
    if outstanding and kind not in ("reject", "recommend") and forward:
        return "Waiting for signed documents: " + ", ".join(outstanding) + "."
    if kind == "approve" and holds.get("approval"):
        return f"Approval waits for {holds['approval']}."
    if state.get("appraisal") and kind == "move" and holds.get("valuation"):
        return f"Moves on once valued: waiting for {holds['valuation']}."
    if forward and kind not in ("reject", "recommend"):
        if state.get("work") == "terms" and holds.get("terms"):
            return "Moves on once the loan terms are saved."
        if state.get("work") == "underwriting" and obj(holds.get("underwriting")).get("hold"):
            return f"Moves on once underwriting is complete: {holds['underwriting']['hold']}."
    conditions = open_conditions(application)
    if kind == "pay_out" and conditions:
        return "Payout waits for the offer’s conditions: " + "; ".join(condition["text"] for condition in conditions) + "."
    if kind == "pay_out" and holds.get("payments"):
        return "Payout waits for confirmation of " + " and ".join(holds["payments"]) + "."
    return None


def appraisal_for(application, state, definition, settings):
    from applications.obligations import obligations_hold, payments_waiting  # it imports the bureau modules, which import this one
    configuration = configuration_for(application)
    catalog = configuration.catalog
    documents = [application_row(row) for row in fetch_all("SELECT * FROM application_documents WHERE application_id=%s", [application["id"]])]
    product = product_for(application, configuration.products)
    underwriting = any(entry.get("work") == "underwriting" for entry in definition.get("states") or [])
    return {"legalRequired": settings.get("requireLegalReview") is not False and bool(collateral_items(application.get("data"))),
        "valuation": asset_hold(application, catalog, settings, only="valuation") if underwriting else valuation_hold(application, catalog, settings),
        "approval": (asset_hold(application, catalog, settings, documents=documents) if underwriting else approval_hold(application, documents, catalog, settings)) or obligations_hold(application),
        "payments": payments_waiting(application) if any(action.get("kind") == "pay_out" for action in state.get("actions") or []) else [],
        "terms": terms_hold(application, product) if state.get("work") == "terms" else None,
        "underwriting": underwriting_status(application, documents, product, catalog, settings) if state.get("work") == "underwriting" else None}


def offer_approval(application, state, definition, outstanding):
    offer_letter = any(is_offer_document(entry["kind"]) for entry in state_documents(state, definition))
    expired = bool(application.get("offerExpiresAt") and date_value(application["offerExpiresAt"]) < now())
    return {"offerLetter": offer_letter, "expired": expired, "outstanding": outstanding, "canApprove": not offer_letter and not expired and not outstanding}


def workflow_view(viewer, application, *, recommendation=None):
    flow, state = (case_workflow(application)[key] for key in ("flow", "state"))
    definition, analysis, subject = flow["definition"], flow["analysis"], case_subject(application)
    labels = {role["key"]: role["label"] for role in list_roles()}
    phase = analysis["phases"].get(state["id"])
    steps = [state_by_id(definition, id) for id in analysis["order"]]
    steps = [entry for entry in steps if entry and entry.get("trackProgress") and applies_to(entry, subject)]
    outstanding = [] if state["type"] == "final" else outstanding_documents(application, state, document_kinds(include_retired=True), definition)
    stretch = {state["id"], *later_states(definition, state["id"], subject)}
    settings = get_setting("workflow")
    appraisal = {"legalRequired": False, "valuation": None, "approval": None, "terms": None, "underwriting": None} if state["type"] == "final" else appraisal_for(application, state, definition, settings)
    pre_approval = None
    if js_truthy(application.get("preApproval")):
        product = product_for(application, products_in_force(application))
        pre_approval = {**application["preApproval"], "issueBlocked": "Your role can’t issue offers." if "offers.issue" not in (viewer.get("permissions") or []) else issue_blocker(viewer, application, flow), "maxAmount": obj(product.get("preApproval")).get("maxAmount")}
    on_accept = resolve_state(definition, obj(state.get("offer")).get("onAccept"), subject) if state["type"] == "offer" else None
    progress = obj(application.get("stageProgress"))
    result = {"version": flow["version"], "legacy": flow["legacy"], "preApproval": pre_approval, "checklist": definition.get("checklist") or [],
        "state": {"id": state["id"], "label": state["label"], "stepName": state.get("stageLabel") or state["label"], "description": state.get("description") or "", "type": state["type"], "roles": state.get("roles") or [], "askApplicant": js_truthy(state.get("askApplicant")), "trackProgress": js_truthy(state.get("trackProgress")), "requiredChecks": state.get("requiredChecks") or [],
            "checks": list(dict.fromkeys([*(state.get("requiredChecks") or []), *[check for action in state.get("actions") or [] for check in obj(action.get("options")).get("checks") or []]])), "onAcceptLabel": obj(on_accept).get("label"), "documentsOutstanding": outstanding,
            "legalReview": {"required": True} if appraisal["legalRequired"] else None, "approvalHold": appraisal["approval"], "valuationHold": appraisal["valuation"], "appraisal": js_truthy(state.get("appraisal")), "work": state.get("work") or None, "termsHold": appraisal["terms"], "underwriting": appraisal["underwriting"],
            "underwritingRequires": {"requireValuation": settings.get("requireValuation") is not False, "requireLegalReview": settings.get("requireLegalReview") is not False}},
        "workStages": {entry["work"]: "current" if entry["id"] == state["id"] else "ahead" if entry["id"] in stretch else "passed" for entry in definition.get("states") or [] if entry.get("work") and applies_to(entry, subject)}, "phase": phase,
        "offer": offer_approval(application, state, definition, outstanding) if state["type"] == "offer" else None, "worksHere": works_on(viewer, state), "readOnly": viewer["role"] != "admin" and not works_on_stage(viewer, state, definition),
        "steps": [{"id": entry["id"], "label": entry.get("stageLabel") or entry["label"], "description": entry.get("description") or "", "phase": analysis["phases"].get(entry["id"], OMIT), "roles": entry.get("roles") or [], "checks": entry.get("requiredChecks") or [], "current": entry["id"] == state["id"], "progress": progress.get(entry["id"]) or None,
            "reopenable": js_truthy(obj(progress.get(entry["id"])).get("done")) and analysis["phases"].get(entry["id"]) == phase and entry["id"] not in stretch, "moveActionId": next((action["id"] for action in entry.get("actions") or [] if action["kind"] == "move"), None)} for entry in steps], "actions": []}
    if state["type"] != "final":
        for action in state.get("actions") or []:
            target, options = action_target(definition, action, subject), obj(action.get("options"))
            result["actions"].append({"id": action["id"], "label": action["label"], "kind": action["kind"], "tone": KINDS.get(action["kind"], {}).get("tone") or "neutral", "to": obj(target).get("id") or action.get("to", OMIT), "toLabel": obj(target).get("label") or action.get("to", OMIT),
                **{key: js_truthy(options.get(key)) for key in ("singleStep", "claim", "fourEyes", "requireNote")}, "checks": options.get("checks") or [], "blocked": blocked_reason(viewer, application, state, action, recommendation, lambda key: labels.get(key, key), outstanding, appraisal), "roleBlocked": role_cannot(viewer, state, action)})
    return result
