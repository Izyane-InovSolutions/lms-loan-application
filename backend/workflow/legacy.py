"""Legacy settings → workflow graph and existing-case state mapping (src/domain/workflow.js)."""
import copy

from core.security._js import js_trim, js_truthy
from configuration.defaults import default_rows
from .definition import FINALS, applies_to, obj

NAMES = {"submitted": "Pre-screening", "appraisal": "Appraisal", "in_review": "Underwriting",
         "decision": "Credit decision", "pending_approval": "Underwriting: approval", "offer": "Offer Issuance", "booking": "Loan Booking"}
STATUSES = {"submitted": "New", "in_review": "In review", "info_requested": "More information needed", "pending_approval": "Awaiting approval",
            "approved": "Offer made", "accepted": "Offer accepted", "disbursed": "Paid out", "declined": "Declined", "withdrawn": "Withdrawn", "expired": "Offer expired"}


def legacy_to_workflow(settings=None):
    settings = settings or {}
    workflow, offers, lms, stages = (settings.get(key, {}) for key in ("workflow", "offers", "lms", "stages"))
    renamed = stages.get("labels") or {}

    def name(status, fallback=None):
        return js_trim(renamed.get(status) or "") or fallback or STATUSES[status]

    review, approval, closing = (stages.get(phase) or [] for phase in ("review", "approval", "closing"))
    acceptance = offers.get("requireAcceptance") is not False
    two_step = workflow.get("requireSecondApproval") is not False or len(approval) > 0
    four_eyes = workflow.get("requireSecondApproval") is not False
    checklist = stages.get("checklist")
    if checklist is None:
        checklist = copy.deepcopy(default_rows()["workflow"]["definition"]["checklist"])
    required = [check["key"] for check in checklist if js_truthy(check.get("requiredToApprove"))]
    review_name, approval_name = name("in_review", NAMES["in_review"]), name("pending_approval", NAMES["pending_approval"])
    closing_status = "accepted" if acceptance else "approved"
    closing_name = name(closing_status, NAMES["booking"])
    ready = closing_status
    after_decision = "approved" if acceptance else (closing[0]["id"] if closing else ready)

    def stage_state(stage, base, status, target, permission, extra=None):
        return {"id": stage["id"], "label": f'{base}: {stage["label"]}', "stageLabel": stage["label"], "description": stage.get("description") or "",
                "type": "work", "roles": stage.get("roles") or [], "products": stage.get("products") or [], "requiredChecks": stage.get("checks") or [],
                "askApplicant": status == "in_review", "handToLms": False, "trackProgress": True, "legacyStatus": status,
                "actions": [{"id": "done", "label": "Mark as done", "kind": "move", "to": target, "permission": permission, "options": extra or {}}]}

    states = [
        {"id": "submitted", "label": name("submitted", NAMES["submitted"]), "type": "work", "roles": [], "products": [], "askApplicant": True,
         "handToLms": lms.get("syncOn") == "submit", "legacyStatus": "submitted",
         "actions": [{"id": "start_review", "label": "Start the review", "kind": "move", "to": "appraisal", "options": {"claim": True}}]},
        {"id": "appraisal", "label": NAMES["appraisal"], "type": "work", "roles": [], "products": [], "work": "terms", "askApplicant": True,
         "actions": [{"id": "appraised", "label": "Approve", "kind": "move", "to": review[0]["id"] if review else "in_review", "permission": "cases.work"}]},
        *[stage_state(stage, review_name, "in_review", review[i + 1]["id"] if i + 1 < len(review) else "in_review", "cases.work") for i, stage in enumerate(review)],
        {"id": "in_review", "label": review_name, "type": "work", "roles": [], "products": [], "work": "underwriting", "askApplicant": True, "legacyStatus": "in_review",
         "actions": [{"id": "underwritten", "label": "Approve", "kind": "move", "to": "decision", "permission": "cases.work"}]},
        {"id": "decision", "label": NAMES["decision"], "type": "work", "roles": [], "products": [], "askApplicant": True, "legacyStatus": "in_review",
         "actions": [{"id": "recommend", "label": "Recommend", "kind": "recommend", "to": approval[0]["id"] if approval else "pending_approval", "options": {"checks": required}}] if two_step else [
             {"id": "approve", "label": "Approve", "kind": "approve", "to": after_decision, "permission": "cases.recommend", "options": {"checks": required, "singleStep": True}},
             {"id": "reject", "label": "Decline", "kind": "reject", "to": "declined", "permission": "cases.recommend", "options": {"singleStep": True}}]},
    ]
    if two_step:
        states.extend(stage_state(stage, approval_name, "pending_approval", approval[i + 1]["id"] if i + 1 < len(approval) else "pending_approval", "cases.decide", {"fourEyes": stage.get("differentPerson") is not False}) for i, stage in enumerate(approval))
        states.append({"id": "pending_approval", "label": approval_name + (": ready for a decision" if approval else ""), "type": "work", "roles": [], "products": [], "askApplicant": True, "legacyStatus": "pending_approval",
                       "actions": [{"id": "approve", "label": "Approve", "kind": "approve", "to": after_decision, "options": {"fourEyes": four_eyes}},
                                   {"id": "reject", "label": "Decline", "kind": "reject", "to": "declined", "options": {"fourEyes": four_eyes}},
                                   {"id": "return", "label": "Send back", "kind": "return", "to": "in_review", "permission": "cases.decide", "options": {"fourEyes": four_eyes, "requireNote": True}}]})
    if acceptance:
        states.append({"id": "approved", "label": name("approved", NAMES["offer"]), "type": "offer", "roles": [], "products": [], "legacyStatus": "approved", "offer": {"onAccept": closing[0]["id"] if closing else ready}, "actions": []})
    states.extend(stage_state(stage, closing_name, closing_status, closing[i + 1]["id"] if i + 1 < len(closing) else ready, "cases.disburse") for i, stage in enumerate(closing))
    states.append({"id": ready, "label": closing_name + (": ready to pay out" if closing else ""), "type": "work", "roles": [], "products": [], "handToLms": lms.get("syncOn") != "submit", "legacyStatus": closing_status,
                   "actions": [{"id": "pay_out", "label": "Mark as paid out", "kind": "pay_out", "to": "paid_out"}]})
    states.extend({"id": key, "label": name(final["outcome"], final["label"]), "type": "final", "roles": [], "products": [], "legacyStatus": final["outcome"], "actions": []} for key, final in FINALS.items())
    return {"start": "submitted", "checklist": checklist, "states": states, "legacy": True}


def legacy_state_of(definition, application, from_status=None):
    status = (from_status or "in_review") if application.get("status") == "info_requested" else application.get("status")
    finals = {"disbursed": "paid_out", "declined": "declined", "withdrawn": "withdrawn", "expired": "expired"}
    if status in finals:
        return finals[status]
    candidates = [state for state in definition.get("states", []) if state.get("legacyStatus") == status]
    pending = next((state for state in candidates if state.get("trackProgress") and applies_to(state, application.get("loanType")) and not js_truthy(obj(obj(application.get("stageProgress")).get(state["id"])).get("done"))), None)
    ready = next((state for state in candidates if not state.get("trackProgress")), None)
    return pending["id"] if pending else ready["id"] if ready else definition["start"]


def with_current_stage_names(definition):
    states = definition.get("states", [])
    if any(state.get("appraisal") for state in states):
        return None
    former_names = {"submitted": (["New"], NAMES["submitted"]), "in_review": (["In review", "Appraisal"], NAMES["in_review"]),
                    "pending_approval": (["Awaiting approval", "Underwriting"], NAMES["pending_approval"]),
                    "approved": (["Offer made"], NAMES["offer"]), "accepted": (["Offer accepted"], NAMES["booking"])}
    renames = {}
    for state in states:
        formers, target = former_names.get(state.get("id"), ([], None))
        label = state.get("label", "")
        former = next((name for name in formers if label != target and (label == name or label.startswith(name + ": "))), None)
        if former:
            renames[former] = target

    def rename(label):
        if not isinstance(label, str):
            return label
        for former, target in renames.items():
            if label == former:
                return target
            if label.startswith(former + ": "):
                return target + label[len(former):]
            if label == "Recommend " + former:
                return "Recommend " + target
        return "Start the review" if label in ("Start review", "Start appraisal") else label

    start = next((state for state in states if state.get("id") == definition.get("start")), None)
    move = next((action for action in (start or {}).get("actions", []) if action.get("kind") == "move"), None)
    appraisal = {"id": "appraisal", "label": NAMES["appraisal"], "type": "work", "roles": [], "products": [], "requiredChecks": [], "appraisal": True,
                 "askApplicant": True, "handToLms": False, "trackProgress": False,
                 "actions": [{"id": "appraised", "label": "Appraisal done", "kind": "move", "to": move.get("to"), "permission": "cases.work", "options": {}}]} if move and not any(state.get("id") == "appraisal" for state in states) and renames else None
    if not renames and not appraisal:
        return None
    upgraded = []
    for state in states:
        next_state = {**copy.deepcopy(state), "label": rename(state.get("label"))}
        if "actions" in state:
            next_state["actions"] = [{**copy.deepcopy(action), "label": rename(action.get("label")), **({"to": "appraisal"} if appraisal and state is start and action is move else {})} for action in state["actions"]]
        if state.get("id") == "pending_approval" and state.get("label") in renames:
            next_state["askApplicant"] = True
        upgraded.append(next_state)
        if appraisal and state is start:
            upgraded.append(appraisal)
    return {**copy.deepcopy(definition), "states": upgraded}


def state_for_status(definition, analysis, application):
    """src/domain/workflow.js stateForStatus: a state for a case known only by its status
    (sample data, imports): its v1 state on a workflow made from the old settings, else the
    first state in the flow with that category, or, waiting on the applicant, the first
    state that may ask them."""
    from .definition import state_by_id

    if definition.get("legacy"):
        return legacy_state_of(definition, application)
    finals = {"disbursed": "paid_out", "declined": "declined", "withdrawn": "withdrawn", "expired": "expired"}
    if application.get("status") in finals:
        return finals[application["status"]]
    candidates = [state for state in (state_by_id(definition, id) for id in analysis.get("order") or []) if state and applies_to(state, application.get("loanType"))]
    if application.get("status") == "info_requested":
        match = next((state for state in candidates if state.get("askApplicant")), None)
    else:
        match = next((state for state in candidates if obj(analysis.get("categories")).get(state["id"]) == application.get("status")), None)
    return (match or {}).get("id") or definition["start"]
