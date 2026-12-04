"""Branch performance (administrators) and agent performance (reports.team), with their
`period` query parameter."""

import pytest

from harness import people
from tests._applications_helpers import MASK, put_setting, submit_application, wait_for_case

NOT_THERE = "00000000-0000-4000-8000-000000000000"
# Quick periods only: a past month ("2026-11") is only valid for 24 months and its label is a date.
PERIODS = ("this-month", "last-month", "30", "60", "90", "all")


@pytest.fixture
def cases(anon, signed_in, baseline):
    """Branches, the agent at Lusaka reporting to the RM, and two settled applications: one the
    agent brought in (Lusaka), one the applicant filed alone (no branch)."""
    conn = baseline[0]
    admin = signed_in("admin")
    put_setting(admin, "branches", {"list": [{"id": "lusaka", "name": "Lusaka", "town": "Lusaka"}, {"id": "ndola", "name": "Ndola", "town": "Ndola"}]})
    conn.execute(
        "UPDATE users SET branch_id = 'lusaka', manager_id = (SELECT id FROM users WHERE email = %s) WHERE email = %s",
        (people.email("rm"), people.email("dsa")),
    )
    ids = [
        submit_application(signed_in("dsa"), assisted=True, record=False)["id"],
        submit_application(anon, email="second@parity.test", record=False)["id"],
    ]
    for application_id in ids:
        wait_for_case(admin, application_id)
    return {"ids": ids, "dsa": str(conn.execute("SELECT id FROM users WHERE email = %s", (people.email("dsa"),)).fetchone()[0])}


# ---------------------------------------------------------------------------
# GET /reports/branches and /reports/branches/{id}
# ---------------------------------------------------------------------------

def test_branch_report(signed_in, cases):
    admin = signed_in("admin")
    r = admin.get("/api/v1/reports/branches", expect=200).json()
    assert r["period"] == "this-month" and [b["id"] for b in r["branches"]] == ["lusaka", "ndola", "none"]
    assert r["totals"]["submitted"] == 2
    for period in PERIODS:
        admin.get(f"/api/v1/reports/branches?period={period}", expect=200)


def test_one_branch(signed_in, cases):
    admin = signed_in("admin")
    r = admin.get("/api/v1/reports/branches/lusaka", expect=200, mask=MASK).json()
    assert r["branch"]["name"] == "Lusaka" and [s["name"] for s in r["staff"]] == ["Daniel Agent"]
    assert r["stages"] == [{"status": "submitted", "label": "Submitted", "count": 1, "value": 5000}]
    admin.get("/api/v1/reports/branches/none?period=all", expect=200, mask=MASK)
    admin.get("/api/v1/reports/branches/ndola?period=30", expect=200, mask=MASK)


def test_branch_reports_are_refused(anon, signed_in, cases):
    anon.get("/api/v1/reports/branches", expect=401)
    anon.get("/api/v1/reports/branches/lusaka", expect=401)
    for role in ("sales_manager", "customer"):
        r = signed_in(role).get("/api/v1/reports/branches", expect=403)
        assert r.json() == {"code": "forbidden", "message": "Only an administrator can see branch performance."}
        signed_in(role).get("/api/v1/reports/branches/lusaka", expect=403)
    admin = signed_in("admin")
    for path in ("/api/v1/reports/branches?period=forever", "/api/v1/reports/branches/lusaka?period=1999-01"):
        r = admin.get(path, expect=400)
        assert r.json()["code"] == "invalid_period"
    for branch in ("nowhere", "Not-A-Branch"):
        r = admin.get(f"/api/v1/reports/branches/{branch}", expect=404)
        assert r.json() == {"code": "not_found", "message": "Branch not found."}


# ---------------------------------------------------------------------------
# GET /reports/agents and /reports/agents/{id}
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["admin", "sales_manager", "rm"])
def test_agent_report_by_scope(signed_in, cases, role):
    r = signed_in(role).get("/api/v1/reports/agents", expect=200).json()
    assert r["scope"] == ("team" if role == "rm" else "all")


def test_agent_report_periods(signed_in, cases):
    manager = signed_in("sales_manager")
    for period in PERIODS:
        manager.get(f"/api/v1/reports/agents?period={period}", expect=200)
    r = manager.get("/api/v1/reports/agents?period=yesterday", expect=400)
    assert r.json()["code"] == "invalid_period"


def test_one_agent(signed_in, cases):
    manager = signed_in("sales_manager")
    r = manager.get(f"/api/v1/reports/agents/{cases['dsa']}", expect=200, mask=MASK).json()
    assert r["agent"]["name"] == "Daniel Agent" and [p["period"] for p in r["periods"]] == list(PERIODS)
    assert [a["id"] for a in r["recent"]] == cases["ids"][:1]
    # A period already among the columns, or not a period at all, adds nothing.
    for period in ("30", "someday"):
        r = manager.get(f"/api/v1/reports/agents/{cases['dsa']}?period={period}", expect=200, mask=MASK).json()
        assert len(r["periods"]) == len(PERIODS)
    signed_in("rm").get(f"/api/v1/reports/agents/{cases['dsa']}", expect=200, mask=MASK)


def test_agent_reports_are_refused(anon, signed_in, cases):
    anon.get("/api/v1/reports/agents", expect=401)
    for role in ("dsa", "loan_officer", "customer"):
        r = signed_in(role).get("/api/v1/reports/agents", expect=403)
        assert r.json()["code"] == "forbidden"
    signed_in("dsa").get(f"/api/v1/reports/agents/{cases['dsa']}", expect=403)
    manager = signed_in("sales_manager")
    for target in (NOT_THERE, "not-a-uuid"):
        r = manager.get(f"/api/v1/reports/agents/{target}", expect=404)
        assert r.json() == {"code": "not_found", "message": "Agent not found."}
    # Out of the viewer's reach: someone who doesn't report to this RM.
    rm = signed_in("rm")
    manager_id = manager.get("/api/v1/auth/me", record=False, expect=200).json()["user"]["id"]
    rm.get(f"/api/v1/reports/agents/{manager_id}", expect=404)
