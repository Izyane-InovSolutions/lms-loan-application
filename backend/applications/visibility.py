"""Application scope, stage history and branches (api/_lib/visibility.js)."""
from staff.db import fetch_all
from workflow.runtime import works_on_stage
from workflow.versions import get_published_workflow, get_workflow_version


def unrestricted(viewer):
    return viewer.get("role") in ("admin", "customer") or viewer.get("scope") == "partner"


def branch_condition(viewer, alias="applications"):
    return ("true", []) if unrestricted(viewer) or not viewer.get("branchId") else (f"({alias}.branch_id = %s OR {alias}.branch_id IS NULL)", [viewer["branchId"]])


def visible_stage_pairs(viewer, published=None):
    current = published or get_published_workflow()
    versions = [current["version"], *[row["version"] for row in fetch_all("SELECT DISTINCT workflow_version AS version FROM applications") if row["version"]]]
    pairs, seen = [], set()
    for version in dict.fromkeys(versions):
        flow = current if version == current["version"] else get_workflow_version(version)
        if flow["version"] in seen:
            continue
        seen.add(flow["version"])
        pairs.extend((flow["version"], state["id"]) for state in flow["definition"].get("states") or [] if works_on_stage(viewer, state, flow["definition"]))
    return pairs


def stage_condition(viewer, alias="applications"):
    if unrestricted(viewer):
        return "true", []
    published = get_published_workflow()
    by_version = {}
    for version, state in visible_stage_pairs(viewer, published):
        by_version.setdefault(version, []).append(state)
    parts, params = [], []
    for version, states in by_version.items():
        condition = f"({alias}.workflow_version = %s OR {alias}.workflow_version IS NULL)" if version == published["version"] else f"{alias}.workflow_version = %s"
        parts.append(f"({condition} AND {alias}.state = ANY(%s::text[]))")
        params.extend([version, states])
    worked = [f"{alias}.{column} = %s" for column in ("sourced_by", "assigned_officer", "assigned_rm", "state_assignee")]
    params.extend([viewer["id"]] * 4)
    worked.append(f"EXISTS (SELECT 1 FROM application_events los_event WHERE los_event.application_id = {alias}.id AND los_event.actor_id = %s)")
    params.append(viewer["id"])
    if "obligations.verify" in (viewer.get("permissions") or []):
        # Settlement figures and clearance letters are verified at any stage, by someone who may work on none of them.
        worked.append(f"EXISTS (SELECT 1 FROM loan_buyouts los_buyout WHERE los_buyout.application_id = {alias}.id) OR EXISTS (SELECT 1 FROM non_performing_accounts los_account WHERE los_account.application_id = {alias}.id)")
    if "cases.decide" in (viewer.get("permissions") or []):
        # A changed split is approved again when the case is already at payout, where an approver may not work.
        worked.append(f"EXISTS (SELECT 1 FROM loan_reapprovals los_reapproval WHERE los_reapproval.application_id = {alias}.id AND los_reapproval.status = 'pending')")
    if viewer.get("scope") == "team" or "team.lead" in (viewer.get("permissions") or []):
        worked.append(f"{alias}.sourced_by IN (SELECT id FROM users WHERE manager_id = %s)")
        params.append(viewer["id"])
    return "(" + " OR ".join([*parts, *worked]) + ")", params


def scope_applications(viewer, alias="applications"):
    if viewer.get("role") == "customer":
        return f"({alias}.customer_id = %s OR {alias}.applicant_email = %s)", [viewer["id"], viewer["email"]]
    scope = viewer.get("scope")
    if scope == "all":
        return "true", []
    own = f"({alias}.sourced_by = %s OR {alias}.assigned_officer = %s)"
    if scope == "team":
        return f"({own} OR {alias}.assigned_rm = %s OR {alias}.sourced_by IN (SELECT id FROM users WHERE manager_id = %s))", [viewer["id"]] * 4
    return (own, [viewer["id"]] * 2) if scope == "own" else ("false", [])


def scope_for(viewer, alias="applications"):
    conditions = [scope_applications(viewer, alias), stage_condition(viewer, alias), branch_condition(viewer, alias)]
    return " AND ".join("(" + sql + ")" for sql, _ in conditions), [value for _, params in conditions for value in params]
