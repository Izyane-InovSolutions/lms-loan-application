"""Workflow editor, staff summaries and document-stage configuration."""
import copy

from core.audit import record_audit
from core.contract import documented
from core.http import body, fail
from core.rbac import require_user
from core.roles import list_roles
from core.security._js import js_string, js_truthy
from core.settings_store import get_setting
from staff.db import execute, fetch_all, fetch_one, now
from staff.inputs import text
from staff.views.users import js_to_number
from .definition import FINALS, TEMPLATE_LABELS, analyze, array, obj, sanitize, state_by_id, state_documents, validate
from . import versions


def payload(request):
    return obj(body(request))


def document_kinds():
    return [{"key": key, "label": label, "requiresSignature": True, "retired": False} for key, label in TEMPLATE_LABELS.items()] + [
        {"key": entry.get("key"), "label": entry.get("label"), "requiresSignature": js_truthy(entry.get("requiresSignature")), "retired": js_truthy(entry.get("retired"))}
        for entry in get_setting("documents").get("kinds", [])]


def validation(definition):
    return validate(definition, roles=[{key: role[key] for key in ("key", "label", "permissions")} for role in list_roles()], document_kinds=document_kinds())


def describe(flow):
    return {key: flow[key] for key in ("version", "legacy", "definition", "publishedAt")}


def draft_description(draft):
    return {key: draft[key] for key in ("definition", "note", "updatedAt")}


def summarize(flow):
    return {"version": flow["version"], "legacy": flow["legacy"], "start": flow["definition"]["start"],
            "states": [{"id": state["id"], "label": state["label"], "type": state["type"], **{key: state.get(key, default) for key, default in (("roles", []), ("products", []), ("askApplicant", False), ("trackProgress", False), ("disabled", False), ("appraisal", False), ("work", None))}} for state in flow["definition"]["states"]],
            **{key: flow["analysis"][key] for key in ("order", "categories", "phases")}}


@documented("GET", "/api/v1/workflow")
def staff_workflow(request):
    require_user(request, staff=True)
    current = versions.get_published_workflow()
    rows = fetch_all("SELECT workflow_version AS version, count(*)::int AS count FROM applications WHERE state <> ALL(%s::text[]) GROUP BY workflow_version", [list(FINALS)])
    older = [row["version"] for row in rows if row["version"] and row["version"] != current["version"]]
    return {"current": summarize(current), "versions": [summarize(versions.get_workflow_version(version)) for version in older]}


@documented("GET", "/api/v1/admin/workflow")
def editor(request):
    require_user(request, permission="settings.manage")
    published, draft = versions.get_published_workflow(), versions.get_draft_workflow()
    return {"published": describe(published), "draft": draft_description(draft) if draft else None, "history": versions.list_workflow_history(), "documentKinds": document_kinds()}


@documented("PUT", "/api/v1/admin/workflow/draft")
def save_draft(request):
    actor = require_user(request, permission="settings.manage")
    data = payload(request)
    definition = sanitize(data.get("definition"))
    draft = versions.save_draft_workflow(definition, text(data.get("note"), 300) or None, actor)
    record_audit(request=request, actor=actor, action="workflow.draft_saved", entity_type="workflow", detail={"states": len(definition["states"])})
    return {"draft": draft_description(draft), "validation": validation(definition)}


@documented("DELETE", "/api/v1/admin/workflow/draft")
def discard_draft(request):
    actor = require_user(request, permission="settings.manage")
    versions.discard_draft_workflow()
    record_audit(request=request, actor=actor, action="workflow.draft_discarded", entity_type="workflow")
    return {"ok": True}


@documented("POST", "/api/v1/admin/workflow/publish")
def publish(request):
    actor = require_user(request, permission="settings.manage")
    draft = versions.get_draft_workflow()
    if not draft:
        fail(400, "Save a draft before publishing.", "no_draft")
    errors = validation(draft["definition"])["errors"]
    if errors:
        fail(400, "Fix these first: " + " ".join(error["message"] for error in errors), "invalid_workflow", {"errors": errors})
    published = versions.publish_draft_workflow(actor, text(payload(request).get("note"), 300) or None)
    record_audit(request=request, actor=actor, action="workflow.published", entity_type="workflow", detail={"version": published["version"]})
    return {"published": describe(published)}


@documented("POST", "/api/v1/admin/workflow/restore")
def restore(request):
    actor = require_user(request, permission="settings.manage")
    version = js_to_number(payload(request).get("version"))
    if not version.is_integer() or version < 1:
        fail(400, "Choose a version to restore.", "invalid_version")
    row = fetch_one("SELECT definition FROM workflow_versions WHERE version = %s AND status <> 'draft' LIMIT 1", [int(version)])
    if not row:
        fail(404, "That version does not exist.", "not_found")
    definition = sanitize(row["definition"])
    draft = versions.save_draft_workflow(definition, f"Restored from version {int(version)}", actor)
    record_audit(request=request, actor=actor, action="workflow.version_restored", entity_type="workflow", detail={"fromVersion": int(version)})
    return {"draft": draft_description(draft), "validation": validation(definition)}


def older_count(version):
    return fetch_one("SELECT count(*)::int AS count FROM applications WHERE state <> ALL(%s::text[]) AND workflow_version <> %s", [list(FINALS), version])["count"]


@documented("POST", "/api/v1/admin/workflow/move-cases")
def move_cases(request):
    actor = require_user(request, permission="settings.manage")
    current = versions.get_published_workflow()
    rows = fetch_all("SELECT id, state, status, workflow_version, version FROM applications WHERE state <> ALL(%s::text[]) AND workflow_version <> %s", [list(FINALS), current["version"]])
    moved = 0
    for row in rows:
        target = state_by_id(current["definition"], row["state"])
        if not target or target.get("type") == "final" or target.get("disabled"):
            continue
        status = "info_requested" if row["status"] == "info_requested" and target.get("askApplicant") else current["analysis"]["categories"][target["id"]]
        moved += execute("UPDATE applications SET workflow_version = %s, status = %s, info_request = CASE WHEN %s = 'info_requested' THEN info_request ELSE NULL END, version = %s, updated_at = %s WHERE id = %s AND version = %s", [current["version"], status, status, row["version"] + 1, now(), row["id"], row["version"]])
    detail = {"version": current["version"], "moved": moved, "kept": len(rows) - moved}
    record_audit(request=request, actor=actor, action="workflow.cases_moved", entity_type="workflow", detail=detail)
    return {"moved": moved, "kept": len(rows) - moved}


def document_stages(definition):
    states = [state for state in definition.get("states", []) if state.get("type") != "final" and not state.get("disabled")]
    sending = {}
    for state in states:
        for entry in state_documents(state, definition):
            sending.setdefault(entry["kind"], []).append({"stateId": state["id"], "required": js_truthy(entry.get("required"))})
    return {"states": [{key: state[key] for key in ("id", "label", "type")} for state in states], "sending": sending}


@documented("GET", "/api/v1/admin/workflow/documents")
def get_document_stages(request):
    require_user(request, permission="settings.manage")
    return document_stages(versions.get_published_workflow()["definition"])


@documented("PUT", "/api/v1/admin/workflow/documents/{kind}")
def save_document_stages(request, kind):
    actor = require_user(request, permission="settings.manage")
    selected = next((entry for entry in document_kinds() if entry["key"] == kind and not entry["retired"]), None)
    if not selected:
        fail(404, "That document doesn’t exist.", "not_found")
    if versions.get_draft_workflow():
        fail(409, "Someone has the workflow open in the editor with unpublished changes. Publish or discard that draft first.", "draft_open")
    published = versions.get_published_workflow()
    wanted = {}
    for entry in array(payload(request).get("stages")):
        entry = obj(entry)
        wanted[js_string(entry["stateId"]) if "stateId" in entry else "undefined"] = js_truthy(entry.get("required"))
    definition = copy.deepcopy(published["definition"])
    for state in definition.get("states", []):
        if state.get("type") == "final":
            continue
        others = [entry for entry in state_documents(state, published["definition"]) if entry.get("kind") != kind]
        state["documents"] = [*others, {"kind": kind, "required": wanted[state["id"]]}] if state["id"] in wanted else others
    if any(not any(state.get("id") == id and state.get("type") != "final" for state in definition.get("states", [])) for id in wanted):
        fail(400, "Choose stages of the published workflow.", "invalid_input")
    errors = validation(definition)["errors"]
    if errors:
        fail(400, " ".join(error["message"] for error in errors), "invalid_workflow")
    note = f"Documents: where the {selected['label'].lower()} is sent"
    versions.save_draft_workflow(definition, note, actor)
    version = versions.publish_draft_workflow(actor, note)
    record_audit(request=request, actor=actor, action="workflow.published", entity_type="workflow", detail={"version": version["version"], "document": kind, "stages": list(wanted)})
    return {**document_stages(version["definition"]), "version": version["version"], "openOnOlder": older_count(version["version"])}


ROUTES = [("GET", "/admin/workflow/documents", get_document_stages), ("PUT", "/admin/workflow/documents/:kind", save_document_stages), ("GET", "/workflow", staff_workflow), ("GET", "/admin/workflow", editor), ("PUT", "/admin/workflow/draft", save_draft), ("DELETE", "/admin/workflow/draft", discard_draft), ("POST", "/admin/workflow/publish", publish), ("POST", "/admin/workflow/move-cases", move_cases), ("POST", "/admin/workflow/restore", restore)]
