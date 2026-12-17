"""Team → Roles: list, create, change, reset, delete and restore."""

import pytest

from _auth_helpers import actions, audit, create_role, make_user, require_two_factor, restores_server_caches, sign_in_as  # noqa: F401

# Every test here may change roles, which the Node server caches in memory for 30 s.
pytestmark = pytest.mark.usefixtures("restores_server_caches")


def test_list_roles(anon, signed_in):
    assert anon.get("/api/v1/roles", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("customer").get("/api/v1/roles", expect=403).json()["code"] == "forbidden"
    # Anyone on the staff reads them; member counts only for roles.manage.
    roles = signed_in("loan_officer").get("/api/v1/roles", expect=200).json()
    assert "removed" not in roles and "members" not in roles["roles"][0]
    roles = signed_in("admin").get("/api/v1/roles", expect=200).json()
    assert roles["removed"] == [] and [role["key"] for role in roles["roles"]] == [
        "admin", "sales_manager", "loan_officer", "rm", "legal_officer", "partner_staff", "dsa",
    ]


def test_create_roles(signed_in):
    admin = signed_in("admin")
    r = admin.post(
        "/api/v1/roles",
        json={"label": "  Field agent ", "description": " Visits customers ", "scope": "own", "permissions": ["applications.assist", "drafts.view", "drafts.view"]},
        expect=200,
    )
    role = r.json()["role"]
    assert (role["key"], role["builtIn"], role["customized"], role["permissions"]) == ("field_agent", False, True, ["applications.assist", "drafts.view"])
    assert admin.post("/api/v1/roles", json={"label": "Field Agent!", "scope": "team", "permissions": []}, expect=200).json()["role"]["key"] == "field_agent_2"
    assert admin.post("/api/v1/roles", json={"label": "Customer", "scope": "all", "permissions": []}, expect=200).json()["role"]["key"] == "customer_2"
    assert admin.post("/api/v1/roles", json={"label": "Ünïcode Désk", "scope": "partner", "permissions": ["partner.confirm"]}, expect=200).json()["role"]["key"]
    admin.get("/api/v1/roles", expect=200)
    assert actions(audit(admin, action="role.")) == ["role.created"] * 4
    # Someone can hold the new role at once.
    make_user("agent@parity.test", "Field Person", "field_agent")
    admin.get("/api/v1/users?role=field_agent", expect=200)


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"label": "X", "scope": "own", "permissions": []},
        {"label": "Field agent", "scope": "everyone", "permissions": []},
        {"label": "Field agent", "scope": "own"},
        {"label": "Field agent", "scope": "own", "permissions": "users.view"},
        {"label": "Field agent", "scope": "own", "permissions": ["users.view", "fly", "swim"]},
    ],
)
def test_create_role_needs_valid_input(signed_in, body):
    assert signed_in("admin").post("/api/v1/roles", json=body, expect=400).json()["code"] == "invalid_input"


def test_changing_roles_needs_roles_manage(anon, signed_in):
    body = {"label": "Field agent", "scope": "own", "permissions": []}
    assert anon.post("/api/v1/roles", json=body, expect=401).json()["code"] == "unauthenticated"
    assert anon.patch("/api/v1/roles/loan_officer", json=body, expect=401).json()["code"] == "unauthenticated"
    assert anon.post("/api/v1/roles/loan_officer/reset", expect=401).json()["code"] == "unauthenticated"
    assert anon.delete("/api/v1/roles/partner_staff", expect=401).json()["code"] == "unauthenticated"
    assert anon.post("/api/v1/roles/partner_staff/restore", expect=401).json()["code"] == "unauthenticated"
    manager = signed_in("sales_manager")
    assert manager.post("/api/v1/roles", json=body, expect=403).json()["code"] == "forbidden"
    assert manager.patch("/api/v1/roles/loan_officer", json=body, expect=403).json()["code"] == "forbidden"
    assert manager.post("/api/v1/roles/loan_officer/reset", expect=403).json()["code"] == "forbidden"
    assert manager.delete("/api/v1/roles/partner_staff", expect=403).json()["code"] == "forbidden"
    assert manager.post("/api/v1/roles/partner_staff/restore", expect=403).json()["code"] == "forbidden"


def test_change_and_reset_a_built_in_role(signed_in):
    admin = signed_in("admin")
    officer = signed_in("loan_officer")
    r = admin.patch("/api/v1/roles/loan_officer", json={"label": "Credit officer", "description": "Reviews cases"}, expect=200)
    assert (r.json()["role"]["label"], r.json()["role"]["customized"]) == ("Credit officer", True)
    # The change reaches people holding the role on their next request.
    assert officer.get("/api/v1/auth/me", expect=200).json()["user"]["roleLabel"] == "Credit officer"
    admin.patch("/api/v1/roles/loan_officer", json={"permissions": ["cases.work", "users.view", "users.view"], "scope": "team", "description": ""}, expect=200)
    officer.get("/api/v1/users", expect=200)
    r = admin.post("/api/v1/roles/loan_officer/reset", expect=200)
    assert (r.json()["role"]["label"], r.json()["role"]["customized"]) == ("Loan officer", False)
    assert officer.get("/api/v1/users", expect=403).json()["code"] == "forbidden"
    entries = audit(admin, action="role.")
    assert actions(entries) == ["role.reset", "role.updated", "role.updated"]
    # Resetting a role that was never changed is allowed and audited too.
    admin.post("/api/v1/roles/rm/reset", expect=200)


def test_change_a_custom_role(signed_in):
    admin = signed_in("admin")
    key = create_role(admin, "Field agent", ["drafts.view"])
    r = admin.patch(f"/api/v1/roles/{key}", json={"label": "Renamed agent", "permissions": ["drafts.view", "pipeline.view"]}, expect=200)
    assert r.json()["role"]["key"] == key
    assert admin.post(f"/api/v1/roles/{key}/reset", expect=404).json()["code"] == "not_found"


@pytest.mark.parametrize(
    "key, body, status, code",
    [
        ("admin", {"label": "Boss"}, 403, "locked_role"),
        ("no_such_role", {"label": "Boss"}, 404, "not_found"),
        ("loan_officer", {"label": " x "}, 400, "invalid_input"),
        ("loan_officer", {"scope": "galaxy"}, 400, "invalid_input"),
        ("loan_officer", {"permissions": None}, 400, "invalid_input"),
        ("loan_officer", {"permissions": ["cases.work", "time.travel"]}, 400, "invalid_input"),
    ],
)
def test_change_refusals(signed_in, key, body, status, code):
    assert signed_in("admin").patch(f"/api/v1/roles/{key}", json=body, expect=status).json()["code"] == code


@pytest.mark.parametrize("key, status, code", [("admin", 403, "locked_role"), ("no_such_role", 404, "not_found"), ("customer", 404, "not_found")])
def test_reset_refusals(signed_in, key, status, code):
    assert signed_in("admin").post(f"/api/v1/roles/{key}/reset", expect=status).json()["code"] == code


def test_delete_a_custom_role(signed_in):
    admin = signed_in("admin")
    key = create_role(admin, "Field agent", ["drafts.view"])
    assert admin.delete(f"/api/v1/roles/{key}", expect=200).json() == {"ok": True}
    assert key not in [role["key"] for role in admin.get("/api/v1/roles", expect=200).json()["roles"]]
    assert admin.delete(f"/api/v1/roles/{key}", expect=404).json()["code"] == "not_found"
    # Custom roles are gone for good: there is nothing to restore.
    assert admin.post(f"/api/v1/roles/{key}/restore", expect=404).json()["code"] == "not_found"
    assert actions(audit(admin, action="role.")) == ["role.deleted", "role.created"]


def test_delete_and_restore_a_built_in_role(signed_in):
    admin = signed_in("admin")
    require_two_factor(admin, ["partner_staff", "legal_officer"])
    admin.patch("/api/v1/roles/partner_staff", json={"label": "Partner desk"}, expect=200)
    assert admin.delete("/api/v1/roles/partner_staff", expect=200).json() == {"ok": True}
    listed = admin.get("/api/v1/roles", expect=200).json()
    assert listed["removed"] == [{"key": "partner_staff", "label": "Partner staff", "description": listed["removed"][0]["description"]}]
    # The deleted role no longer asks anyone for two-step sign-in.
    security = admin.get("/api/v1/settings", record=False, expect=200).json()["settings"]["security"]
    assert security == {"requireTwoFactorRoles": ["legal_officer"]}
    # Inviting to it is refused while it is gone.
    r = admin.post("/api/v1/users", json={"name": "Pat Partner", "email": "pat@parity.test", "role": "partner_staff"}, expect=400)
    assert r.json()["code"] == "invalid_input"
    # Restored with its defaults (the saved label went with it).
    r = admin.post("/api/v1/roles/partner_staff/restore", expect=200)
    assert (r.json()["role"]["label"], r.json()["role"]["customized"]) == ("Partner staff", False)
    assert admin.get("/api/v1/roles", expect=200).json()["removed"] == []
    assert admin.post("/api/v1/roles/partner_staff/restore", expect=404).json()["code"] == "not_found"
    assert actions(audit(admin, action="role.")) == ["role.restored", "role.deleted", "role.updated"]


def test_delete_refusals(signed_in):
    admin = signed_in("admin")
    r = admin.delete("/api/v1/roles/loan_officer", expect=409)
    assert r.json() == {"code": "role_in_use", "message": "1 person has this role. Give them another role first."}
    make_user("off@parity.test", "Off Officer", "rm", status="disabled")
    make_user("pending@parity.test", "Pending Person", "rm", status="invited", password=None)
    assert admin.delete("/api/v1/roles/rm", expect=409).json()["message"] == "3 people have this role. Give them another role first."
    assert admin.delete("/api/v1/roles/admin", expect=403).json()["code"] == "locked_role"
    assert admin.delete("/api/v1/roles/no_such_role", expect=404).json()["code"] == "not_found"


def test_a_role_named_in_the_workflow_draft_cannot_be_deleted(signed_in):
    admin = signed_in("admin")
    definition = admin.get("/api/v1/admin/workflow", record=False, check_contract=False, expect=200).json()["published"]["definition"]
    state = next(state for state in definition["states"] if state["id"] == "appraisal")
    state["roles"] = ["partner_staff"]
    admin.put("/api/v1/admin/workflow/draft", json={"definition": definition}, record=False, check_contract=False, expect=200)
    r = admin.delete("/api/v1/roles/partner_staff", expect=409)
    assert r.json()["code"] == "role_in_workflow"
    assert "Appraisal" in r.json()["message"]


def test_delegated_role_manager_cannot_climb(recorder, signed_in):
    admin = signed_in("admin")
    key = create_role(admin, "Role keeper", ["roles.manage", "drafts.view"])
    make_user("keeper@parity.test", "Kim Keeper", key)
    keeper = sign_in_as(recorder, "keeper@parity.test", "role keeper")
    r = keeper.post("/api/v1/roles", json={"label": "Bigger", "scope": "own", "permissions": ["users.view"]}, expect=403)
    assert r.json()["code"] == "beyond_own_access"
    assert keeper.post("/api/v1/roles", json={"label": "Wider", "scope": "all", "permissions": []}, expect=403).json()["code"] == "beyond_own_access"
    smaller = keeper.post("/api/v1/roles", json={"label": "Smaller", "scope": "own", "permissions": ["drafts.view"]}, expect=200).json()["role"]["key"]
    assert keeper.patch(f"/api/v1/roles/{smaller}", json={"permissions": ["users.view"]}, expect=403).json()["code"] == "beyond_own_access"
    assert keeper.patch("/api/v1/roles/loan_officer", json={"label": "Mine now"}, expect=403).json()["code"] == "beyond_own_access"
    assert keeper.post("/api/v1/roles/loan_officer/reset", expect=403).json()["code"] == "beyond_own_access"
    assert keeper.delete("/api/v1/roles/partner_staff", expect=403).json()["code"] == "beyond_own_access"
    keeper.delete(f"/api/v1/roles/{smaller}", expect=200)
    # Restoring is not limited by their own access.
    admin.delete("/api/v1/roles/partner_staff", record=False, expect=200)
    keeper.post("/api/v1/roles/partner_staff/restore", expect=200)
    keeper.get("/api/v1/roles", expect=200)
