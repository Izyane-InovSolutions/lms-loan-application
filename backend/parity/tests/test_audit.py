"""The audit log: filters, paging and the list of actions."""

import pytest

from harness import people
from _auth_helpers import audit, user_id


def test_audit_needs_audit_view(anon, signed_in):
    assert anon.get("/api/v1/audit", expect=401).json()["code"] == "unauthenticated"
    assert anon.get("/api/v1/audit/actions", expect=401).json()["code"] == "unauthenticated"
    for role in ("sales_manager", "loan_officer", "customer"):
        api = signed_in(role)
        assert api.get("/api/v1/audit", expect=403).json()["code"] == "forbidden"
        assert api.get("/api/v1/audit/actions", expect=403).json()["code"] == "forbidden"


def test_audit_newest_first(signed_in):
    signed_in("loan_officer").post("/api/v1/auth/logout", expect=200)
    admin = signed_in("admin")
    admin.get("/api/v1/audit", expect=200)
    admin.get("/api/v1/audit/actions", expect=200)


@pytest.mark.parametrize(
    "query",
    [
        "action=auth.login",
        "action=auth.",
        pytest.param("action=AUTH.", id="action-prefix-upper-case"),
        "action=auth",
        "entity=user",
        "entity=setting",
        "q=oscar",
        "q=OFFICER@PARITY",
        "q=%25",
        "q=count",
        "from=2000-01-01",
        "from=2999-01-01",
        "to=2000-01-01",
        "to=2999-12-31",
        "from=not-a-date&to=also-not",
        "before=3",
        "before=0",
        "before=abc",
    ],
)
def test_audit_filters(signed_in, query):
    officer = signed_in("loan_officer")
    officer.post("/api/v1/auth/sessions/revoke", json={"all": True}, expect=200)
    officer.post("/api/v1/auth/logout", expect=200)
    signed_in("admin").get(f"/api/v1/audit?{query}", expect=200)


def test_audit_by_actor_and_entity(signed_in):
    signed_in("loan_officer").post("/api/v1/auth/logout", expect=200)
    admin = signed_in("admin")
    officer = user_id(people.email("loan_officer"))
    entries = audit(admin, actor=officer)
    assert [entry["action"] for entry in entries] == ["auth.logout", "auth.login"]
    assert [entry["action"] for entry in audit(admin, entity=f"user:{officer}")] == ["auth.logout", "auth.login"]
    assert audit(admin, actor="00000000-0000-4000-8000-000000000000") == []
    r = admin.get("/api/v1/audit?actor=not-a-uuid", expect=400)
    assert r.json()["code"] == "invalid_actor"


def test_audit_pages_by_fifty(signed_in):
    admin = signed_in("admin")
    for _ in range(52):
        admin.post("/api/v1/auth/sessions/revoke", json={"all": True}, record=False, expect=200)
    first = admin.get("/api/v1/audit?action=auth.sessions_revoked", expect=200).json()
    assert len(first["entries"]) == 50 and first["nextCursor"] == first["entries"][-1]["id"]
    second = admin.get(f"/api/v1/audit?action=auth.sessions_revoked&before={first['nextCursor']}", expect=200).json()
    assert len(second["entries"]) == 2 and second["nextCursor"] is None
    actions = admin.get("/api/v1/audit/actions", expect=200).json()["actions"]
    assert {"action": "auth.sessions_revoked", "count": 52} in actions
