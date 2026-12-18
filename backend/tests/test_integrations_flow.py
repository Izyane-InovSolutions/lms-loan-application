"""Configuration from another system, from the first connection to an application that keeps what it was offered
(docs/integrations/ADMIN-GUIDE.md). The other system is tests/integration_case.py's Provider."""
import pytest

from applications.products import build_products
from core.settings_store import get_setting
from integrations.models import Record, Snapshot, Source
from staff.db import fetch_one
from .buyout_case import Person, blobs, submit  # noqa: F401
from .integration_case import PRICES, SECRET, Colleague, age, collateral, desk, ok, product, provider, refused, text_of, versions_of  # noqa: F401

pytestmark = pytest.mark.django_db


def filed(amount=20000, tenure=12, **options):
    answer = submit(amount=amount, tenure=tenure, **options)
    assert answer.status_code == 200, answer.content
    return answer.json()["id"]


# --- the LOS on its own -------------------------------------------------------


def test_a_new_deployment_is_its_own_source_and_offers_what_settings_say(desk):
    catalogue = ok(desk.maker.read("/integrations/catalogue"))
    assert len(catalogue["categories"]) == 24 and {entry["key"] for entry in catalogue["adapters"]} == {"rest_json", "soap_xml"}
    assert catalogue["permissions"] == ["integrations.view", "integrations.manage", "integrations.sync", "integrations.approve"]
    assert all(not entry["enabled"] for entry in catalogue["transactions"])
    listed = ok(desk.maker.read("/integrations/sources"))
    assert listed["mode"] == "internal" and {entry["source"] for entry in listed["sources"]} == {"internal"}
    assert ok(desk.maker.read("/integrations/health"))["status"] == "ok"
    stored = [entry for entry in build_products(get_setting("products")) if entry["enabled"]]
    assert ok(desk.maker.get("/api/v1/products"))["products"] == stored  # exactly what Settings gives
    assert ok(desk.maker.read("/products/personal/configuration")) == {"id": "personal", "name": stored[0]["name"], "currency": "ZMW", "frequencies": None, "calculations": None,
        "penalties": None, "gracePeriod": None, "insurance": None, "repaymentMethods": None, "terms": None}


def test_values_kept_here_for_a_category_no_setting_holds(desk):
    """Penalties are recorded, not calculated. One person proposes them, another approves them."""
    place = "/integrations/internal-records/penalties/personal"
    sent = {"values": {"lateFee": "0.05", "lateFeeType": "percent", "afterDays": 7}, "reason": "The board's charges"}
    saved = ok(desk.maker.send(place, sent, method="put"))
    assert saved["waiting"] and saved["version"]["values"] == {"lateFee": "0.05", "lateFeeType": "percent", "afterDays": 7}
    assert ok(desk.maker.read("/products/personal/configuration"))["penalties"] is None
    refused(desk.maker.send("/integrations/versions/decisions", {"versionIds": [saved["version"]["id"]], "decision": "approve", "note": "My own"}), 403, "four_eyes")
    desk.approve("penalties")
    assert ok(desk.maker.read("/products/personal/configuration"))["penalties"] == {"lateFee": "0.05", "lateFeeType": "percent", "afterDays": 7}
    refused(desk.maker.send(place, sent, method="put"), 400, "unchanged")
    refused(desk.maker.send("/integrations/internal-records/penalties/personal", {"values": {"lateFee": "2", "lateFeeType": "percent"}, "reason": "Too much"}, method="put"), 400, "invalid_input")
    refused(desk.maker.send("/integrations/internal-records/interest_rates/personal", {"values": {"interestRate": "0.1"}, "reason": "Here"}, method="put"), 409, "managed_elsewhere")
    refused(desk.maker.send("/integrations/internal-records/penalties/no-such-product", {"values": {"lateFee": "1", "lateFeeType": "fixed"}, "reason": "Here"}, method="put"), 404, "not_found")


# --- a connection -----------------------------------------------------------------


def test_a_connection_is_tested_and_approved_before_it_is_used(desk):
    id = desk.create()
    shown = ok(desk.maker.read(f"/integrations/connections/{id}"))
    assert (shown["status"], shown["credentialsSet"], shown["credentialsMissing"], shown["test"]) == ("draft", ["token"], [], None)
    refused(desk.maker.send(f"/integrations/connections/{id}/activation", {"active": True, "reason": "Untested"}), 409, "not_tested")
    tested = ok(desk.maker.send(f"/integrations/connections/{id}/test"))
    assert tested["ok"] and tested["detail"] == "It answered 200." and desk.provider.requests[-1]["headers"]["authorization"] == f"Bearer {SECRET}"
    proposal = ok(desk.maker.send(f"/integrations/connections/{id}/activation", {"active": True, "reason": "Tested"}))
    refused(desk.maker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Mine"}), 403, "four_eyes")
    assert ok(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Looked"}))["status"] == "applied"
    assert ok(desk.maker.read(f"/integrations/connections/{id}"))["status"] == "active"
    # A name changes nothing about where or as whom; a header does, and takes it out of service.
    assert ok(desk.maker.send(f"/integrations/connections/{id}", {"name": "The loan system"}, method="patch"))["status"] == "active"
    changed = ok(desk.maker.send(f"/integrations/connections/{id}", {"headers": {"X-Tenant": "zm"}}, method="patch"))
    assert (changed["status"], changed["test"]["current"], changed["credentialsSet"]) == ("inactive", False, ["token"])
    # Another host, or another port of it, loses every credential.
    moved = ok(desk.maker.send(f"/integrations/connections/{id}", {"baseUrl": desk.provider.url.replace(str(desk.provider.port), str(desk.provider.port + 1))}, method="patch"))
    assert (moved["credentialsSet"], moved["credentialsMissing"]) == ([], ["token"])
    refused(desk.maker.send(f"/integrations/connections/{id}/test"), 409, "credentials_missing")
    refused(desk.maker.send("/integrations/connections", desk.values()), 409, "already_exists")


def test_a_connection_out_of_service_stops_its_runs_at_once(desk):
    id = desk.connect()
    desk.publish(id, "loan_products")
    run = ok(desk.ask(id, "loan_products"))
    assert ok(desk.maker.send(f"/integrations/connections/{id}/activation", {"active": False, "reason": "Their outage"}))["waiting"] is False
    assert ok(desk.maker.read(f"/integrations/syncs/{run['id']}"))["sync"]["status"] == "cancelled"
    refused(desk.ask(id, "loan_products"), 409, "connection_inactive")


# --- a mapping ---------------------------------------------------------------------


def test_a_mapping_is_tried_then_published_by_somebody_else(desk):
    id = desk.connect()
    place = f"/integrations/connections/{id}/mappings/interest_rates"
    refused(desk.maker.send(f"{place}/publication", {"reason": "Nothing yet"}), 409, "no_draft")
    ok(desk.maker.send(place, desk.mapping("interest_rates"), method="put"))
    tried = ok(desk.maker.send(f"{place}/preview", {}))
    assert tried["from"] == "system" and tried["shown"][0]["values"] == {"interestRate": "0.025", "interestBasis": "month"} and tried["valid"] == 1
    sample = ok(desk.maker.send(f"{place}/preview", {"records": [{"id": "x", "state": "ACTIVE", "pricing": {"rate": "abc"}}]}))
    assert sample["from"] == "sample" and sample["shown"][0]["errors"] == {"interestRate": "isn’t a number"}
    proposal = ok(desk.maker.send(f"{place}/publication", {"reason": "Tried"}))
    # Saving again withdraws the draft somebody was about to approve; the proposal can't publish the new one.
    ok(desk.maker.send(place, desk.mapping("interest_rates", fields=[{"target": "interestRate", "source": "pricing.rate", "transform": "percent_to_fraction"}, {"target": "interestBasis", "constant": "loan"}]), method="put"))
    refused(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Old"}), 409, "stale")
    refused(desk.maker.send(f"{place}/publication", {"reason": "The new one"}), 409, "change_pending")  # the old proposal is still waiting: it has to be turned down
    ok(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "reject", "note": "Replaced"}))
    desk.agree(desk.maker.send(f"{place}/publication", {"reason": "The new one"}))
    shown = ok(desk.maker.read(place))
    assert shown["active"]["number"] == 2 and shown["draft"] is None and [entry["status"] for entry in shown["history"]] == ["withdrawn"]


@pytest.mark.parametrize("fields, words", [
    ([{"target": "interestRate", "source": "pricing.rate", "expression": "rate * 12"}, {"target": "interestBasis", "constant": "month"}], "isn’t something a line of a mapping has"),
    ([{"target": "interestRate", "source": "pricing.rate", "transform": "eval"}, {"target": "interestBasis", "constant": "month"}], "transform is one of"),
    ([{"target": "interestBasis", "constant": "month"}], "required and aren’t mapped: interestRate"),
    ([{"target": "interestRate", "source": "a..b"}, {"target": "interestBasis", "constant": "month"}], "isn’t a path"),
    ([{"target": "interestRate", "constant": "0.1"}, {"target": "interestBasis", "constant": "yearly"}], "isn’t one of: loan, month"),
])
def test_a_mapping_is_configuration_and_nothing_that_runs(desk, fields, words):
    id = desk.connect()
    answer = desk.maker.send(f"/integrations/connections/{id}/mappings/interest_rates", desk.mapping("interest_rates", fields=fields), method="put")
    assert words in refused(answer, 400, "invalid_input")


# --- from the LMS ------------------------------------------------------------------


def test_products_come_from_the_lms_once_the_switch_is_approved(desk, blobs):  # noqa: F811
    before = desk.offered()
    id = desk.connect()
    desk.ready(id, *PRICES)
    assert desk.offered() == before  # retrieved and approved, but not yet in force
    assessment = ok(desk.maker.send("/integrations/sources/assessment", {"categories": list(PRICES), "connectionId": id, "policy": {"maxAgeMinutes": 1440}}))
    assert assessment["ready"] and {entry["id"] for entry in assessment["impact"]["products"]} >= {"personal", "business"}
    lost = next(entry for entry in assessment["checks"] if entry["key"] == "lost")
    assert not lost["ok"] and not lost["blocking"] and "Business" in lost["detail"]  # the LMS has no business loan, and the policy withdraws what it lacks
    desk.agree(desk.switch(id, *PRICES))
    offered = desk.offered()
    assert (offered["name"], offered["interestRate"], offered["interestBasis"], offered["minAmount"], offered["maxAmount"], offered["minTenure"], offered["maxTenure"], offered["facilityFee"], offered["facilityFeeType"], offered["eligibility"]["repaymentShare"]) \
        == ("Salary Advance", 0.025, "month", 1000, 50000, 1, 24, 0.03, "percent", 0.4)
    assert desk.offered("business") is None
    shown = desk.product()
    assert shown["sources"]["interest_rates"]["source"] == "external" and shown["sources"]["interest_rates"]["connection"] == "lms" and shown["problems"] == []
    assert ok(desk.maker.read("/integrations/sources"))["mode"] == "hybrid"
    refused(submit(amount=65000, tenure=12), 400, "invalid_amount")  # Settings' K100,000 limit isn't the one in force
    case = filed()
    kept = ok(desk.maker.read(f"/applications/{case}/configuration"))
    assert not kept["followsToday"] and kept["product"]["interestRate"] == 0.025 and kept["sources"]["product"]["interest_rates"]["connection"] == "lms"
    assert [entry["reason"] for entry in kept["history"]] == ["submitted"]
    # The LMS raises the rate. Nothing moves until somebody approves it, and the case keeps what it was offered.
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    assert desk.offered()["interestRate"] == 0.025 and versions_of("interest_rates") == [(1, "approved"), (2, "pending")]
    desk.approve("interest_rates")
    assert desk.offered()["interestRate"] == 0.03
    kept = ok(desk.maker.read(f"/applications/{case}/configuration"))
    assert kept["product"]["interestRate"] == 0.025 and kept["differsFromToday"]["product.interestRate"] == {"from": 0.025, "to": 0.03}
    assert ok(desk.maker.read(f"/applications/{case}"))["product"]["interestRate"] == 0.025
    # Moving it to today's takes a second person who may decide cases.
    officer, approver = Colleague("loan_officer"), Colleague("loan_officer")
    refused(officer.send(f"/applications/{case}/configuration/amendments", {"reason": "Not my case"}), 403, "not_taken")
    ok(officer.send(f"/applications/{case}/actions", {"action": "take", "version": fetch_one("SELECT version FROM applications WHERE id=%s", [case])["version"]}))
    proposal = ok(officer.send(f"/applications/{case}/configuration/amendments", {"reason": "The customer asked for the new terms"}))
    refused(officer.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Mine"}), 403, "four_eyes")
    ok(approver.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Agreed with the customer"}))
    kept = ok(desk.maker.read(f"/applications/{case}/configuration"))
    assert kept["product"]["interestRate"] == 0.03 and kept["differsFromToday"] == {} and [entry["reason"] for entry in kept["history"]] == ["amended", "submitted"]


def test_a_product_only_the_lms_has(desk):
    desk.provider.lists["products"].append(product("202", "SB01", title="School Fees Loan", pricing={"rate": "2"}, limits={"min": 500, "max": 15000}, months=[3, 12]))
    id = desk.connect()
    desk.publish(id, *PRICES)
    for category in PRICES:
        desk.sync(id, category)
    ok(desk.match("loan_products", "101", internalKey="personal"))
    refused(desk.match("loan_products", "202", newProduct="personal"), 409, "already_exists")
    refused(desk.match("interest_rates", "202", newProduct="school-fees"), 400, "unknown_key")
    ok(desk.match("loan_products", "202", newProduct="school-fees"))
    assert Record.objects.filter(external_code="SB01", internal_key="school-fees").count() == len(PRICES)  # the same code in every category
    desk.approve()
    desk.agree(desk.switch(id, *PRICES))
    offered = desk.offered("school-fees")
    assert (offered["name"], offered["form"], offered["interestRate"], offered["maxAmount"], offered["minTenure"]) == ("School Fees Loan", "personal", 0.02, 15000, 3)
    assert "school-fees" not in get_setting("products")  # Settings is never written to


def test_a_product_without_a_price_of_its_own_isnt_offered(desk):
    """The form's starting values are never a price."""
    desk.provider.lists["products"].append(product("202", "SB01", title="School Fees Loan"))
    id = desk.connect()
    desk.publish(id, "loan_products")
    desk.sync(id, "loan_products")
    ok(desk.match("loan_products", "101", internalKey="personal"))
    ok(desk.match("loan_products", "202", newProduct="school-fees"))
    desk.approve()
    desk.agree(desk.switch(id, "loan_products"))
    assert desk.offered("school-fees") is None
    assert [problem["problem"] for problem in desk.product("school-fees")["problems"]] == ["incomplete"]


def test_what_the_lms_stops_offering_stops_at_once_and_what_is_merely_missing_does_not(desk):
    id = desk.external("loan_products")
    desk.provider.lists["products"] = []
    run = desk.sync(id, "loan_products")
    assert (run["status"], run["errorCode"]) == ("failed", "empty_answer") and desk.offered()  # an empty list is more likely wrong than right
    desk.provider.lists["products"] = [product(id="999", code="OTHER")]
    run = desk.sync(id, "loan_products")
    assert run["status"] == "succeeded" and run["counts"]["missing"] == 1 and desk.offered()  # absent from one list isn't gone
    desk.provider.lists["products"] = [product(state="CLOSED", rev=2)]
    run = desk.sync(id, "loan_products")
    assert run["counts"]["discontinued"] == 1 and desk.offered() is None and desk.product()["problems"] == [{"category": "loan_products", "problem": "discontinued", "detail": "The source no longer offers it."}]
    desk.provider.lists["products"] = [product(rev=3)]
    desk.sync(id, "loan_products")
    assert desk.offered() is None and versions_of("loan_products")[-1] == (2, "pending")  # coming back is a change like any other
    desk.approve()
    assert desk.offered()["name"] == "Salary Advance"


def test_a_product_missing_from_so_many_complete_lists_is_gone(desk):
    id = desk.external("loan_products", policy={"missingAfter": 2})
    desk.provider.lists["products"] = [product(id="999", code="OTHER")]
    desk.sync(id, "loan_products")
    assert desk.offered()
    desk.sync(id, "loan_products")
    assert desk.offered() is None and Record.objects.get(external_id="101").status == "discontinued"


def test_what_is_too_old_to_rely_on_isnt_used_unless_the_policy_says_to_use_ours(desk):
    id = desk.external(*PRICES, policy={"maxAgeMinutes": 60})
    assert desk.offered()["interestRate"] == 0.025
    age("interest_rates", 61)
    assert desk.offered() is None and desk.product()["problems"] == [{"category": "interest_rates", "problem": "stale", "detail": "What the source said is too old to rely on."}]
    health = ok(desk.maker.read("/integrations/health"))
    assert health["status"] == "failing" and health["productsNotOffered"][0]["id"] == "personal"
    desk.sync(id, "interest_rates")  # it confirms what it said: no approval needed for that
    assert desk.offered()["interestRate"] == 0.025
    desk.agree(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"whenUnavailable": "use_internal"}, "reason": "Our rates are a safe fallback"}, method="put"))
    age("interest_rates", 61)
    stored = next(entry for entry in build_products(get_setting("products")) if entry["id"] == "personal")
    offered = desk.offered()
    assert offered["interestRate"] == stored["interestRate"] and offered["minAmount"] == 1000  # ours for the rate, theirs for the rest
    assert desk.product()["sources"]["interest_rates"]["source"] == "internal_fallback"


def test_an_override_of_ours_needs_the_policy_and_a_second_person(desk):
    id = desk.external(*PRICES)
    record = desk.record("interest_rates")
    sent = {"field": "interestRate", "value": "0.02", "reason": "Staff rate"}
    refused(desk.maker.send(f"/integrations/records/{record.id}/overrides", sent), 409, "externally_owned")
    desk.agree(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"ownership": "local_override"}, "reason": "We may set our own"}, method="put"))
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", sent))
    assert desk.offered()["interestRate"] == 0.02
    assert desk.product()["sources"]["interest_rates"]["overridden"]["interestRate"]["externalValue"] == "0.025"
    # Their rate moves while ours stands in for it: ours stays, and somebody is asked.
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.resync(id, "interest_rates")
    conflict = ok(desk.maker.read("/integrations/conflicts"))["conflicts"][0]
    assert (conflict["kind"], conflict["field"], conflict["externalValue"], conflict["localValue"]) == ("override", "interestRate", "0.03", "0.02") and desk.offered()["interestRate"] == 0.02
    refused(desk.maker.send(f"/integrations/conflicts/{conflict['id']}/resolution", {"resolution": "keep_ours", "note": "Still the staff rate"}), 403, "four_eyes")
    ok(desk.checker.send(f"/integrations/conflicts/{conflict['id']}/resolution", {"resolution": "use_theirs", "note": "The staff rate ends"}))
    assert desk.offered()["interestRate"] == 0.03


def test_a_change_of_source_pins_every_case_already_filed(desk, blobs):  # noqa: F811
    earlier = filed()
    assert ok(desk.maker.read(f"/applications/{earlier}/configuration"))["followsToday"]  # a case worked from Settings follows Settings, as before
    desk.external(*PRICES)
    kept = ok(desk.maker.read(f"/applications/{earlier}/configuration"))
    assert not kept["followsToday"] and kept["product"]["interestRate"] == next(entry for entry in build_products(get_setting("products")) if entry["id"] == "personal")["interestRate"]
    assert [entry["reason"] for entry in kept["history"]] == ["switched", "submitted"]
    assert ok(desk.maker.read(f"/applications/{earlier}"))["product"]["maxAmount"] == 100000  # what it was filed under, not the LMS's 50,000
    # Back to the LOS: the history stays, and nothing filed changes again.
    desk.agree(desk.maker.send("/integrations/sources/interest_rates/rollback", {"reason": "Their rates are wrong"}))
    assert ok(desk.maker.read("/integrations/sources/interest_rates"))["source"] == "internal"
    assert Source.objects.get(category="amount_limits").connection_id is not None
    assert ok(desk.maker.read(f"/applications/{earlier}/configuration"))["product"]["interestRate"] == kept["product"]["interestRate"]
    assert Snapshot.objects.count() >= 2


def test_settings_can_no_longer_change_what_the_lms_owns(desk):
    desk.external("interest_rates")
    personal = next(entry for entry in build_products(get_setting("products")) if entry["id"] == "personal")  # as the Settings page sends it
    answer = desk.maker.send("/settings/products", {"personal": {**personal, "interestRate": 0.5}}, method="put")
    assert refused(answer, 400, "externally_owned").startswith("Personal")
    assert answer.json()["field"] == "interestRate" and answer.json()["connection"] == "lms"
    ok(desk.maker.send("/settings/products", {"personal": {**personal, "tagline": "Paid on payday"}}, method="put"))  # the rest is still ours
    ok(desk.maker.send("/settings/products", {"personal": {**personal, "tagline": "Paid on payday", "interestRate": 0.025}}, method="put"))  # what is in force anyway changes nothing
    assert desk.offered()["interestRate"] == 0.025 and desk.offered()["tagline"] == "Paid on payday"


def test_collateral_rules_from_the_lms(desk):
    id = desk.external("haircuts", "ltv_ratios")
    catalog = ok(desk.maker.get("/api/v1/products"))["collateralCatalog"]
    vehicle = next(entry for entry in catalog["types"] if entry["key"] == "motor_vehicle")
    assert (vehicle["haircut"], vehicle["ltv"]) == (0.3, 0.6)
    desk.provider.lists["collateral"].append(collateral("c2", "spaceship"))
    run = desk.sync(id, "haircuts")
    assert run["counts"]["new"] == 1 and Record.objects.get(external_id="c2", category="haircuts").internal_key is None  # never guessed from a name
    refused(desk.match("haircuts", "c2", newProduct="spaceship"), 400, "unknown_key")


def test_buyout_rules_from_the_lms_are_a_draft_with_its_own_approval(desk):
    from applications import loan_policy
    before = loan_policy.current_version()
    id = desk.connect()
    desk.publish(id, "loan_buyout_rules")
    desk.sync(id, "loan_buyout_rules")
    assert Record.objects.get(category="loan_buyout_rules").internal_key == "default"
    desk.approve()
    desk.agree(desk.switch(id, "loan_buyout_rules"))
    draft = fetch_one("SELECT * FROM loan_policy_versions WHERE status='draft' ORDER BY created_at DESC LIMIT 1")
    assert draft and draft["policy"]["buyouts"]["maximumLoans"] == 4 and draft["policy"]["buyouts"]["quotationDays"] == 21
    assert loan_policy.current_version() == before  # nothing in force has changed


def test_incremental_and_single_record_synchronisations(desk):
    id = desk.external("interest_rates")
    desk.provider.lists["products"].append(product("303", "XX"))
    desk.provider.lists["products"][0].update(pricing={"rate": "2.75"}, rev=2)
    desk.provider.changed = {"101"}
    run = desk.sync(id, "interest_rates", "incremental")
    assert (run["status"], run["counts"]["received"], run["counts"]["modified"]) == ("succeeded", 1, 1)
    assert "updatedSince=" in desk.provider.requests[-1]["path"]
    run = desk.sync(id, "interest_rates", "single", externalId="303")
    assert (run["counts"]["received"], run["counts"]["new"]) == (1, 1) and desk.provider.requests[-1]["path"].startswith("/v1/products/303")
    refused(desk.ask(id, "interest_rates", "single"), 400, "invalid_input")


def test_the_history_of_a_product_and_of_its_synchronisations(desk):
    id = desk.external("interest_rates")
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.resync(id, "interest_rates", decision="reject")
    assert desk.offered()["interestRate"] == 0.025  # rejected: what was approved stays, and is still confirmed
    history = desk.product()["history"]["versions"]
    assert [(entry["number"], entry["status"]) for entry in history if entry["category"] == "interest_rates"] == [(2, "rejected"), (1, "approved")]
    runs = ok(desk.maker.read(f"/integrations/syncs?connectionId={id}&category=interest_rates"))
    assert runs["total"] == 2 and all(entry["status"] == "succeeded" for entry in runs["syncs"])
    second = next(entry for entry in runs["syncs"] if entry["counts"]["modified"])  # both began in this test's one transaction, so at the same time
    detail = ok(desk.maker.read(f"/integrations/syncs/{second['id']}?outcome=modified"))
    assert detail["items"][0]["detail"]["changes"] == {"interestRate": {"from": "0.025", "to": "0.03"}}
    assert SECRET not in text_of(runs, detail, history)
