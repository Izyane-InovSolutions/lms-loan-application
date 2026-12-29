"""Dashboard, overview and performance reports (reports/dashboard.py, overview.py,
performance.py): empty data, nulls, Lusaka day boundaries, scope leakage and money precision.
The parity files (test_dashboard.py, test_reports.py) compare whole responses with Node; these
cover what one seeded fixture cannot."""
import datetime as dt
import math
import uuid
from decimal import Decimal

import pytest

from core.json import dumps
from core.routing import SearchParams
from db.models import Application, AuditLog, User
from reports import common, dashboard, overview, performance
from reports.periods import period_range

UTC = dt.timezone.utc


def case(n, amount, *, submitted_at=None, status="submitted", sourced_by=None, branch_id=None, decided_at=None, approved_amount=None):
    row = Application.objects.create(reference=f"LOS-2026-{900000 + n}", submission_key=f"report-fixture-{n}", loan_type="personal", applicant_email=f"r{n}@parity.test",
                                     applicant_name=f"Report {n}", amount=Decimal(amount), tenure=6, total_repayable=Decimal(amount), monthly_instalment=1, status=status,
                                     sourced_by=sourced_by, branch_id=branch_id, decided_at=decided_at, approved_amount=approved_amount, state="start", data={}, checks={})
    if submitted_at:
        Application.objects.filter(pk=row.pk).update(submitted_at=submitted_at)
    return row


def person(email, role="dsa", **extra):
    return User.objects.create(email=email, name=email.split("@")[0].title() + " Person", role=role, status="active", **extra)


def request(query=""):
    return type("Request", (), {"search_params": SearchParams(query), "META": {}})()


# ---------------------------------------------------------------------------
# Pure helpers: Node's Number()/Date semantics
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw, days", [(None, 30), ("", 30), ("3", 7), ("1000", 365), ("soon", 30), ("7.5", 7.5), ("0x10", 16), ("Infinity", 365), ("0", 30)])
def test_days_follow_math_min_max_number(raw, days):
    assert dashboard._days(raw) == days


def test_nulls_and_nan_become_zero_or_null_as_node_does():
    assert common.as_int(None) == 0 and common.as_number(None) == 0 and common.as_number(Decimal("0.00")) == 0
    assert common.optional_number(None) is None and common.optional_number(Decimal("1.5")) == 1.5
    assert common.as_number(Decimal("1234567.89")) == 1234567.89
    assert math.isclose(common.as_number(Decimal("0.1")), 0.1)


def test_money_sums_are_exact_in_postgres_then_one_double():
    # Postgres adds numeric exactly; Node then calls Number() once. 0.1 + 0.2 as doubles would
    # print 0.30000000000000004; the numeric sum prints 0.3, as Node's response does.
    assert dumps(common.as_number(Decimal("0.10") + Decimal("0.20"))) == "0.3"
    # Cross-row totals (totalsOf) are a double fold in Node: reproduced, in order.
    assert common.float_sum([0.1, 0.2]) == 0.1 + 0.2
    assert common.float_sum([]) == 0


def test_ms_before_truncates_like_a_js_date():
    moment = dt.datetime(2026, 12, 8, 10, 0, 0, 123000, tzinfo=UTC)
    assert common.ms_before(moment, 30 * common.DAY_MS) == dt.datetime(2026, 11, 8, 10, 0, 0, 123000, tzinfo=UTC)
    assert common.ms_before(moment, 0.6) == dt.datetime(2026, 12, 8, 10, 0, 0, 122000, tzinfo=UTC)


def test_branch_of_defaults_only_missing_keys():
    assert performance.branch_of({"id": "lusaka", "name": "Lusaka"}) == {"id": "lusaka", "name": "Lusaka", "town": "", "phone": "", "active": True}
    assert performance.branch_of({"id": "x", "name": "X", "town": None, "active": False})["town"] is None


def test_totals_of_nothing():
    totals = performance.totals_of([])
    assert totals["agents"] == 0 and totals["approvalRate"] is None and totals["requested"] == 0


# ---------------------------------------------------------------------------
# Database: periods, precision and scope
# ---------------------------------------------------------------------------

@pytest.mark.django_db
def test_empty_dataset_figures():
    assert performance.figures_by(performance.BRANCH_KEY, None, period_range("all")) == {}
    assert performance.open_by(None) == {}
    assert performance.figures_of() == {"submitted": 0, "requested": 0, "approved": 0, "declined": 0, "disbursed": 0, "disbursedValue": 0, "closed": 0, "personal": 0, "business": 0, "approvalRate": None, "decisionDays": None}


@pytest.mark.django_db
def test_lusaka_midnight_decides_the_month():
    now = "2026-12-15T10:00:00.000Z"
    # 22:00 UTC on 30 November is midnight on 1 December in Lusaka.
    case(1, "100.00", submitted_at=dt.datetime(2026, 11, 30, 21, 59, 59, 999000, tzinfo=UTC), branch_id="b")
    case(2, "200.00", submitted_at=dt.datetime(2026, 11, 30, 22, 0, 0, tzinfo=UTC), branch_id="b")
    november = performance.figures_by(performance.BRANCH_KEY, None, period_range("month:2026-11", now))["b"]
    december = performance.figures_by(performance.BRANCH_KEY, None, period_range("month:2026-12", now))["b"]
    assert (november["submitted"], november["requested"]) == (1, 100)
    assert (december["submitted"], december["requested"]) == (1, 200)


@pytest.mark.django_db
def test_requested_and_open_values_are_exact_numeric_sums():
    for n, amount in enumerate(["0.10", "0.20", "1000000.07"]):
        case(10 + n, amount, branch_id="p")
    figures = performance.figures_by(performance.BRANCH_KEY, None, period_range("all"))["p"]
    assert dumps(figures["requested"]) == "1000000.37"
    assert dumps(performance.open_by(None)["p"]["openValue"]) == "1000000.37"


@pytest.mark.django_db
def test_decided_disbursed_and_closed_are_counted_on_their_own_dates():
    decided = dt.datetime(2026, 12, 2, 8, tzinfo=UTC)
    case(20, "500.00", status="declined", decided_at=decided, branch_id="d")
    case(21, "700.00", status="disbursed", decided_at=decided, branch_id="d", approved_amount=Decimal("650.50"))
    case(22, "900.00", status="withdrawn", branch_id="d")
    figures = performance.figures_by(performance.BRANCH_KEY, None, period_range("all"))["d"]
    assert figures["approved"] == 1 and figures["declined"] == 1 and figures["approvalRate"] == 0.5
    assert figures["disbursed"] == 1 and figures["disbursedValue"] == 650.5 and figures["closed"] == 1
    assert figures["decisionDays"] is not None


@pytest.mark.django_db
def test_branch_scoped_agent_figures_leave_out_other_branches_cases():
    agent = person("agent@parity.test")
    case(30, "100.00", sourced_by=agent, branch_id="lusaka")
    case(31, "999.00", sourced_by=agent, branch_id="ndola")
    case(32, "50.00", sourced_by=agent)
    viewer = {"id": str(uuid.uuid4()), "role": "sales_manager", "scope": "all", "branchId": "lusaka"}
    figures = performance.figures_in([str(agent.pk)], period_range("all"), performance.branch_condition(viewer))[str(agent.pk)]
    # Lusaka's case and the unbranched one; never Ndola's.
    assert figures["submitted"] == 2 and figures["requested"] == 150
    activity = performance.activity_of([str(agent.pk)], performance.branch_condition(viewer), ("true", []))[str(agent.pk)]
    assert activity["open"] == 2 and activity["openValue"] == 150


@pytest.mark.django_db
def test_agents_visible_to_follows_reach():
    lead = person("lead@parity.test", role="rm")
    mine = person("mine@parity.test", manager=lead)
    person("other@parity.test")
    labels = {"dsa": "Direct sales agent"}
    team = performance.agents_visible_to({"id": str(lead.pk), "scope": "team"}, labels)
    assert [row["id"] for row in team] == [str(mine.pk)] and team[0]["managerName"] == "Lead Person"
    assert performance.agents_visible_to({"id": str(mine.pk), "scope": "own"}, labels)[0]["id"] == str(mine.pk)
    assert len(performance.agents_visible_to({"id": str(lead.pk), "scope": "all"}, labels)) == 2
    assert performance.agents_visible_to({"id": str(lead.pk), "scope": "all"}, {}) == []


@pytest.mark.django_db
def test_dashboard_counts_only_the_viewers_own_cases(monkeypatch):
    agent, other = person("me@parity.test"), person("them@parity.test")
    case(40, "100.00", sourced_by=agent)
    case(41, "5000.00", sourced_by=other)
    case(42, "7000.00")
    viewer = {"id": str(agent.pk), "email": agent.email, "role": "dsa", "scope": "own", "branchId": None, "permissions": ["applications.assist"]}
    monkeypatch.setattr(dashboard, "require_user", lambda *a, **k: viewer)
    result = dashboard.dashboard(request())
    assert result["kpis"]["pipeline"] == {"count": 1, "value": 100}
    assert result["kpis"]["current"]["submitted"] == 1
    assert [row["reference"] for row in result["recent"]] == ["LOS-2026-900040"]
    assert sum(row["count"] for row in result["trend"]) == 1


@pytest.mark.django_db
def test_dashboard_with_nothing_to_show(monkeypatch):
    agent = person("empty@parity.test")
    viewer = {"id": str(agent.pk), "email": agent.email, "role": "dsa", "scope": "own", "branchId": None, "permissions": ["applications.assist"]}
    monkeypatch.setattr(dashboard, "require_user", lambda *a, **k: viewer)
    result = dashboard.dashboard(request("days=soon"))
    assert result["days"] == 30 and result["funnel"] == [] and result["trend"] == [] and result["recent"] == []
    assert result["kpis"]["current"] == {"submitted": 0, "approved": 0, "declined": 0, "approvalRate": None, "approvedValue": 0, "decisionHours": None}
    assert result["kpis"]["pipeline"] == {"count": 0, "value": 0} and result["prescreenOutcomes"] == {}


def _server_zone():
    from staff.db import fetch_one

    return fetch_one("SELECT reset_val AS zone FROM pg_settings WHERE name = 'TimeZone'")["zone"]


@pytest.mark.django_db
def test_dashboard_days_are_the_databases_calendar_days(monkeypatch):
    """Node buckets by the database's default time zone (it never sets a session zone)."""
    from zoneinfo import ZoneInfo

    agent = person("late@parity.test")
    late = dt.datetime.now(UTC).replace(hour=23, minute=30, second=0, microsecond=0) - dt.timedelta(days=1)
    case(50, "100.00", sourced_by=agent, submitted_at=late)
    viewer = {"id": str(agent.pk), "email": agent.email, "role": "dsa", "scope": "own", "branchId": None, "permissions": ["applications.assist"]}
    monkeypatch.setattr(dashboard, "require_user", lambda *a, **k: viewer)
    expected = late.astimezone(ZoneInfo(_server_zone())).date().isoformat()
    assert [row["day"] for row in dashboard.dashboard(request())["trend"]] == [expected]


@pytest.mark.django_db
def test_overview_activity_day_matches_nodes_iso_slice(monkeypatch):
    """`new Date(date_trunc('day', at)).toISOString().slice(0, 10)`: the UTC date of the
    database-zone midnight (east of UTC that is the day before)."""
    from zoneinfo import ZoneInfo

    at = dt.datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    AuditLog.objects.create(actor_label="System", action="test.event")
    AuditLog.objects.filter(action="test.event").update(at=at)
    zone = ZoneInfo(_server_zone())
    local_midnight = dt.datetime.combine(at.astimezone(zone).date(), dt.time(), tzinfo=zone)
    viewer = {"id": str(uuid.uuid4()), "role": "admin", "permissions": ["audit.view"]}
    monkeypatch.setattr(overview, "require_user", lambda *a, **k: viewer)
    result = overview.overview(request())
    assert {"day": local_midnight.astimezone(UTC).date().isoformat(), "count": 1} in result["activityByDay"]
    assert result["recentActivity"][0]["action"] == "test.event" and "team" not in result
