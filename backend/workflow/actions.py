"""Optimistic case actions: side effects and version update share one transaction."""
from django.db import transaction

from configuration.templates import document_kinds
from core.http import fail
from core.json import dumps
from core.settings_store import get_setting
from staff.db import fetch_one, now
from staff.views.users import js_to_number
from applications.draft_store import get_branches
from applications.partners import held_for_partner, held_reason, may_act_on_held_case
from applications.products import build_collateral_catalog, build_products, obj
from applications.records import add_event, application_row, find_application
from .action_helpers import resolve_legacy_action
from .graph_actions import run_transition
from .runtime import case_workflow, claiming_branch, release_if_closed_unpaid, require_holds_case
from .utility_actions import UTILITY

JSON_COLUMNS = {"checks", "stage_progress", "pre_approval", "terms", "info_request"}


def load_settings():
    return {"workflow": get_setting("workflow"), "offers": get_setting("offers"), "products": build_products(get_setting("products")), "collateralCatalog": build_collateral_catalog(get_setting("collateral")), "documentKinds": document_kinds(include_retired=True), "branches": get_branches()}


def apply_action(viewer, application_id, input, context=None):
    settings, context = load_settings(), context or {}
    with transaction.atomic():
        application = find_application(application_id)
        if not application:
            fail(404, "Application not found.", "not_found")
        version = js_to_number(input["version"]) if "version" in input else float("nan")
        if version != application["version"]:
            fail(409, "Someone else has updated this case. Refresh to see their changes before you continue.", "stale")
        selected = input.get("action")
        if selected != "note" and viewer["role"] != "customer" and held_for_partner(application) and not may_act_on_held_case(viewer):
            fail(409, held_reason(application), "held_for_partner")
        located = case_workflow(application)
        flow, state = located["flow"], located["state"]
        ctx = {"flow": flow, "state": state, "settings": settings}
        agent_withdrawing = selected == "withdraw" and application.get("sourcedBy") == viewer["id"]
        if viewer["role"] != "customer" and selected not in ("assign", "take", "note") and not agent_withdrawing:
            move = next((action for action in state.get("actions") or [] if action["id"] == input.get("actionId")), None) if selected == "transition" else resolve_legacy_action(flow, state, application, input) if selected not in UTILITY else None
            if not (obj(obj(move).get("options")).get("claim") or obj(obj(move).get("options")).get("fourEyes")):
                require_holds_case(viewer, application, state)
        if selected in UTILITY:
            outcome = UTILITY[selected](viewer, application, input, ctx, context)
            changes, event = outcome["changes"], outcome["event"]
            result = {key: value for key, value in outcome.items() if key not in ("changes", "event")}
        else:
            if state["type"] == "final":
                fail(409, "This case is closed.", "invalid_state")
            action = next((action for action in state.get("actions") or [] if action["id"] == input.get("actionId")), None) if selected == "transition" else resolve_legacy_action(flow, state, application, input)
            if not action and selected != "transition":
                fail(400, "Unknown action.", "invalid_input")
            outcome = run_transition(viewer, application, flow, state, action, input, settings)
            changes, event, result = (outcome[key] for key in ("changes", "event", "result"))
        claim = (not application.get("branchId") and changes.get("branch_id")) or claiming_branch(viewer, application, selected)
        values = {**changes, **({"branch_id": claim} if claim else {}), "version": application["version"] + 1, "updated_at": now()}
        encoded = [dumps(value) if column in JSON_COLUMNS else value for column, value in values.items()]
        row = fetch_one(f"UPDATE applications SET {','.join(column + '=%s' + ('::jsonb' if column in JSON_COLUMNS else '') for column in values)} WHERE id=%s AND version=%s RETURNING *", [*encoded, application_id, application["version"]])
        if not row:
            fail(409, "Someone else has updated this case. Refresh and try again.", "stale")
        updated = application_row(row)
        detail = {**({"customerMessage": event["customerMessage"]} if event.get("customerMessage") else {}), **({"fromState": application["state"], "toState": updated["state"]} if updated["state"] != application["state"] else {})}
        add_event(application_id=application_id, actor=viewer, from_status=application["status"] if updated["status"] != application["status"] else None, to_status=updated["status"] if updated["status"] != application["status"] else None, **{key: value for key, value in event.items() if key != "customerMessage"}, detail=detail)
        if updated["state"] != application["state"]:
            release_if_closed_unpaid(updated)
        if claim:
            from applications.cases import branch_label
            add_event(application_id=application_id, actor=viewer, type="branch", message=f"Picked up by {branch_label(settings['branches'], claim)}", detail={"from": None, "to": claim})
        return {"application": updated, "result": result}
