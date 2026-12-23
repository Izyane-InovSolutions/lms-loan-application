"""Every one of the 24 categories, end to end, where the LOS uses it (docs/integrations/COVERAGE.md).

Each category is taken from the LOS's own Settings, then from an LMS, then from a core banking system, and back. On
the way: retrieval and mapping, a value that doesn't validate, approval, a new version, a local override, the source
failing, its values growing too old, recovery, and a case filed before any of it that keeps what it was checked
against. What each category changes is read where the LOS reads it, through the endpoints applicants and staff use:

- product figures: `GET /products` (what eligibility, pricing and submission use);
- rules recorded for a product: `GET /products/{id}/configuration`, and each case's copy;
- collateral: the catalogue `GET /products` gives applicants;
- buyout and consolidation rules: a draft of the loan policy, which has its own approval;
- the two rules nothing in the LOS calculates with (collateral valuation, restructuring): the record administrators
  read (D-9, B-6).

`Provider` is our own stand-in. Passing here says the LOS does its part for each category, not that any real system
sends what it does."""
import datetime as dt
from dataclasses import dataclass
from typing import Callable

import pytest
from django.utils import timezone

from applications.loan_policy import get_policy
from integrations import sync
from integrations.categories import CATEGORIES, COLLATERAL, INSTITUTION, PRODUCT
from integrations.models import Override, Record, RecordVersion, SyncRun
from staff.db import fetch_all, fetch_one
from ._integration_servers import Reply
from .buyout_case import blobs, submit  # noqa: F401
from .integration_case import Colleague, Provider, age, desk, ok, provider, versions_of  # noqa: F401

TERMS = {"title": "Salary Advance terms", "version": "2026-2", "body": "Repay on the day you are paid, or the next working day."}


# ---------------------------------------------------------------------------
# Where each category is read
# ---------------------------------------------------------------------------


def offered(desk):
    """The product as applicants are offered it, or None."""
    return desk.offered()


def public(desk):
    """What applicants may read about the product beyond its figures, or None while it isn't offered."""
    answer = desk.maker.get("/api/v1/products/personal/configuration")
    return answer.json() if answer.status_code == 200 else None


def vehicle(desk):
    """The collateral type applicants can pledge, or None while it is retired."""
    types = ok(desk.maker.get("/api/v1/products"))["collateralCatalog"]["types"]
    return next((entry for entry in types if entry["key"] == "motor_vehicle"), None)


def draft_policy():
    """The newest draft of the loan policy, which a source's buyout and consolidation rules become."""
    row = fetch_one("SELECT policy FROM loan_policy_versions WHERE status = 'draft' ORDER BY created_at DESC LIMIT 1")
    return row["policy"] if row else None


def current_policy():
    """The loan policy in force, which only its own approval changes."""
    return get_policy()


def recorded(desk, category):
    """What administrators see in force for a category the LOS keeps but doesn't calculate with: the record of the
    system it comes from, or None while it is the LOS's own."""
    connection = ok(desk.maker.read(f"/integrations/sources/{category}")).get("connection")
    record = Record.objects.filter(category=category, connection_id=connection["id"], internal_key__isnull=False).first() if connection else None
    return ok(desk.maker.read(f"/integrations/records/{record.id}"))["inForce"] if record else None


def recorded_value(desk, category, name):
    return of(recorded(desk, category), "values", name)


def of(found, *path):
    """What is at a path, or None where the LOS doesn't say it (an affordability rule the LOS itself doesn't have)."""
    for name in path:
        found = found.get(name) if isinstance(found, dict) else None
    return found


@dataclass
class Case:
    """first: what the system says at first; then: what it says next; bad: a value that doesn't validate; read: where
    the LOS shows the category; one, two: what that reads under first and then; override: a field, a value of ours,
    and what is read with it."""
    first: dict
    then: dict
    bad: dict
    read: Callable
    one: object
    two: object
    override: tuple
    place: str = "products"


CASES = {
    "loan_products": Case({}, {"title": "Salary Advance Plus", "segment": "RETAIL"}, {"segment": "PRIVATE"}, lambda d: of(offered(d), "name"), "Salary Advance", "Salary Advance Plus",
        ("name", "Staff Salary Advance", "Staff Salary Advance")),
    "interest_rates": Case({}, {"pricing": {"rate": "3"}}, {"pricing": {"rate": "a lot"}}, lambda d: of(offered(d), "interestRate"), 0.025, 0.03, ("interestRate", "0.02", 0.02)),
    "interest_methods": Case({}, {"methods": "FLAT,RB"}, {"methods": "BALLOON"}, lambda d: of(public(d), "calculations"), ["flat"], ["flat", "reducing"],
        ("calculations", ["reducing"], ["reducing"])),
    "amount_limits": Case({}, {"limits": {"min": "1,000", "max": "60,000"}}, {"limits": {"min": "70,000", "max": "60,000"}}, lambda d: of(offered(d), "maxAmount"), 50000, 60000,
        ("maxAmount", "55000", 55000)),
    "tenures": Case({}, {"months": [3, 36]}, {"months": [36, 3]}, lambda d: (of(offered(d), "minTenure"), of(offered(d), "maxTenure")), (1, 24), (3, 36), ("maxTenure", 30, (3, 30))),
    "repayment_frequencies": Case({}, {"schedule": "M,W"}, {"schedule": "D"}, lambda d: of(public(d), "frequencies"), ["monthly"], ["monthly", "weekly"],
        ("frequencies", ["weekly"], ["weekly"])),
    "fees": Case({}, {"charges": [{"code": "FAC", "value": 5}]}, {"charges": [{"code": "FAC", "value": 500}]}, lambda d: of(offered(d), "facilityFee"), 0.03, 0.05,
        ("facilityFee", "0.01", 0.01)),
    "penalties": Case({}, {"late": {"fee": 3, "basis": "PCT", "days": 14}}, {"late": {"fee": 3, "basis": "PCT", "days": 9999}}, lambda d: of(public(d), "penalties", "afterDays"), 7, 14,
        ("afterDays", 30, 30)),
    "grace_periods": Case({}, {"grace": {"months": 2, "accrues": "Y"}}, {"grace": {"months": 99, "accrues": "Y"}}, lambda d: of(public(d), "gracePeriod", "graceMonths"), 0, 2,
        ("graceMonths", 1, 1)),
    "repayment_methods": Case({}, {"payBy": "payroll"}, {"payBy": ""}, lambda d: of(public(d), "repaymentMethods", "methods"), ["payroll", "debit order"], ["payroll"],
        ("methods", ["cash"], ["cash"])),
    "insurance_requirements": Case({}, {"cover": {"required": "Y", "kind": "Credit life and disability", "premium": "0.5"}},
        {"cover": {"required": "perhaps", "kind": "x", "premium": "0.5"}}, lambda d: of(public(d), "insurance", "kind"), "Credit life", "Credit life and disability",
        ("kind", "None needed", "None needed")),
    "eligibility_criteria": Case({"leastIncome": 2000}, {"leastIncome": 3000}, {"leastIncome": "plenty"}, lambda d: of(offered(d), "eligibility", "minIncome"), 2000, 3000,
        ("minIncome", "2500", 2500)),
    "affordability_rules": Case({"leaves": 500}, {"leaves": 800}, {"leaves": -5}, lambda d: of(offered(d), "eligibility", "minimumDisposableIncome"), 500, 800,
        ("minimumDisposableIncome", "600", 600)),
    "debt_service_ratios": Case({}, {"incomeShare": 45}, {"incomeShare": 400}, lambda d: of(offered(d), "eligibility", "repaymentShare"), 0.4, 0.45, ("repaymentShare", "0.5", 0.5)),
    # Another currency than the LOS lends in: the product stops being offered, so it reads as not offered.
    "currencies": Case({}, {"ccy": "usd"}, {"ccy": "kwacha"}, lambda d: (offered(d) is not None, of(public(d), "currency")), (True, "ZMW"), (False, None),
        ("currency", "ZMW", (True, "ZMW"))),
    "product_requirements": Case({}, {"security": "REQ"}, {"security": "MAYBE"}, lambda d: of(offered(d), "collateral", "requirement"), "none", "required",
        ("collateralRequirement", "optional", "optional")),
    "terms_and_conditions": Case({}, {"terms": TERMS}, {"terms": {"title": "", "version": "", "body": ""}}, lambda d: of(public(d), "terms", "version"), "2026-1", "2026-2",
        ("version", "2026-2b", "2026-2b")),
    "collateral_types": Case({}, {"title": "Motor vehicle"}, {"title": ""}, lambda d: of(vehicle(d), "label"), "Vehicle", "Motor vehicle", ("label", "Car or truck", "Car or truck"),
        "collateral"),
    "collateral_valuation_rules": Case({}, {"valuation": {"rule": "Valued by a panel valuer", "methods": "panel valuer", "months": 6}},
        {"valuation": {"rule": "Valued", "methods": "panel valuer", "months": 999}}, lambda d: recorded_value(d, "collateral_valuation_rules", "validForMonths"), 12, 6,
        ("validForMonths", 3, 3), "collateral"),
    "haircuts": Case({}, {"cut": 35}, {"cut": 150}, lambda d: of(vehicle(d), "haircut"), 0.3, 0.35, ("haircut", "0.25", 0.25), "collateral"),
    "ltv_ratios": Case({}, {"ltv": 70}, {"ltv": 0}, lambda d: of(vehicle(d), "ltv"), 0.6, 0.7, ("ltv", "0.65", 0.65), "collateral"),
    "loan_buyout_rules": Case({}, {"most": 5}, {"most": 50}, lambda d: of(draft_policy(), "buyouts", "maximumLoans"), 4, 5, ("maximumLoans", 3, 3), "rules"),
    "consolidation_rules": Case({}, {"fewest": 3}, {"fewest": 1}, lambda d: of(draft_policy(), "consolidation", "minimumLoans"), 2, 3, ("minimumLoans", 4, 4), "rules"),
    "restructuring_rules": Case({}, {"restructure": {"allowed": "Y", "times": 2, "paid": 25}}, {"restructure": {"allowed": "Y", "times": 99, "paid": 25}},
        lambda d: recorded_value(d, "restructuring_rules", "maximumTimes"), 1, 2, ("maximumTimes", 3, 3), "rules"),
}
LISTS = {PRODUCT: "products", COLLATERAL: "collateral", INSTITUTION: "rules"}
EXTERNAL_ID = {PRODUCT: "101", COLLATERAL: "c1", INSTITUTION: "r1"}


def test_every_category_has_a_case_and_each_is_read_where_its_list_says():
    assert set(CASES) == set(CATEGORIES) and len(CASES) == 24
    assert all(CASES[key].place == LISTS[category.scope] for key, category in CATEGORIES.items())


def change(provider, category, values, rev):
    entry = provider.lists[LISTS[CATEGORIES[category].scope]][0]
    entry.update(values, rev=rev)


def source_of(desk, category):
    found = ok(desk.maker.read(f"/integrations/sources/{category}"))
    return found["source"], (found.get("connection") or {}).get("key")


def kept(desk, case):
    shown = ok(desk.maker.read(f"/applications/{case}/configuration"))
    return {key: shown[key] for key in ("product", "collateral", "rules")}


def audited(category):
    return {row["action"] for row in fetch_all("SELECT action FROM audit_log WHERE action LIKE 'integrations.%%' AND detail::text LIKE %s", [f"%{category}%"])}


@pytest.mark.parametrize("category", list(CASES))
def test_each_category_from_the_los_then_an_lms_then_a_core_banking_system_and_back(desk, blobs, category):  # noqa: F811
    case, scope = CASES[category], CATEGORIES[category].scope
    external_id = EXTERNAL_ID[scope]
    read = lambda: case.read(desk)  # noqa: E731
    # The LOS is its own source: what is read is its own.
    internal, policy = read(), current_policy()
    assert source_of(desk, category) == ("internal", None)
    filed_before = submit(amount=20000, tenure=12).json()["id"]
    before = kept(desk, filed_before)

    # An LMS. Retrieved, mapped, matched and approved: nothing changes until the category is switched to it.
    change(desk.provider, category, case.first, 1)
    lms = desk.connect("lms")
    desk.ready(lms, category)
    assert read() == internal and source_of(desk, category) == ("internal", None)
    desk.agree(desk.switch(lms, category))
    assert source_of(desk, category) == ("external", "lms") and read() == case.one
    assert kept(desk, filed_before) == before  # a case filed earlier keeps what it was checked against
    officer = Colleague("loan_officer")
    assert officer.send("/integrations/sources/changes", {"categories": [category], "connectionId": None, "reason": "Mine"}).status_code == 403

    # A value that doesn't validate: no version, nothing in force changes.
    change(desk.provider, category, case.bad, 2)
    run = desk.sync(lms, category)
    assert run["counts"]["invalid"] == 1 and versions_of(category, external_id) == [(1, "approved")] and read() == case.one, run["counts"]

    # A new version waits for a second person, then is what is read.
    change(desk.provider, category, {**case.first, **case.then}, 3)
    desk.sync(lms, category)
    assert versions_of(category, external_id) == [(1, "approved"), (2, "pending")] and read() == case.one
    desk.approve(category)
    assert read() == case.two and dict(versions_of(category, external_id))[2] == "approved" and 1 in dict(versions_of(category, external_id))
    first = RecordVersion.objects.get(record__category=category, record__external_id=external_id, record__connection_id=lms, number=1)
    assert first.decided_by_name == desk.checker.name  # the history of what was approved, and by whom, stays
    assert kept(desk, filed_before) == before

    # Their system fails: what was approved stays in force, and nothing is added.
    desk.provider.broken(Reply(503, json_body={"error": "maintenance"}))
    failed = desk.sync(lms, category)
    assert failed["status"] == "retrying"  # it will try again by itself, and nothing else may start meanwhile
    assert desk.ask(lms, category).status_code == 409
    assert read() == case.two and len(versions_of(category, external_id)) == 2
    # What it said grows too old to rely on: the policy is to suspend, so what depends on it stops being offered.
    age(category, 1441)
    stale = read()
    if scope == PRODUCT:
        assert offered(desk) is None and desk.product()["sources"][category]["problem"] == "stale"
    elif scope == COLLATERAL:
        assert vehicle(desk) is None
    elif CATEGORIES[category].effect == "proposed":
        assert stale == case.two and current_policy() == policy  # a draft, which its own approvers see as it is
    else:
        assert stale is None and recorded(desk, category)["problem"] == "stale"  # administrators see why
    # It comes back: confirmed again, in force again, and nothing new to approve.
    desk.provider.mended()
    SyncRun.objects.filter(id=failed["id"]).update(next_attempt_at=timezone.now())  # its next attempt is due
    sync.run(failed["id"])
    assert SyncRun.objects.get(id=failed["id"]).status == "succeeded"
    assert read() == case.two and len(versions_of(category, external_id)) == 2

    # Ours, for one field, with the policy's leave and a second person's; then theirs again.
    desk.agree(desk.maker.send(f"/integrations/sources/{category}/policy", {"policy": {"ownership": "local_override"}, "reason": "We may set our own"}, method="put"))
    record = desk.record(category, external_id)
    field_name, value, shown = case.override
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", {"field": field_name, "value": value, "reason": "Ours for now"}))
    assert read() == shown
    override = ok(desk.maker.read(f"/integrations/overrides?recordId={record.id}"))["overrides"][0]
    desk.agree(desk.maker.send(f"/integrations/overrides/{override['id']}/withdrawal", {"reason": "Theirs again"}))
    assert read() == case.two

    # A core banking system, with what the LMS said at first: switching to it is what changes what is read.
    with Provider() as banking:
        change(banking, category, case.first, 1)
        cbs = desk.connect("cbs", systemType="core_banking", baseUrl=banking.url)
        desk.ready(cbs, category)
        assert read() == case.two  # still the LMS's
        desk.agree(desk.switch(cbs, category))
        assert source_of(desk, category) == ("external", "cbs") and read() == case.one
        # And back to the LOS's own.
        desk.agree(desk.switch(None, category))
    assert source_of(desk, category) == ("internal", None)
    if CATEGORIES[category].effect == "proposed":
        # Buyout and consolidation rules only ever become a draft: the core banking system's is left for whoever
        # approves the loan policy, and the policy in force is the one approved before any of this.
        assert read() == case.one
    else:
        assert read() == internal
    assert current_policy() == policy
    assert kept(desk, filed_before) == before
    assert Record.objects.filter(category=category).count() == 2 and RecordVersion.objects.filter(record__category=category).count() == 3  # nothing removed
    assert {"integrations.change_proposed", "integrations.change_applied", "integrations.version_approved"} <= audited(category), audited(category)


def test_a_value_of_ours_for_buyout_rules_stays_in_the_draft_through_a_new_version_and_leaves_it_when_it_expires(desk):  # noqa: F811
    """Buyout and consolidation rules become a draft of the loan policy. The draft is always what is in force from
    the source, ours included: when ours starts, when a new version of theirs is approved while ours is in use, and
    when ours expires."""
    category, policy = "loan_buyout_rules", current_policy()
    lms = desk.connect("lms")
    desk.ready(lms, category)
    desk.agree(desk.switch(lms, category))
    desk.agree(desk.maker.send(f"/integrations/sources/{category}/policy", {"policy": {"ownership": "local_override"}, "reason": "We may set our own"}, method="put"))
    record = desk.record(category, "r1")
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", {"field": "maximumLoans", "value": 3, "reason": "Ours for now"}))
    assert of(draft_policy(), "buyouts", "maximumLoans") == 3

    # Theirs moves while ours is in use. The policy is to settle that by hand, so ours stays, and so does the draft.
    change(desk.provider, category, {"most": 6, "quotation": 30}, 2)
    desk.sync(lms, category)
    desk.approve(category)
    assert dict(versions_of(category, "r1"))[2] == "approved"
    assert of(draft_policy(), "buyouts").items() >= {"maximumLoans": 3, "quotationDays": 30}.items()

    # Ours expires: the draft goes back to theirs.
    Override.objects.filter(record=record, status="active").update(expires_at=timezone.now() - dt.timedelta(minutes=1))
    assert sync.expire_overrides(timezone.now()) == 1
    assert of(draft_policy(), "buyouts", "maximumLoans") == 6
    assert current_policy() == policy  # only the loan policy's own approval changes what is in force
