"""Team role endpoints (api/_handlers/roles.js)."""
from core.audit import record_audit
from core.contract import documented
from core.http import body
from core.rbac import can, require_user
from core.roles import list_roles
from staff import roles


def summary(role):
    return {key: role[key] for key in ("label", "scope", "permissions")}


def payload(request):
    data = body(request)
    return data if isinstance(data, dict) else {}


@documented("GET", "/api/v1/roles")
def list_all(request):
    viewer = require_user(request, staff=True)
    found = list_roles()
    if not can(viewer, "roles.manage"):
        return {"roles": found}
    counts = roles.role_member_counts()
    return {"roles": [{**role, "members": counts.get(role["key"], 0)} for role in found], "removed": roles.list_removed_roles()}


@documented("POST", "/api/v1/roles")
def create(request):
    actor = require_user(request, permission="roles.manage")
    role = roles.create_role(payload(request), actor)
    record_audit(request=request, actor=actor, action="role.created", entity_type="role", detail={"key": role["key"], **summary(role)})
    return {"role": role}


def changed(request, key, reset=False):
    actor = require_user(request, permission="roles.manage")
    result = roles.reset_role(key, actor, check=roles.keep_workflow_working) if reset else roles.update_role(key, payload(request), actor, check=roles.keep_workflow_working)
    record_audit(request=request, actor=actor, action="role.reset" if reset else "role.updated", entity_type="role", detail={"key": key, "before": summary(result["before"]), "after": summary(result["after"])})
    return {"role": result["after"]}


@documented("PATCH", "/api/v1/roles/{key}")
def update(request, key):
    return changed(request, key)


@documented("POST", "/api/v1/roles/{key}/reset")
def reset(request, key):
    return changed(request, key, reset=True)


@documented("DELETE", "/api/v1/roles/{key}")
def remove(request, key):
    actor = require_user(request, permission="roles.manage")
    removed = roles.delete_role(key, actor, check=roles.not_in_workflow)
    record_audit(request=request, actor=actor, action="role.deleted", entity_type="role", detail={"key": key, **summary(removed)})
    return {"ok": True}


@documented("POST", "/api/v1/roles/{key}/restore")
def restore(request, key):
    actor = require_user(request, permission="roles.manage")
    role = roles.restore_role(key, actor)
    record_audit(request=request, actor=actor, action="role.restored", entity_type="role", detail={"key": key, **summary(role)})
    return {"role": role}


ROUTES = [("GET", "/roles", list_all), ("POST", "/roles", create), ("PATCH", "/roles/:key", update), ("POST", "/roles/:key/reset", reset), ("DELETE", "/roles/:key", remove), ("POST", "/roles/:key/restore", restore)]
