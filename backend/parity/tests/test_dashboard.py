"""The home dashboard (GET /dashboard), the home overview (GET /overview) and the public
referral banner (GET /referrals/{code})."""

import pytest

from harness import people
from tests._applications_helpers import MASK, submit_application, wait_for_case


@pytest.fixture
def one_case(anon, signed_in):
    """One application brought in by the agent, settled."""
    app = submit_application(signed_in("dsa"), assisted=True, record=False)
    wait_for_case(signed_in("admin"), app["id"])
    return app


# ---------------------------------------------------------------------------
# GET /dashboard
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("role", ["admin", "sales_manager", "loan_officer", "rm", "dsa", "legal_officer"])
def test_dashboard_by_role(signed_in, one_case, role):
    r = signed_in(role).get("/api/v1/dashboard", expect=200, mask=MASK)
    assert r.json()


def test_dashboard_periods(signed_in, one_case):
    admin = signed_in("admin")
    for days in ("7", "90", "3", "1000", "soon"):
        admin.get(f"/api/v1/dashboard?days={days}", expect=200, mask=MASK)


def test_dashboard_is_for_staff(anon, signed_in):
    r = anon.get("/api/v1/dashboard", expect=401)
    assert r.json()["code"] == "unauthenticated"
    r = signed_in("customer").get("/api/v1/dashboard", expect=403)
    assert r.json()["code"] == "forbidden"


# ---------------------------------------------------------------------------
# GET /referrals/{code}
# ---------------------------------------------------------------------------

def test_referral_banner(anon, baseline):
    conn = baseline[0]
    conn.execute("UPDATE users SET referral_code = 'DANIEL1' WHERE email = %s", (people.email("dsa"),))
    conn.execute("UPDATE users SET referral_code = 'ADA1' WHERE email = %s", (people.email("admin"),))
    r = anon.get("/api/v1/referrals/daniel1", expect=200).json()
    assert r == {"referrer": {"firstName": "Daniel", "role": "dsa", "roleLabel": "Direct sales agent", "code": "DANIEL1"}}
    # Only people who bring business in, and only active ones.
    assert anon.get("/api/v1/referrals/ADA1", expect=200).json() == {"referrer": None}
    assert anon.get("/api/v1/referrals/NOBODY", expect=200).json() == {"referrer": None}
    conn.execute("UPDATE users SET status = 'disabled' WHERE email = %s", (people.email("dsa"),))
    assert anon.get("/api/v1/referrals/DANIEL1", expect=200).json() == {"referrer": None}


# ---------------------------------------------------------------------------
# GET /overview
# ---------------------------------------------------------------------------

def test_overview_for_an_administrator(signed_in):
    r = signed_in("admin").get("/api/v1/overview", expect=200).json()
    assert r["role"] == "admin" and "userCounts" in r and "recentActivity" in r and "team" not in r


def test_overview_for_a_team_lead(signed_in, baseline):
    baseline[0].execute(
        "UPDATE users SET manager_id = (SELECT id FROM users WHERE email = %s) WHERE email = %s", (people.email("rm"), people.email("dsa"))
    )
    r = signed_in("rm").get("/api/v1/overview", expect=200).json()
    assert [member["name"] for member in r["team"]] == ["Daniel Agent"] and "userCounts" not in r


def test_overview_for_an_agent(signed_in):
    r = signed_in("dsa").get("/api/v1/overview", expect=200).json()
    assert set(r) == {"role", "permissions"}


def test_overview_is_for_staff(anon, signed_in):
    anon.get("/api/v1/overview", expect=401)
    r = signed_in("customer").get("/api/v1/overview", expect=403)
    assert r.json()["code"] == "forbidden"
