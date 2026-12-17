"""Case location, stage permissions and queue scope (api/_lib/workflow.js)."""
from core.http import fail
from core.security._js import js_truthy
from staff.db import fetch_all
from .definition import FINALS, KINDS, obj, state_by_id
from .versions import get_workflow_version


def entry_changes(flow, application, target_id, settings=None, at=None):
    import datetime as dt
    from staff.db import now
    from .definition import resolve_state
    from applications.collateral import collateral_items
    subject = {"form": application.get("loanType"), "collateral": bool(collateral_items(application.get("data")))}
    target = resolve_state(flow["definition"], target_id, subject)
    if target is None:
        raise RuntimeError(f"Workflow v{flow['version']} has no state “{target_id}” for {application['loanType']} loans.")
    at = at or now()
    changes = {"state": target["id"], "workflow_version": flow["version"], "status": flow["analysis"]["categories"][target["id"]], "state_entered_at": at, "state_assignee": None}
    if target["type"] == "offer":
        if not obj(settings).get("offers"):
            raise RuntimeError("Entering the offer state needs the offer settings (its deadline).")
        changes["offer_expires_at"] = at + dt.timedelta(days=settings["offers"]["expiryDays"])
    return {"target": target, "changes": changes}


def system_transition(application, target_id, *, changes=None, event, actor=None, expect_state=None, settings=None):
    from staff.db import fetch_one, now
    from applications.records import add_event, application_row
    if expect_state and application["state"] != expect_state:
        return None
    flow = get_workflow_version(application["workflowVersion"])
    entry = entry_changes(flow, application, target_id, settings)
    values = {**entry["changes"], **(changes or {}), "version": application["version"] + 1, "updated_at": now()}
    row = fetch_one(f"UPDATE applications SET {', '.join(column + ' = %s' for column in values)} WHERE id = %s AND version = %s RETURNING *", [*values.values(), application["id"], application["version"]])
    if not row:
        return None
    updated = application_row(row)
    entry_event = {key: value for key, value in event.items() if key != "customerMessage"}
    detail = {**({"customerMessage": event["customerMessage"]} if event.get("customerMessage") else {}), "fromState": application["state"], "toState": updated["state"]}
    add_event(application_id=application["id"], actor=actor, from_status=application["status"] if updated["status"] != application["status"] else None, to_status=updated["status"] if updated["status"] != application["status"] else None, **entry_event, detail=detail)
    release_if_closed_unpaid(updated)
    return {"application": updated, "target": entry["target"]}


def release_if_closed_unpaid(application):
    """A case that closed without paying out frees the loans it was to settle for another application."""
    if application["status"] in ("declined", "withdrawn", "expired"):
        from applications.buyouts import release_for_closed_case  # it imports the case records, which import this
        release_for_closed_case(application["id"])


def action_permission(action):
    return obj(action).get("permission") or KINDS.get(obj(action).get("kind"), {}).get("permission")


def case_workflow(application):
    flow = get_workflow_version(application.get("workflowVersion"))
    return {"flow": flow, "state": state_by_id(flow["definition"], application.get("state")) or state_by_id(flow["definition"], flow["definition"]["start"])}


def works_on_stage(viewer, state, definition=None):
    if not state or state.get("type") == "final":
        return False
    if viewer.get("role") == "admin":
        return True
    if state.get("roles") and viewer.get("role") not in state["roles"]:
        return False
    permissions = viewer.get("permissions") or []
    if state.get("type") == "offer":
        return "offers.record" in permissions
    work = {"terms": ("cases.work",), "underwriting": ("cases.work", "legal.verify")}.get(state.get("work"), ())
    if any(permission in permissions for permission in work):
        return True
    if "legal.verify" in permissions and definition and not any(entry.get("work") == "underwriting" for entry in definition.get("states") or []) and any(action.get("kind") in ("approve", "recommend") for action in state.get("actions") or []):
        return True
    return any(action_permission(action) in permissions for action in state.get("actions") or [])


def works_on(viewer, state):
    if not state or state.get("type") == "final":
        return False
    if viewer.get("role") == "admin":
        return True
    if state.get("roles") and viewer.get("role") not in state["roles"]:
        return False
    permissions = viewer.get("permissions") or []
    return "offers.record" in permissions if state.get("type") == "offer" else any(action_permission(action) in permissions for action in state.get("actions") or [])


def case_holder(application, state):
    return application.get("stateAssignee") or (None if obj(state).get("roles") else application.get("assignedOfficer")) or None


def legal_only(viewer):
    permissions = viewer.get("permissions") or []
    return "legal.verify" in permissions and "cases.work" not in permissions


def legal_holder_of(application):
    holder = obj(obj(application.get("checks")).get("legalHolder"))
    return holder.get("id") if holder.get("state") == application.get("state") else None


def holds_case(viewer, application, state):
    if viewer.get("role") == "admin":
        return True
    if not state or state.get("type") == "final":
        return False
    return case_holder(application, state) == viewer.get("id") or legal_only(viewer) and legal_holder_of(application) == viewer.get("id")


def require_holds_case(viewer, application, state):
    if not holds_case(viewer, application, state):
        fail(403, "Take the case first: only the person who has taken it at this stage can change it.", "not_taken")


def sees_branch(person, branch_id):
    return not branch_id or not person.get("branchId") or person.get("branchId") == branch_id or person.get("role") == "admin"


def claiming_branch(viewer, application, action):
    return viewer.get("branchId") if not application.get("branchId") and viewer.get("branchId") and viewer.get("role") not in ("admin", "customer") and viewer.get("scope") != "partner" and action != "note" else None


def queue_condition(viewer, alias="applications"):
    versions = [row["version"] for row in fetch_all("SELECT DISTINCT workflow_version AS version FROM applications WHERE state <> ALL(%s::text[])", [list(FINALS)]) if row["version"]]
    parts, params = [], []
    for version in versions:
        flow = get_workflow_version(version)
        mine = [state for state in flow["definition"]["states"] if works_on(viewer, state)]
        for named, column in ((True, "state_assignee"), (False, "assigned_officer")):
            states = [state["id"] for state in mine if bool(state.get("roles")) == named]
            if states:
                parts.append(f"({alias}.workflow_version = %s AND {alias}.state = ANY(%s::text[]) AND ({alias}.{column} IS NULL OR {alias}.{column} = %s))")
                params.extend([flow["version"], states, viewer["id"]])
    return ("(" + " OR ".join(parts) + f") AND {alias}.status <> 'info_requested'", params) if parts else ("false", [])
