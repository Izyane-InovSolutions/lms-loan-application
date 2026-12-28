"""The scenarios of the acceptance audit (docs/integrations/SCENARIOS.md), end to end through the real endpoints.

Every other system here is tests/integration_case.py's Provider: a stand-in of our own making, which follows no
vendor's specification. "LMS" and "core banking system" name the role a connection is given, nothing more. What
passes here says the LOS does its part with them, and nothing about FLEXCUBE or any other product."""
import pytest
from django.utils import timezone

from applications.eligibility import price_loan
from applications.offer_documents import merge_values_for
from applications.products import build_products
from applications.records import find_application
from core.settings_store import get_setting
from integrations import sources, sync
from integrations.categories import CATEGORIES
from integrations.models import Change, Connection, Record, RecordVersion, Source, SyncRun
from staff.db import fetch_all, fetch_one
from . import integration_case
from ._integration_servers import Reply
from .buyout_case import Office, blobs, submit  # noqa: F401
from .integration_case import PRICES, Provider, age, desk, ok, product, provider, refused, versions_of  # noqa: F401

pytestmark = pytest.mark.django_db

CORE = ("loan_products", "interest_rates", "amount_limits", "tenures", "debt_service_ratios")  # a product and its price, without the fee


def filed(amount=20000, tenure=12):
    answer = submit(amount=amount, tenure=tenure)
    assert answer.status_code == 200, answer.content
    return answer.json()["id"]


def kept(desk, case):
    return ok(desk.maker.read(f"/applications/{case}/configuration"))


def row(case):
    return fetch_one("SELECT amount, tenure, monthly_instalment, total_repayable, product_id FROM applications WHERE id=%s", [case])


def priced_as_filed(desk, case):
    """What the application was priced at is what its own copy of the product gives today."""
    stored, product = row(case), kept(desk, case)["product"]
    price = price_loan(float(stored["amount"]), int(stored["tenure"]), product)
    assert (float(stored["monthly_instalment"]), float(stored["total_repayable"])) == (pytest.approx(price["monthly"], abs=0.01), pytest.approx(price["total"], abs=0.01))
    return product


def money(text):
    """K6,000.00 as 6000.0: how a letter writes an amount isn't what is being checked."""
    return float(text.removeprefix("K").replace(",", ""))


def connection_of(provenance):
    return {category: entry.get("connection", entry["source"]) for category, entry in provenance.items()}


# --- A: the LOS on its own -------------------------------------------------------


def test_a_the_los_on_its_own_needs_no_other_system(desk, blobs):  # noqa: F811
    office = Office()
    case = office.file(amount=20000, tenure=12)
    shown = kept(desk, case.id)
    assert shown["followsToday"] and set(connection_of(shown["sources"]["product"]).values()) <= {"internal"}
    priced_as_filed(desk, case.id)
    assert case.to_approval().approve().status_code == 200
    stored = [entry for entry in build_products(get_setting("products")) if entry["enabled"]]
    assert ok(desk.maker.get("/api/v1/products"))["products"] == stored
    assert ok(desk.maker.read("/integrations/sources"))["mode"] == "internal" and ok(desk.maker.read("/integrations/health"))["status"] == "ok"
    assert desk.provider.requests == [] and not Connection.objects.exists() and not Source.objects.exists() and not Record.objects.exists()


# --- B and C: an LMS, or a core banking system, as the source ------------------------


@pytest.mark.parametrize("role", ["lms", "core_banking"])
def test_b_and_c_another_system_is_the_source_throughout_origination(desk, blobs, role):  # noqa: F811
    key = {"lms": "lms", "core_banking": "cbs"}[role]
    desk.external(*PRICES, "collateral_types", "haircuts", "ltv_ratios", key=key, systemType=role)
    offered = desk.offered()
    assert (offered["name"], offered["interestRate"], offered["maxAmount"], offered["facilityFee"]) == ("Salary Advance", 0.025, 50000, 0.03)
    vehicle = next(entry for entry in ok(desk.maker.get("/api/v1/products"))["collateralCatalog"]["types"] if entry["key"] == "motor_vehicle")
    assert (vehicle["label"], vehicle["haircut"], vehicle["ltv"]) == ("Vehicle", 0.3, 0.6)
    office = Office()
    case = office.file(amount=20000, tenure=12)
    shown = kept(desk, case.id)
    assert not shown["followsToday"] and set(connection_of(shown["sources"]["product"]).values()) >= {key} and shown["sources"]["product"]["interest_rates"]["systemType"] == role
    product = priced_as_filed(desk, case.id)
    # The case, the approval and the offer letter all work from the same copy.
    assert ok(desk.maker.read(f"/applications/{case.id}"))["product"] == product
    assert case.to_approval().approve().status_code == 200 and case.row["approved_amount"] is not None
    assert ok(desk.maker.read(f"/applications/{case.id}"))["product"] == product
    letter, price = merge_values_for(find_application(case.id)), price_loan(20000, 12, product)
    assert (letter["interest"], money(letter["interest_amount"]), money(letter["facility_fee"])) == ("2.5% a month", price["interest"], price["fee"])
    assert [entry["reason"] for entry in kept(desk, case.id)["history"]] == ["submitted"]


# --- D: two systems and the LOS together ---------------------------------------------


def test_d_products_from_core_banking_collateral_and_fees_from_an_lms_the_rest_ours(desk, blobs):  # noqa: F811
    with Provider() as lms:
        lms.lists["products"][0]["charges"] = [{"code": "FAC", "value": 4}]
        lms.lists["collateral"][0]["cut"] = 25
        desk.external(*CORE, key="cbs", systemType="core_banking")
        desk.external("fees", "collateral_types", "haircuts", "ltv_ratios", key="lms", baseUrl=lms.url)
        # Terms and conditions stay ours, kept here with their own approval.
        terms = {"title": "Our personal loan terms", "version": "LOS-7", "body": "Repay on time."}
        ok(desk.maker.send("/integrations/internal-records/terms_and_conditions/personal", {"values": terms, "reason": "Board approved"}, method="put"))
        desk.approve("terms_and_conditions")
        offered = desk.offered()
        assert (offered["interestRate"], offered["maxAmount"], offered["facilityFee"]) == (0.025, 50000, 0.04)
        case = filed()
        shown = kept(desk, case)
        sources_of = connection_of(shown["sources"]["product"])
        assert {key: sources_of[key] for key in (*CORE, "fees", "terms_and_conditions", "penalties")} == {**{key: "cbs" for key in CORE}, "fees": "lms", "terms_and_conditions": "internal", "penalties": "internal"}
        assert shown["sources"]["collateral"]["motor_vehicle"]["haircuts"]["connection"] == "lms" and shown["rules"]["terms_and_conditions"] == terms
        vehicle = next(entry for entry in shown["collateral"]["types"] if entry["key"] == "motor_vehicle")
        assert (vehicle["haircut"], vehicle["ltv"]) == (0.25, 0.6)
        product = priced_as_filed(desk, case)
        letter, price = merge_values_for(find_application(case)), price_loan(20000, 12, product)
        assert (letter["interest"], money(letter["interest_amount"]), money(letter["facility_fee"])) == ("2.5% a month", price["interest"], price["fee"])
        assert ok(desk.maker.read("/integrations/sources"))["mode"] == "hybrid"
    # Credit policy and the approval workflow have no category: they are the LOS's own whatever else comes from elsewhere.
    assert not {"credit_policies", "rulesets", "workflow", "approval_workflows"} & set(CATEGORIES)


# --- E: more than one system of the same kind ------------------------------------------


def test_e_two_lmses_each_keep_their_own_records(desk):
    with Provider() as other:
        other.lists["products"][0]["pricing"] = {"rate": "4"}
        first = desk.external("interest_rates", key="lms")
        second = desk.connect("lms2", baseUrl=other.url)
        desk.ready(second, "interest_rates")
        mine, theirs = (Record.objects.get(category="interest_rates", connection_id=id, external_id="101") for id in (first, second))
        assert mine.id != theirs.id and desk.offered()["interestRate"] == 0.025
        # The second one changes its rate: only its own record moves.
        other.lists["products"][0].update(pricing={"rate": "5"}, rev=2)
        desk.resync(second, "interest_rates")
        assert list(mine.versions.values_list("number", "status")) == [(1, "approved")] and theirs.versions.count() == 2 and desk.offered()["interestRate"] == 0.025
        # Moving the category from one to the other, and the fee from the first: each category asks its own system.
        desk.agree(desk.switch(second, "interest_rates", reason="The new LMS has the rates"))
        desk.external("fees", key="lms")
        shown = desk.product()
        assert (shown["sources"]["interest_rates"]["connection"], shown["sources"]["fees"]["connection"], desk.offered()["interestRate"]) == ("lms2", "lms", 0.05)
        assert Record.objects.filter(category="interest_rates", external_id="101").count() == 2  # the first one's record is still there, with its history


# --- F: the other system is down ---------------------------------------------------------


def test_f_while_the_lms_is_down_nothing_is_used_beyond_what_policy_allows(desk, blobs):  # noqa: F811
    id = desk.external(*PRICES, policy={"maxAgeMinutes": 60})
    earlier = filed()
    desk.provider.broken(Reply(503))
    run = desk.sync(id, "interest_rates")
    assert run["status"] in ("retrying", "failed") and desk.offered()["interestRate"] == 0.025  # still fresh: still offered
    filed()  # and applied for
    age("interest_rates", 61)
    assert desk.offered() is None  # too old: not used, and ours aren't used either
    assert refused(submit(amount=20000, tenure=12), 400, "product_unavailable")
    assert desk.product()["sources"]["interest_rates"]["source"] == "external" and desk.product()["sources"]["interest_rates"]["problem"] == "stale"
    sync.tick()
    told = fetch_all("SELECT user_id FROM notifications WHERE title = 'Interest rates are too old to rely on'")
    assert {str(entry["user_id"]) for entry in told} >= {desk.maker.id, desk.checker.id}
    assert ok(desk.maker.read(f"/applications/{earlier}"))["product"]["interestRate"] == 0.025  # a case already filed carries on with its own copy
    desk.provider.mended()
    SyncRun.objects.filter(id=run["id"]).update(next_attempt_at=timezone.now())  # its next attempt is due
    sync.run(run["id"])
    assert SyncRun.objects.get(id=run["id"]).status == "succeeded" and desk.offered()["interestRate"] == 0.025
    assert versions_of("interest_rates") == [(1, "approved")]  # coming back confirmed what it said, and added nothing


# --- G: the other system changes a product ---------------------------------------------------


EIGHTEEN = [{"target": "interestRate", "source": "pricing.rate", "transform": "percent_to_fraction"}, {"target": "interestBasis", "constant": "loan"}]
REQUIREMENT = [{"target": "collateralRequirement", "source": "security", "values": {"NONE": "none", "OPT": "optional", "REQ": "required"}}]
TERMS = {"title": "Salary Advance terms", "version": "2026-2", "body": "Repay on the day you are paid, or the next working day."}
CHANGES = {  # category: (what changes there, how to read it from a product and its rules, before, after)
    "interest_rates": ({"pricing": {"rate": "22"}}, lambda product, rules: product["interestRate"], 0.18, 0.22),
    "fees": ({"charges": [{"code": "FAC", "value": 5}]}, lambda product, rules: product["facilityFee"], 0.03, 0.05),
    "tenures": ({"months": [3, 36]}, lambda product, rules: (product["minTenure"], product["maxTenure"]), (1, 24), (3, 36)),
    "product_requirements": ({"security": "REQ"}, lambda product, rules: product["collateral"]["requirement"], "none", "required"),
    "terms_and_conditions": ({"terms": TERMS}, lambda product, rules: rules["terms_and_conditions"]["version"], "2026-1", "2026-2"),
}


@pytest.mark.parametrize("category", list(CHANGES))
def test_g_a_change_at_the_source_leaves_agreed_terms_alone(desk, blobs, monkeypatch, category):  # noqa: F811
    monkeypatch.setitem(integration_case.FIELDS, "interest_rates", EIGHTEEN)
    monkeypatch.setitem(integration_case.FIELDS, "product_requirements", REQUIREMENT)
    desk.provider.lists["products"][0].update(pricing={"rate": "18"}, security="NONE")
    id = desk.external(*PRICES, "product_requirements", "terms_and_conditions")
    change, read, before, after = CHANGES[category]
    case = Office().file(amount=20000, tenure=12)
    assert case.to_approval().approve().status_code == 200  # agreed at 18%
    filed_under = kept(desk, case.id)
    assert read(filed_under["product"], filed_under["rules"]) == before
    audit = fetch_one("SELECT count(*)::int AS n FROM audit_log WHERE entity_id=%s", [case.id])["n"]
    events = fetch_one("SELECT count(*)::int AS n FROM application_events WHERE application_id=%s", [case.id])["n"]
    desk.provider.lists["products"][0].update(rev=2, **change)
    desk.sync(id, category)
    today = lambda: (desk.offered(), ok(desk.maker.read("/products/personal/configuration")))  # noqa: E731
    assert versions_of(category) == [(1, "approved"), (2, "pending")]
    offered, rules = today()
    assert read(offered, {"terms_and_conditions": rules["terms"]}) == before  # nothing moves before it is approved
    desk.approve(category)
    offered, rules = today()
    assert read(offered, {"terms_and_conditions": rules["terms"]}) == after
    # The agreed case is as it was, can say how today's differs, and is priced as it was.
    shown = kept(desk, case.id)
    assert read(shown["product"], shown["rules"]) == before and shown["differsFromToday"] and shown["history"] == filed_under["history"]
    assert priced_as_filed(desk, case.id)["interestRate"] == 0.18
    # Its approval and its audit trail are untouched, and the version it was filed under can still be read.
    assert fetch_one("SELECT count(*)::int AS n FROM audit_log WHERE entity_id=%s", [case.id])["n"] == audit
    assert fetch_one("SELECT count(*)::int AS n FROM application_events WHERE application_id=%s", [case.id])["n"] == events
    first = RecordVersion.objects.get(record__category=category, record__external_id="101", number=1)
    assert first.status == "approved" and first.decided_by_name == desk.checker.name
    # A new application is made under the version now in force.
    if category == "product_requirements":
        assert submit(amount=20000, tenure=12).status_code == 400  # it now needs collateral, which this one doesn't pledge
    else:
        newer = kept(desk, filed(tenure=12))
        assert read(newer["product"], newer["rules"]) == after


# --- products kept here --------------------------------------------------------------------------------------


def test_products_are_records_of_their_own_here_and_are_used_without_asking_again(desk):
    from .integration_case import forget
    desk.provider.lists["products"] += [product("202", "SB01", title="School Fees Loan", pricing={"rate": "2"}, limits={"min": 500, "max": 15000}, months=[3, 12]),
        product("303", "AG01", title="Farm Input Loan", segment="SME", pricing={"rate": "3"}, limits={"min": 5000, "max": 250000}, months=[6, 18])]
    id = desk.connect()
    desk.publish(id, *PRICES)
    for category in PRICES:
        assert desk.sync(id, category)["counts"]["new"] == 3
    ok(desk.match("loan_products", "101", internalKey="personal"))
    ok(desk.match("loan_products", "202", newProduct="school-fees"))
    ok(desk.match("loan_products", "303", newProduct="farm-input"))
    desk.approve()
    desk.agree(desk.switch(id, *PRICES))
    assert (desk.offered("school-fees")["maxAmount"], desk.offered("farm-input")["form"], desk.offered("farm-input")["maxAmount"]) == (15000, "business", 250000)
    counted = lambda: (Record.objects.filter(connection_id=id).count(), RecordVersion.objects.filter(record__connection_id=id).count())  # noqa: E731
    assert counted() == (3 * len(PRICES), 3 * len(PRICES))
    for _ in range(3):  # the same lists again and again: nothing is added
        for category in PRICES:
            assert desk.sync(id, category)["counts"].get("unchanged") == 3
    assert counted() == (3 * len(PRICES), 3 * len(PRICES))
    shown = desk.product("school-fees")
    assert {key: shown["sources"]["interest_rates"][key] for key in ("source", "connection", "externalId", "externalCode", "version", "approvedByName")} == \
        {"source": "external", "connection": "lms", "externalId": "202", "externalCode": "SB01", "version": 1, "approvedByName": desk.checker.name}
    assert shown["sources"]["interest_rates"]["confirmedAt"] and shown["inSettings"] is False
    # Kept in the database, not in a cache: with Redis emptied and the LMS down, the same products are offered.
    before = ok(desk.maker.get("/api/v1/products"))["products"]
    forget()
    desk.provider.broken(Reply(503))
    asked = len(desk.provider.requests)
    assert ok(desk.maker.get("/api/v1/products"))["products"] == before and len(desk.provider.requests) == asked


def test_a_version_that_has_ended_isnt_used(desk):
    id = desk.external(*PRICES)
    desk.provider.lists["products"][0].update(rev=2, until="2020-01-31T00:00:00Z", pricing={"rate": "2.75"})
    desk.resync(id, "interest_rates")
    assert desk.offered() is None and {entry["problem"] for entry in desk.product()["problems"]} == {"expired"}


# --- the endpoints that were already there ----------------------------------------------------------


def test_the_existing_endpoints_give_whichever_products_are_in_force(desk, blobs):  # noqa: F811
    desk.provider.lists["products"].append(product("202", "SB01", title="School Fees Loan", pricing={"rate": "2"}, limits={"min": 500, "max": 15000}, months=[3, 12]))
    id = desk.connect()
    desk.publish(id, *PRICES)
    for category in PRICES:
        desk.sync(id, category)
    ok(desk.match("loan_products", "101", internalKey="personal"))
    ok(desk.match("loan_products", "202", newProduct="school-fees"))
    desk.approve()
    assert desk.offered("school-fees") is None  # approved, but its source isn't in force yet
    desk.agree(desk.switch(id, *PRICES, policy={"internalRecords": "keep"}))
    listed = {entry["id"] for entry in ok(desk.maker.get("/api/v1/products"))["products"]}
    assert listed >= {"personal", "business", "school-fees"}  # a hybrid: what the LMS lacks is still ours
    case = submit(amount=5000, tenure=6, loanData={"amount": 5000, "tenure": 6, "productId": "school-fees", "income": "25000", "commitments": "3000"})
    assert case.status_code == 200, case.content
    case = case.json()["id"]
    assert row(case)["product_id"] == "school-fees"
    found = ok(desk.maker.read("/applications?product=school-fees&page=1&pageSize=10"))
    assert [(entry["id"], entry["productName"]) for entry in found["applications"]] == [(case, "School Fees Loan")] and found["total"] == 1
    # Closed to new applications by the LMS: it can't be chosen, and what was filed under it stays readable.
    desk.provider.lists["products"][1].update(open="N", rev=2)
    desk.resync(id, "loan_products")
    assert desk.offered("school-fees") is None
    refused(submit(amount=5000, tenure=6, loanData={"amount": 5000, "tenure": 6, "productId": "school-fees", "income": "25000", "commitments": "3000"}), 400, "product_unavailable")
    desk.provider.lists["products"][1].update(state="CLOSED", rev=3)
    desk.sync(id, "loan_products")
    assert ok(desk.maker.read(f"/applications/{case}"))["product"]["name"] == "School Fees Loan"
    assert ok(desk.maker.read("/applications?product=school-fees"))["applications"][0]["productName"] == "School Fees Loan"


# --- changing sources -------------------------------------------------------------------------------


def test_from_an_lms_to_a_core_banking_system_and_back(desk, blobs):  # noqa: F811
    with Provider() as core:
        core.lists["products"][0].update(pricing={"rate": "3"}, limits={"min": 2000, "max": 80000})
        lms = desk.external(*PRICES, key="lms")
        under_lms = filed()
        cbs = desk.connect("cbs", baseUrl=core.url, systemType="core_banking")
        desk.ready(cbs, *PRICES)
        found = ok(desk.maker.send("/integrations/sources/assessment", {"categories": list(PRICES), "connectionId": cbs, "policy": {"maxAgeMinutes": 1440}}))
        assert found["ready"] and {entry["key"] for entry in found["checks"]} >= {"environment", "connection", "capability", "mapping", "synced", "matched", "approved", "conflicts", "offered", "lost", "routes", "nodeJobs"}
        assert any(entry["changes"].get("interestRate") == {"from": 0.025, "to": 0.03} for entry in found["impact"]["products"])
        desk.agree(desk.switch(cbs, *PRICES, reason="The bank's own catalogue"))
        assert (desk.offered()["interestRate"], desk.offered()["maxAmount"]) == (0.03, 80000)
        shown = kept(desk, under_lms)
        assert shown["product"]["interestRate"] == 0.025 and shown["sources"]["product"]["interest_rates"]["connection"] == "lms"  # filed under the LMS, kept as it was
        for category in PRICES:
            desk.agree(desk.maker.send(f"/integrations/sources/{category}/rollback", {"reason": "Back to the LMS"}))
        assert desk.offered()["interestRate"] == 0.025 and {Source.objects.get(category=key).connection_id for key in PRICES} == {Connection.objects.get(id=lms).id}
        assert kept(desk, under_lms)["product"]["interestRate"] == 0.025


def test_from_core_banking_back_to_the_los_one_category_at_a_time(desk, blobs):  # noqa: F811
    cbs = desk.external(*PRICES, key="cbs", systemType="core_banking")
    under_cbs = filed()
    ours = next(entry for entry in build_products(get_setting("products")) if entry["id"] == "personal")
    desk.agree(desk.switch(None, "interest_rates", reason="Our own rates again"))
    assert (desk.offered()["interestRate"], desk.offered()["maxAmount"]) == (ours["interestRate"], 50000)  # our rate, the bank's limits
    assert ok(desk.maker.read("/integrations/sources/interest_rates"))["source"] == "internal" and Source.objects.get(category="interest_rates").previous["connectionId"] == cbs
    assert ok(desk.maker.read("/integrations/sources"))["mode"] == "hybrid"
    desk.agree(desk.switch(None, *(key for key in PRICES if key != "interest_rates"), reason="All of it ours"))
    assert ok(desk.maker.read("/integrations/sources"))["mode"] == "internal"
    assert {key: desk.offered()[key] for key in ("interestRate", "maxAmount")} == {key: ours[key] for key in ("interestRate", "maxAmount")}
    assert kept(desk, under_cbs)["product"]["interestRate"] == 0.025 and kept(desk, under_cbs)["sources"]["product"]["interest_rates"]["connection"] == "cbs"  # filed under the bank's


def test_a_switch_that_cant_go_through_leaves_the_source_in_force(desk):
    with Provider() as core:
        core.lists["products"][0]["pricing"] = {"rate": "3"}
        desk.external("interest_rates", key="lms")
        cbs = desk.connect("cbs", baseUrl=core.url, systemType="core_banking")
        desk.ready(cbs, "interest_rates")
        proposal = ok(desk.switch(cbs, "interest_rates"))
        ok(desk.maker.send(f"/integrations/connections/{cbs}", {"headers": {"X-Tenant": "zm"}}, method="patch"))  # it goes out of service meanwhile
        refused(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Looked"}), 409, "not_ready")
        assert Source.objects.get(category="interest_rates").connection.key == "lms" and desk.offered()["interestRate"] == 0.025
        assert Change.objects.get(id=proposal["change"]["id"]).status == "pending"


def test_a_switch_is_all_or_nothing(desk, blobs, monkeypatch):  # noqa: F811
    id = desk.connect()
    desk.ready(id, *PRICES)
    earlier = filed()
    proposal = ok(desk.switch(id, *PRICES))
    real, calls = Source.objects.update_or_create, []

    def fails_halfway(*args, **kwargs):
        calls.append(kwargs.get("category"))
        if len(calls) == 3:
            raise RuntimeError("The database went away")
        return real(*args, **kwargs)
    monkeypatch.setattr(Source.objects, "update_or_create", fails_halfway)
    try:
        answer = desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Looked"})
    except RuntimeError:
        answer = None
    monkeypatch.undo()
    assert len(calls) == 3 and (answer is None or answer.status_code == 500)
    assert not Source.objects.exists() and Change.objects.get(id=proposal["change"]["id"]).status == "pending"
    assert kept(desk, earlier)["followsToday"] and desk.offered()["interestRate"] != 0.025  # nothing pinned, nothing switched


def test_what_the_arrangement_amounts_to(desk):
    connection = Connection.objects.create(key="cbs", name="Bank", adapter="rest_json", system_type="core_banking", environment="uat", base_url="https://cbs.example.com")
    assert sources.mode() == "internal"
    Source.objects.bulk_create([Source(category=key, connection=connection) for key in CATEGORIES])
    assert sources.mode() == "core_banking"  # everything from one system
    Source.objects.filter(category="restructuring_rules").update(connection=None)
    assert sources.mode() == "hybrid"
    Source.objects.all().delete()
    assert sources.mode() == "internal"
