"""Shared case-action guards and workflow-relative legacy action resolution."""
import math

from core.http import fail
from core.json import camelize
from core.rbac import require_permission
from core.roles import list_roles
from core.security._js import iso_string
from staff.db import fetch_all, fetch_one, now
from staff.inputs import text
from staff.views.users import js_to_number
from applications.customer import vocabulary
from applications.eligibility import format_number
from applications.products import obj, product_for
from applications.records import application_row
from .case_view import action_target, case_subject, later_states
from .definition import PHASES, applies_to, resolve_state, state_by_id
from .runtime import sees_branch, works_on


def require_case(viewer, permission):
    require_permission(viewer, permission, "Your role can’t do this on a case.")


def reason(value, message="Add a short explanation."):
    result = text(value, 2000)
    if len(result.encode("utf-16-le")) // 2 < 3:
        fail(400, message, "invalid_input")
    return result


def step_name(state):
    return state.get("stageLabel") or state["label"]


def terms(application, input, settings):
    if application.get("terms"):
        return {key: application["terms"][key] for key in ("amount", "tenure")}
    product = product_for(application, settings["products"])
    amount, tenure = [application[key] if input.get(key) is None or input.get(key) == "" else js_to_number(input[key]) for key in ("amount", "tenure")]
    if not product["minAmount"] <= amount <= product["maxAmount"]:
        fail(400, f"The amount must be between K{format_number(product['minAmount'])} and K{format_number(product['maxAmount'])}.", "invalid_amount")
    if not math.isfinite(tenure) or tenure != int(tenure) or not product["minTenure"] <= tenure <= product["maxTenure"]:
        fail(400, f"The tenure must be between {product['minTenure']} and {product['maxTenure']} months.", "invalid_tenure")
    return {"amount": amount, "tenure": tenure}


def require_assignment_range(person, application):
    minimum, maximum = person.get("approvalMin") or 0, person.get("approvalMax")
    if application["amount"] < minimum or maximum is not None and application["amount"] > maximum:
        upper = "no upper limit" if maximum is None else f"K{format_number(maximum)}"
        fail(403, f"{person['name']} cannot be assigned applications outside K{format_number(minimum)} to {upper}.", "outside_approval_range")


def latest_recommendation(application_id):
    return application_row(fetch_one("SELECT * FROM appraisals WHERE application_id=%s AND kind='recommendation' ORDER BY created_at DESC LIMIT 1", [application_id]))


def assert_four_eyes(viewer, application):
    if obj(latest_recommendation(application["id"])).get("officerId") == viewer["id"]:
        fail(403, "A different person must decide a case you recommended.", "four_eyes")
    if application.get("sourcedBy") == viewer["id"]:
        fail(403, "A different person must decide a case you brought in.", "four_eyes")


def stage_assignees(application, *, state=None, branch_id=...):
    from .runtime import case_workflow
    state = state or case_workflow(application)["state"]
    branch_id = application.get("branchId") if branch_id is ... else branch_id
    roles = {role["key"]: role for role in list_roles()}
    four_eyes = any(obj(action.get("options")).get("fourEyes") for action in state.get("actions") or [])
    recommendation = latest_recommendation(application["id"]) if four_eyes else None
    excluded = [application.get("sourcedBy"), obj(recommendation).get("officerId")] if four_eyes else []
    staff = [application_row(row) for row in fetch_all("SELECT id,name,role,branch_id,approval_min,approval_max FROM users WHERE status='active' AND role<>'admin'")]
    qualified = [person for person in staff if sees_branch(person, branch_id) and roles.get(person["role"]) and person["id"] not in excluded and application["amount"] >= (person.get("approvalMin") or 0) and (person.get("approvalMax") is None or application["amount"] <= person["approvalMax"]) and works_on({"role": person["role"], "permissions": roles[person["role"]]["permissions"]}, state)]
    ids = [person["id"] for person in qualified]
    statuses = [key for key, value in vocabulary()["statuses"].items() if value.get("open")]
    loads = fetch_all("SELECT assigned_officer AS id,count(*) AS count FROM applications WHERE assigned_officer=ANY(%s::uuid[]) AND status=ANY(%s::text[]) GROUP BY assigned_officer", [ids, statuses]) if ids else []
    counts = {row["id"]: row["count"] for row in loads}
    return {"state": state, "people": sorted([{"id": person["id"], "name": person["name"], "role": person["role"], "roleLabel": roles[person["role"]]["label"], "openCases": counts.get(person["id"], 0)} for person in qualified], key=lambda person: person["name"].casefold())}


def progress_without(flow, application, from_id):
    phase = flow["analysis"]["phases"].get(from_id)
    cleared = {id for id in [from_id, *later_states(flow["definition"], from_id, application["loanType"])] if flow["analysis"]["phases"].get(id) == phase}
    return {key: value for key, value in obj(application.get("stageProgress")).items() if key not in cleared}


def left_route(application, why, viewer):
    return {**obj(application.get("preApproval")), "stage": "review", "reason": why, "movedBy": obj(viewer).get("name") or None, "at": iso_string(now())}


def require_steps_done(definition, state, subject, kinds):
    steps, seen, current = [], set(), state
    while current and current["id"] not in seen:
        seen.add(current["id"])
        if any(action["kind"] in kinds for action in current.get("actions") or []):
            if steps:
                fail(409, "Finish these stages first: " + ", ".join(step_name(entry) for entry in steps) + ".", "stages_incomplete")
            return
        steps.append(current)
        move = next((action for action in current.get("actions") or [] if action["kind"] == "move"), None)
        current = resolve_state(definition, move.get("to"), subject) if move else None


def resolve_legacy_action(flow, state, application, input):
    definition, subject = flow["definition"], case_subject(application)
    actions, selected = state.get("actions") or [], input.get("action")
    def find(predicate):
        return next((action for action in actions if predicate(action)), None)
    if selected == "start_review":
        action = find(lambda action: action["kind"] == "move" and obj(action.get("options")).get("claim"))
        if not action:
            fail(409, "Only a newly submitted case can be started.", "invalid_state")
        return action
    if selected == "recommend":
        action = find(lambda action: action["kind"] == "recommend") or find(lambda action: action["kind"] == ("reject" if input.get("verdict") == "decline" else "approve") and obj(action.get("options")).get("singleStep"))
        if action:
            return action
        if flow["analysis"]["phases"].get(state["id"]) == "review" and state["id"] != definition["start"]:
            require_steps_done(definition, state, subject, ("recommend", "approve"))
        fail(409, "Start the review before recommending.", "invalid_state")
    if selected == "decide":
        kind = {"approve": "approve", "decline": "reject", "return": "return"}.get(input.get("verdict"))
        if not kind:
            fail(400, "Choose approve, decline or send back.", "invalid_input")
        action = find(lambda action: action["kind"] == kind and not obj(action.get("options")).get("singleStep"))
        if action:
            return action
        if flow["analysis"]["categories"].get(state["id"]) == "pending_approval":
            require_steps_done(definition, state, subject, ("approve", "reject"))
        fail(409, "This case is not waiting for a decision.", "invalid_state")
    if selected == "mark_disbursed":
        action = find(lambda action: action["kind"] == "pay_out")
        if action:
            return action
        if state["type"] == "offer":
            fail(409, "The customer must accept the offer before it is paid out.", "invalid_state")
        if flow["analysis"]["phases"].get(state["id"]) != "review":
            require_steps_done(definition, state, subject, ("pay_out",))
        fail(409, "Only an approved loan can be marked as paid out.", "invalid_state")
    if selected == "complete_stage":
        stage = state_by_id(definition, input.get("stage"))
        if not stage or not stage.get("trackProgress") or not applies_to(stage, subject):
            fail(400, "This stage isn’t part of this case’s flow.", "invalid_input")
        if stage["id"] == state["id"]:
            return find(lambda action: action["kind"] == "move")
        phase = flow["analysis"]["phases"].get(stage["id"])
        if phase == flow["analysis"]["phases"].get(state["id"]) and stage["id"] in later_states(definition, state["id"], subject):
            fail(409, f"Finish “{step_name(state)}” first.", "stage_order")
        if obj(obj(application.get("stageProgress")).get(stage["id"])).get("done"):
            fail(409, "Every stage here is already done.", "invalid_state")
        fail(409, f"“{step_name(stage)}” can only be done {PHASES[phase].lower()}.", "invalid_state")
    return None
