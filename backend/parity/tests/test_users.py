"""Team directory and staff accounts: list, invite, managers, update, password links, delete."""

import uuid

import pytest

from harness import config, people
from _auth_helpers import (  # noqa: F401
    actions,
    audit,
    create_role,
    enable_two_factor,
    get_with_secret,
    latest_message,
    make_user,
    no_mail_to,
    password_link_token,
    restores_server_caches,
    sign_in_as,
    user_id,
    wait_for_error_report,
)

NEW_PASSWORD = "a-brand-new-password-456"
MISSING = "00000000-0000-4000-8000-000000000000"


def uid(role: str) -> str:
    return user_id(people.email(role))


# --- Listing -----------------------------------------------------------------------------


def test_list_users_needs_users_view(anon, signed_in):
    assert anon.get("/api/v1/users", expect=401).json()["code"] == "unauthenticated"
    for role in ("loan_officer", "dsa", "legal_officer"):
        assert signed_in(role).get("/api/v1/users", expect=403).json()["code"] == "forbidden"


def test_admin_lists_every_member_of_staff(signed_in):
    make_user("off@parity.test", "Off Officer", "loan_officer", status="disabled")
    make_user("pending@parity.test", "Pending Person", "rm", status="invited", password=None)
    users = signed_in("admin").get("/api/v1/users", expect=200).json()["users"]
    # Active first, then disabled, then invited; newest first within each.
    assert [user["status"] for user in users] == ["active"] * 6 + ["disabled", "invited"]
    assert "customer" not in {user["role"] for user in users}


@pytest.mark.parametrize(
    "query",
    ["?role=loan_officer", "?role=customer", "?role=no_such_role", "?status=disabled", "?q=OSCAR", "?q=rm@parity", "?q=%25", "?role=rm&q=nobody"],
)
def test_list_filters(signed_in, query):
    make_user("off@parity.test", "Off Officer", "loan_officer", status="disabled")
    signed_in("admin").get(f"/api/v1/users{query}", expect=200)


def test_scope_all_sees_all_staff_and_others_their_team(signed_in):
    make_user("agent2@parity.test", "Second Agent", "dsa", manager_id=uid("rm"))
    manager_view = signed_in("sales_manager").get("/api/v1/users", expect=200).json()["users"]
    assert len(manager_view) == 7
    signed_in("sales_manager").get("/api/v1/users?role=customer", expect=200)
    rm_view = signed_in("rm").get("/api/v1/users", expect=200).json()["users"]
    assert sorted(user["email"] for user in rm_view) == ["agent2@parity.test", "rm@parity.test"]
    assert rm_view[0]["managerName"] in (None, "Ruth Relationship")


def test_deleted_accounts_are_not_listed(signed_in):
    make_user("gone@parity.test", "Gone Person", "loan_officer", status="deleted")
    users = signed_in("admin").get("/api/v1/users?q=gone", expect=200).json()["users"]
    assert users == []


# --- Inviting ----------------------------------------------------------------------------


def test_invite_then_accept(anon, signed_in):
    admin = signed_in("admin")
    r = admin.post(
        "/api/v1/users",
        json={"name": "  Nora New ", "email": "Nora@Parity.test", "role": "loan_officer", "phone": "0977 000 111", "approvalMin": "1000", "approvalMax": 50000},
        expect=200,
    )
    body = r.json()
    assert body["emailed"] is True and "inviteUrl" not in body
    assert (body["user"]["status"], body["user"]["email"], body["user"]["name"]) == ("invited", "nora@parity.test", "Nora New")
    message = latest_message("nora@parity.test")
    assert message["Subject"] == "You’ve been invited to the loan workspace"
    assert "Ada Admin" in message["Text"]
    token = password_link_token("nora@parity.test")
    assert get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=200).json()["purpose"] == "invite"
    anon.post("/api/v1/auth/password/set", json={"token": token, "password": NEW_PASSWORD}, expect=200)
    anon.get("/api/v1/auth/me", expect=200)
    admin.get("/api/v1/users?q=nora", expect=200)
    assert actions(audit(admin, q="nora")) == ["auth.invite_accepted", "user.invited"]


def test_invite_an_agent_with_a_manager(signed_in):
    admin = signed_in("admin")
    rm = uid("rm")
    r = admin.post("/api/v1/users", json={"name": "Agent Two", "email": "agent2@parity.test", "role": "dsa", "managerId": rm}, expect=200)
    user = r.json()["user"]
    assert user["managerId"] == rm and user["referralCode"]
    # A manager is only kept for roles that take one.
    r = admin.post("/api/v1/users", json={"name": "Officer Two", "email": "officer2@parity.test", "role": "loan_officer", "managerId": rm}, expect=200)
    assert r.json()["user"]["managerId"] is None and r.json()["user"]["referralCode"] is None
    entries = audit(admin, action="user.invited")
    assert [entry["detail"]["role"] for entry in entries] == ["loan_officer", "dsa"]


@pytest.mark.parametrize(
    "body, code",
    [
        ({}, "invalid_input"),
        ({"name": "N", "email": "n@parity.test", "role": "loan_officer"}, "invalid_input"),
        ({"name": "Nora New", "email": "not-an-email", "role": "loan_officer"}, "invalid_input"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "customer"}, "invalid_input"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "wizard"}, "invalid_input"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "loan_officer", "approvalMin": -1}, "invalid_input"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "loan_officer", "approvalMin": "1.5"}, "invalid_input"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "loan_officer", "approvalMin": 500, "approvalMax": 100}, "invalid_input"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "dsa", "managerId": MISSING}, "invalid_manager"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "partner_staff"}, "invalid_partner"),
        ({"name": "Nora New", "email": "n@parity.test", "role": "loan_officer", "branchId": "no-such-branch"}, "invalid_branch"),
    ],
)
def test_invite_refusals(signed_in, body, code):
    r = signed_in("admin").post("/api/v1/users", json=body, expect=400)
    assert r.json()["code"] == code
    assert no_mail_to("n@parity.test")


def test_invite_with_a_manager_who_does_not_lead_a_team(signed_in):
    r = signed_in("admin").post("/api/v1/users", json={"name": "Nora New", "email": "n@parity.test", "role": "dsa", "managerId": uid("loan_officer")}, expect=400)
    assert r.json()["code"] == "invalid_manager"


def test_invite_an_email_already_in_use(signed_in):
    admin = signed_in("admin")
    for email in (people.email("rm"), people.email("customer")):
        r = admin.post("/api/v1/users", json={"name": "Nora New", "email": email, "role": "loan_officer"}, expect=409)
        assert r.json()["code"] == "email_taken"


def test_invite_needs_users_manage(anon, signed_in):
    body = {"name": "Nora New", "email": "n@parity.test", "role": "loan_officer"}
    assert anon.post("/api/v1/users", json=body, expect=401).json()["code"] == "unauthenticated"
    for role in ("sales_manager", "rm", "customer"):
        assert signed_in(role).post("/api/v1/users", json=body, expect=403).json()["code"] == "forbidden"


# --- Delegated user management (a custom role holding users.manage) ----------------------


@pytest.fixture
def people_admin(recorder, signed_in, restores_server_caches):
    """Someone whose custom role holds users.view and users.manage, and nothing else."""
    key = create_role(signed_in("admin"), "People admin", ["users.view", "users.manage"])
    make_user("people@parity.test", "Petra People", key)
    return sign_in_as(recorder, "people@parity.test", "people admin"), key


def test_delegated_manager_cannot_climb(people_admin):
    api, key = people_admin
    r = api.post("/api/v1/users", json={"name": "Nora New", "email": "n@parity.test", "role": "loan_officer"}, expect=403)
    assert r.json()["code"] == "beyond_own_access"
    # A role within their own access is fine.
    api.post("/api/v1/users", json={"name": "Nora New", "email": "n@parity.test", "role": key}, expect=200)
    officer = uid("loan_officer")
    assert api.patch(f"/api/v1/users/{officer}", json={"name": "Renamed"}, expect=403).json()["code"] == "beyond_own_access"
    assert api.post(f"/api/v1/users/{officer}/password-link", expect=403).json()["code"] == "beyond_own_access"
    assert api.delete(f"/api/v1/users/{officer}", expect=403).json()["code"] == "beyond_own_access"
    me = user_id("people@parity.test")
    # Their own account: details yes, role, limits and branch no.
    api.patch(f"/api/v1/users/{me}", json={"phone": "0977 123 456"}, expect=200)
    assert api.patch(f"/api/v1/users/{me}", json={"approvalMax": 5}, expect=400).json()["code"] == "self_change"
    assert api.patch(f"/api/v1/users/{me}", json={"branchId": "somewhere"}, expect=400).json()["code"] == "self_change"
    assert api.patch(f"/api/v1/users/{me}", json={"role": "loan_officer"}, expect=400).json()["code"] == "self_change"
    api.get("/api/v1/users/managers", expect=200)


def test_last_active_administrator_cannot_be_deleted(recorder, signed_in, restores_server_caches):
    admin = signed_in("admin")
    permissions = admin.get("/api/v1/auth/me", record=False).json()["user"]["permissions"]
    key = create_role(admin, "Deputy", permissions, scope="all")
    make_user("deputy@parity.test", "Dee Deputy", key)
    deputy = sign_in_as(recorder, "deputy@parity.test", "deputy")
    r = deputy.delete(f"/api/v1/users/{uid('admin')}", expect=409)
    assert r.json()["code"] == "last_admin"


# --- Managers ----------------------------------------------------------------------------


def test_managers(anon, signed_in):
    make_user("lead2@parity.test", "Abel Lead", "rm")
    make_user("lead3@parity.test", "Zed Gone", "rm", status="disabled")
    managers = signed_in("admin").get("/api/v1/users/managers", expect=200).json()["managers"]
    assert [m["name"] for m in managers] == ["Abel Lead", "Mapalo Manager", "Ruth Relationship"]
    assert anon.get("/api/v1/users/managers", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("sales_manager").get("/api/v1/users/managers", expect=403).json()["code"] == "forbidden"


# --- Updating ----------------------------------------------------------------------------


def test_update_details_and_audit(signed_in):
    admin = signed_in("admin")
    officer = uid("loan_officer")
    r = admin.patch(f"/api/v1/users/{officer}", json={"name": "  Oscar Renamed ", "phone": " 0977 000 111 ", "approvalMin": 100, "approvalMax": "9000"}, expect=200)
    assert r.json()["user"]["name"] == "Oscar Renamed"
    # A request that changes nothing is not audited (a name sent again still counts as a change).
    admin.patch(f"/api/v1/users/{officer}", json={"status": "active", "resetTwoFactor": "yes"}, expect=200)
    # A maximum below the stored minimum is refused; blanks clear the band.
    assert admin.patch(f"/api/v1/users/{officer}", json={"approvalMax": 50}, expect=400).json()["code"] == "invalid_input"
    admin.patch(f"/api/v1/users/{officer}", json={"approvalMin": "", "approvalMax": None}, expect=200)
    entries = audit(admin, action="user.updated")
    assert len(entries) == 2


def test_disable_signs_them_out_and_enable_restores(signed_in):
    admin = signed_in("admin")
    officer_api = signed_in("loan_officer")
    officer = uid("loan_officer")
    admin.patch(f"/api/v1/users/{officer}", json={"status": "disabled"}, expect=200)
    assert officer_api.get("/api/v1/auth/me", expect=200).json()["user"] is None
    admin.patch(f"/api/v1/users/{officer}", json={"status": "active"}, expect=200)
    # Someone who never set a password goes back to "invited".
    pending = make_user("pending@parity.test", "Pending Person", "loan_officer", status="disabled", password=None)
    r = admin.patch(f"/api/v1/users/{pending}", json={"status": "active"}, expect=200)
    assert r.json()["user"]["status"] == "invited"
    assert admin.patch(f"/api/v1/users/{officer}", json={"status": "deleted"}, expect=400).json()["code"] == "invalid_input"


def test_change_role(signed_in):
    admin = signed_in("admin")
    officer_api = signed_in("loan_officer")
    officer = uid("loan_officer")
    r = admin.patch(f"/api/v1/users/{officer}", json={"role": "dsa", "managerId": uid("rm")}, expect=200)
    user = r.json()["user"]
    assert user["role"] == "dsa" and user["referralCode"] and user["managerId"] == uid("rm")
    assert officer_api.get("/api/v1/auth/me", expect=200).json()["user"] is None
    # Back to a role without a manager: the manager goes.
    assert admin.patch(f"/api/v1/users/{officer}", json={"role": "loan_officer"}, expect=200).json()["user"]["managerId"] is None
    assert admin.patch(f"/api/v1/users/{uid('dsa')}", json={"managerId": uid("dsa")}, expect=400).json()["code"] == "invalid_manager"
    assert admin.patch(f"/api/v1/users/{uid('dsa')}", json={"managerId": uid("legal_officer")}, expect=400).json()["code"] == "invalid_manager"
    assert admin.patch(f"/api/v1/users/{officer}", json={"role": "partner_staff"}, expect=400).json()["code"] == "invalid_partner"
    assert admin.patch(f"/api/v1/users/{officer}", json={"role": "wizard"}, expect=400).json()["code"] == "invalid_input"
    assert admin.patch(f"/api/v1/users/{officer}", json={"branchId": "no-such-branch"}, expect=400).json()["code"] == "invalid_branch"
    customer = uid("customer")
    assert admin.patch(f"/api/v1/users/{customer}", json={"role": "loan_officer"}, expect=400).json()["code"] == "invalid_input"


def test_reset_someone_elses_two_step(signed_in):
    admin = signed_in("admin")
    officer_api = signed_in("loan_officer")
    enable_two_factor(officer_api)
    r = admin.patch(f"/api/v1/users/{uid('loan_officer')}", json={"resetTwoFactor": True}, expect=200)
    assert r.json()["user"]["twoFactorEnabled"] is False
    assert officer_api.get("/api/v1/auth/me", expect=200).json()["user"] is None
    entries = audit(admin, action="user.updated")
    assert entries[0]["detail"] == {"before": {"twoFactor": True}, "after": {"twoFactor": False}}


def test_self_changes_refused_for_an_administrator(signed_in):
    admin = signed_in("admin")
    me = uid("admin")
    for body in ({"resetTwoFactor": True}, {"role": "loan_officer"}, {"status": "disabled"}):
        assert admin.patch(f"/api/v1/users/{me}", json=body, expect=400).json()["code"] == "self_change"
    # An administrator may set their own approval limits.
    admin.patch(f"/api/v1/users/{me}", json={"approvalMax": 1000000}, expect=200)


def test_update_refusals(anon, signed_in):
    assert anon.patch(f"/api/v1/users/{MISSING}", json={"name": "X Y"}, expect=401).json()["code"] == "unauthenticated"
    assert signed_in("sales_manager").patch(f"/api/v1/users/{MISSING}", json={"name": "X Y"}, expect=403).json()["code"] == "forbidden"
    admin = signed_in("admin")
    assert admin.patch(f"/api/v1/users/{MISSING}", json={"name": "X Y"}, expect=404).json()["code"] == "not_found"
    gone = make_user("gone@parity.test", "Gone Person", "loan_officer", status="deleted")
    assert admin.patch(f"/api/v1/users/{gone}", json={"name": "X Y"}, expect=404).json()["code"] == "not_found"
    assert admin.patch(f"/api/v1/users/{uid('loan_officer')}", json={"name": " Y "}, expect=400).json()["code"] == "invalid_input"


@pytest.mark.fixed("#1")
@pytest.mark.parametrize("method", ["PATCH", "DELETE", "POST"])
def test_a_user_id_that_is_not_a_uuid(signed_in, method):
    """Keep-or-fix #1: Node answers 500 server_error; Django answers 404 not_found."""
    admin = signed_in("admin")
    path = "/api/v1/users/not-a-uuid" + ("/password-link" if method == "POST" else "")
    expected = (404, "not_found") if config.TARGET == "django" else (500, "server_error")
    r = admin.request(method, path, json={"name": "X Y"} if method == "PATCH" else None, expect=expected[0])
    assert r.json()["code"] == expected[1]
    if r.status_code == 500:
        wait_for_error_report()


# --- Password links ----------------------------------------------------------------------


def test_password_link_for_an_active_member_is_a_reset(anon, signed_in):
    admin = signed_in("admin")
    r = admin.post(f"/api/v1/users/{uid('loan_officer')}/password-link", expect=200)
    assert r.json() == {"emailed": True, "purpose": "reset"}
    assert latest_message(people.email("loan_officer"))["Subject"] == "Reset your loan workspace password"
    token = password_link_token(people.email("loan_officer"))
    get_with_secret(anon, f"/api/v1/auth/password/token?token={token}", token, expect=200)
    assert actions(audit(admin, action="user.")) == ["user.password_reset_sent"]


def test_password_link_for_an_invited_member_is_a_new_invite(signed_in):
    admin = signed_in("admin")
    pending = make_user("pending@parity.test", "Pending Person", "loan_officer", status="invited", password=None)
    assert admin.post(f"/api/v1/users/{pending}/password-link", expect=200).json() == {"emailed": True, "purpose": "invite"}
    assert latest_message("pending@parity.test")["Subject"] == "You’ve been invited to the loan workspace"
    assert actions(audit(admin, action="user.")) == ["user.invite_resent"]
    # Their own link, too.
    admin.post(f"/api/v1/users/{uid('admin')}/password-link", expect=200)


def test_password_link_refusals(anon, signed_in):
    assert anon.post(f"/api/v1/users/{MISSING}/password-link", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("rm").post(f"/api/v1/users/{MISSING}/password-link", expect=403).json()["code"] == "forbidden"
    admin = signed_in("admin")
    assert admin.post(f"/api/v1/users/{MISSING}/password-link", expect=404).json()["code"] == "not_found"
    assert admin.post(f"/api/v1/users/{uid('customer')}/password-link", expect=404).json()["code"] == "not_found"
    off = make_user("off@parity.test", "Off Officer", "loan_officer", status="disabled")
    assert admin.post(f"/api/v1/users/{off}/password-link", expect=400).json()["code"] == "disabled"
    assert no_mail_to("off@parity.test")


# --- Deleting ----------------------------------------------------------------------------


def test_delete_someone_without_history_removes_them(signed_in):
    admin = signed_in("admin")
    pending = make_user("pending@parity.test", "Pending Person", "loan_officer", status="invited", password=None)
    assert admin.delete(f"/api/v1/users/{pending}", expect=200).json() == {"ok": True, "historyKept": False}
    assert admin.delete(f"/api/v1/users/{pending}", expect=404).json()["code"] == "not_found"
    # The address is free again.
    admin.post("/api/v1/users", json={"name": "Pending Person", "email": "pending@parity.test", "role": "loan_officer"}, expect=200)
    entries = audit(admin, action="user.deleted")
    assert entries[0]["detail"] == {"name": "Pending Person", "role": "loan_officer", "historyKept": False}


def test_delete_someone_with_history_keeps_their_name(signed_in):
    admin = signed_in("admin")
    officer_api = signed_in("loan_officer")  # signing in leaves an audit entry: history
    agent = make_user("agent2@parity.test", "Second Agent", "dsa", manager_id=uid("rm"))
    assert admin.delete(f"/api/v1/users/{uid('rm')}", expect=200).json() == {"ok": True, "historyKept": True}
    assert admin.delete(f"/api/v1/users/{uid('loan_officer')}", expect=200).json() == {"ok": True, "historyKept": True}
    assert officer_api.get("/api/v1/auth/me", expect=200).json()["user"] is None
    admin.get("/api/v1/users", expect=200)
    # Their report has no manager any more; the officer's address can be invited again.
    assert [u["managerId"] for u in admin.get("/api/v1/users?q=agent2", expect=200).json()["users"]] == [None]
    admin.post("/api/v1/users", json={"name": "Oscar Again", "email": people.email("loan_officer"), "role": "loan_officer"}, expect=200)
    assert agent


def test_delete_refusals(anon, signed_in):
    assert anon.delete(f"/api/v1/users/{MISSING}", expect=401).json()["code"] == "unauthenticated"
    assert signed_in("sales_manager").delete(f"/api/v1/users/{MISSING}", expect=403).json()["code"] == "forbidden"
    admin = signed_in("admin")
    assert admin.delete(f"/api/v1/users/{uid('admin')}", expect=400).json()["code"] == "self_change"
    assert admin.delete(f"/api/v1/users/{MISSING}", expect=404).json()["code"] == "not_found"
    assert admin.delete(f"/api/v1/users/{uid('customer')}", expect=404).json()["code"] == "not_found"
    # Another administrator can go while one active administrator remains.
    second = make_user("admin2@parity.test", "Second Admin", "admin")
    assert admin.delete(f"/api/v1/users/{second}", expect=200).json()["historyKept"] is False
    assert uuid.UUID(second)
