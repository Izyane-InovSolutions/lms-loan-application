"""Who may do what, what is never shown, where the LOS may connect, and what it does with an answer it shouldn't trust
(docs/integrations/SECURITY.md)."""
import gzip
import json
import logging
import uuid

import pytest
from django.test import Client

from core.kv import kv
from integrations import connections as connection_service, sources, sync
from integrations.models import Connection, Record, SyncRun
from integrations.providers import transactions
from integrations.providers.base import ProviderError
from integrations.providers.http import Http, allowed_address, check_address, resolve
from integrations.routes import ROUTES
from staff.db import execute, fetch_all, fetch_one
from ._integration_servers import Reply
from .buyout_case import blobs, new_role, submit  # noqa: F401
from .integration_case import PRICES, SECRET, Colleague, desk, ok, product, provider, refused, text_of  # noqa: F401

pytestmark = pytest.mark.django_db

OPEN = {"/products/:id/configuration"}  # what any applicant may read
CASES = {"/applications/:id/configuration", "/applications/:id/configuration/amendments"}  # case permissions, not integration ones
CHANGES = {"/integrations/changes", "/integrations/changes/:id", "/integrations/changes/:id/decision"}  # also read by those who decide cases


def address(path):
    return "/api/v1" + path.replace(":category", "interest_rates").replace(":key", "personal").replace(":id", str(uuid.uuid4()))


def call(client, method, path):
    if method == "GET":
        return client.get(address(path))
    return getattr(client, method.lower())(address(path), data="{}", content_type="application/json")


def decide(person, proposal, decision="approve"):
    return person.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": decision, "note": "Read it"})


# --- who may ---------------------------------------------------------------------


def test_every_endpoint_turns_away_whoever_may_not_use_it(desk):
    anybody, customer, officer = Client(), Colleague("customer"), Colleague("loan_officer")
    for method, path, _ in ROUTES:
        if path in OPEN:
            continue
        assert call(anybody, method, path).status_code == 401, (method, path)
        assert call(customer, method, path).status_code == 403, (method, path)
        if path not in CASES | CHANGES:
            assert call(officer, method, path).status_code == 403, (method, path)  # a role has none of these until governance grants it
    assert ok(officer.read("/integrations/changes"))["changes"] == []  # an officer who decides cases sees amendments, and nothing else
    assert call(Client(), "GET", "/products/personal/configuration").status_code == 200


def test_access_is_granted_by_one_person_and_approved_by_another(desk):
    new_role("integration_officer", ["cases.work"])
    clerk = Colleague("integration_officer")
    assert call(clerk, "POST", "/integrations/connections").status_code == 403
    proposal = ok(desk.maker.send("/integrations/governance", {"policy": {"access": {"integration_officer": ["integrations.manage", "integrations.sync"]}}, "reason": "Our integration team"}, method="put"))
    assert proposal["waiting"] and call(clerk, "POST", "/integrations/connections").status_code == 403
    refused(decide(desk.maker, proposal), 403, "four_eyes")
    ok(decide(desk.checker, proposal))
    assert ok(clerk.read("/integrations/catalogue"))["permissions"] == ["integrations.view", "integrations.manage", "integrations.sync"]
    # They can set things up, but not approve anything, nor give themselves the right to.
    assert ok(clerk.send("/integrations/connections", desk.values("core", systemType="core_banking")))["status"] == "draft"
    refused(clerk.send("/integrations/versions/decisions", {"versionIds": [str(uuid.uuid4())], "decision": "approve", "note": "Me"}), 403, "forbidden")
    own = ok(clerk.send("/integrations/governance", {"policy": {"access": {"integration_officer": ["integrations.manage", "integrations.sync", "integrations.approve"]}}, "reason": "Faster"}, method="put"))
    refused(decide(clerk, own), 403, "forbidden")
    assert ok(decide(clerk, own, "withdraw"))["status"] == "withdrawn"
    for role in ("admin", "customer", "nobody"):
        refused(desk.maker.send("/integrations/governance", {"policy": {"access": {role: ["integrations.view"]}}, "reason": "No"}, method="put"), 400, "invalid_input")


def test_one_person_cant_approve_what_they_set_in_motion(desk):
    id = desk.connect()
    desk.publish(id, "interest_rates")
    started = ok(desk.checker.send("/integrations/syncs", {"connectionId": id, "category": "interest_rates"}))  # the checker starts this one
    sync.run(started["id"])
    ok(desk.match("interest_rates", internalKey="personal"))
    version = desk.pending()[0]["id"]
    refused(desk.checker.send("/integrations/versions/decisions", {"versionIds": [version], "decision": "approve", "note": "Mine"}), 403, "four_eyes")
    refused(desk.maker.send("/integrations/versions/decisions", {"versionIds": [version], "decision": "approve", "note": "My mapping"}), 403, "four_eyes")  # the maker wrote the mapping
    third = Colleague("admin")
    assert ok(third.send("/integrations/versions/decisions", {"versionIds": [version], "decision": "approve", "note": "Neither"}))["versions"][0]["status"] == "approved"
    # Somebody who edited a connection since it was last in service can't put it back either.
    ok(desk.checker.send(f"/integrations/connections/{id}", {"headers": {"X-Tenant": "zm"}}, method="patch"))
    ok(desk.maker.send(f"/integrations/connections/{id}/test"))
    proposal = ok(desk.maker.send(f"/integrations/connections/{id}/activation", {"active": True, "reason": "Again"}))
    refused(decide(desk.checker, proposal), 403, "four_eyes")
    ok(decide(third, proposal))


def test_accepting_many_losses_at_once_is_for_whoever_may_approve(desk):
    new_role("integration_officer", ["cases.work"])
    ok(decide(desk.checker, ok(desk.maker.send("/integrations/governance", {"policy": {"access": {"integration_officer": ["integrations.sync"]}}, "reason": "Operators"}, method="put"))))
    id = desk.connect()
    desk.publish(id, "interest_rates")
    refused(Colleague("integration_officer").send("/integrations/syncs", {"connectionId": id, "category": "interest_rates", "acceptLosses": True}), 403, "forbidden")


# --- what is never shown ------------------------------------------------------------


def test_credentials_go_in_and_never_come_out(desk, caplog):
    caplog.set_level(logging.DEBUG)
    id = desk.create(credentials={"token": SECRET, "headers": {"X-Signature": SECRET + "-header"}})
    oauth = ok(desk.maker.send("/integrations/connections", desk.values("core", authType="oauth2_client_credentials", authSettings={"tokenUrl": desk.provider.url + "/oauth/token", "clientId": "los"})))
    ok(desk.maker.send(f"/integrations/connections/{oauth['id']}/credentials", {"clientSecret": SECRET + "-client"}, method="put"))
    tested = ok(desk.maker.send(f"/integrations/connections/{oauth['id']}/test"))
    assert tested["ok"] and desk.provider.requests[-1]["headers"]["authorization"] == "Bearer token-of-the-day"
    cached = kv.get(Http(Connection.objects.get(id=oauth["id"])).token_key())  # kept for the next request, encrypted
    assert cached and str(cached).startswith("enc:v1:") and "token-of-the-day" not in str(cached)
    desk.provider.broken(Reply(401, json_body={"error": f"bad token {SECRET}"}))
    failed = ok(desk.maker.send(f"/integrations/connections/{id}/test"))
    assert (failed["ok"], failed["code"], failed["detail"]) == (False, "not_authorised", "It refused our credentials (401).")
    desk.provider.mended()
    shown = [ok(desk.maker.read(f"/integrations/connections/{id}")), ok(desk.maker.read("/integrations/connections")), ok(desk.maker.read("/integrations/health")), failed, tested]
    assert shown[0]["credentialsSet"] == ["token"] and shown[0]["secretHeaders"] == ["X-Signature"]
    audits = fetch_all("SELECT action, detail FROM audit_log WHERE action LIKE 'integrations.%%'")
    changed = next(entry["detail"] for entry in audits if entry["action"] == "integrations.connection_credentials_changed")
    assert (changed["set"], changed["cleared"]) == (["headers", "token"], [])
    stored = Connection.objects.get(id=id).secrets
    assert stored["token"].startswith("enc:v1:") and stored["headers"]["X-Signature"].startswith("enc:v1:")
    for found in (text_of(*shown), text_of(*audits), caplog.text, text_of(*fetch_all("SELECT * FROM integration_changes"))):
        assert SECRET not in found and "token-of-the-day" not in found


@pytest.mark.parametrize("changes, words", [
    ({"headers": {"X-Api-Key": "abc"}}, "looks like a credential"),
    ({"headers": {"Authorization": "Basic abc"}}, "isn’t a header you can set here"),
    ({"testPath": "/ping?access_token=abc"}, "no credential"),
    ({"baseUrl": "https://user:pass@lms.example.com"}, "Credentials go in their own fields"),
    ({"baseUrl": "https://lms.example.com/?key=abc"}, "can’t have a query"),
    ({"baseUrl": "ftp://lms.example.com"}, "must start with https://"),
])
def test_a_credential_cant_be_put_where_it_would_be_shown(desk, changes, words):
    assert words in refused(desk.maker.send("/integrations/connections", desk.values(**changes)), 400, "invalid_input")


def test_a_new_host_loses_the_credentials_so_they_cant_be_sent_elsewhere(desk):
    id = desk.connect()
    oauth = desk.create("core", authType="oauth2_client_credentials", authSettings={"tokenUrl": desk.provider.url + "/oauth/token", "clientId": "los"}, credentials={"clientSecret": SECRET})
    moved = ok(desk.maker.send(f"/integrations/connections/{oauth}", {"authSettings": {"tokenUrl": "https://elsewhere.example.com/token", "clientId": "los"}}, method="patch"))
    assert moved["credentialsSet"] == []
    moved = ok(desk.maker.send(f"/integrations/connections/{id}", {"baseUrl": "https://elsewhere.example.com"}, method="patch"))
    assert (moved["credentialsSet"], moved["status"]) == ([], "inactive")
    assert "credentialsCleared" in fetch_one("SELECT detail FROM audit_log WHERE action='integrations.connection_changed' ORDER BY id DESC LIMIT 1")["detail"]


# --- where it may connect -------------------------------------------------------------


def test_the_local_network_is_out_of_reach_unless_the_deployment_allows_it(desk, settings):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = []
    refused(desk.maker.send("/integrations/connections", desk.values()), 400, "invalid_input")  # plain http only for a listed host
    id = desk.create(baseUrl=desk.provider.url.replace("http://", "https://"))
    tested = ok(desk.maker.send(f"/integrations/connections/{id}/test"))
    assert (tested["ok"], tested["code"]) == (False, "address_not_allowed") and desk.provider.requests == []


@pytest.mark.parametrize("ip", ["169.254.169.254", "fd00:ec2::254", "100.100.100.200", "0.0.0.0", "127.0.0.1", "10.0.0.1", "::1", "::ffff:169.254.169.254", "::ffff:10.0.0.1",
    "64:ff9b::a9fe:a9fe", "64:ff9b::a00:1", "2002:a9fe:a9fe::1", "2002:0a00:0001::1", "2001:0:4136:e378:8000:63bf:f5ff:fffe", "64:ff9b:1::5db8:d822"])
def test_metadata_and_disguised_private_addresses_are_never_reached(settings, ip):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = []
    assert not allowed_address(ip, "lms.example.com")


def test_a_public_address_is_reached(settings):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = []
    assert allowed_address("93.184.216.34", "lms.example.com") and allowed_address("2606:2800:220:1:248:1893:25c8:1946", "lms.example.com") and allowed_address("64:ff9b::5db8:d822", "lms.example.com")


def test_not_even_a_listed_host_reaches_the_cloud_metadata_service(settings):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = ["metadata.internal"]
    assert not allowed_address("169.254.169.254", "metadata.internal") and allowed_address("10.1.2.3", "metadata.internal")


def test_a_name_with_one_private_address_among_public_ones_is_refused(monkeypatch, settings):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = []
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(None, None, None, "", ("93.184.216.34", 443)), (None, None, None, "", ("10.0.0.5", 443))])
    with pytest.raises(ProviderError) as caught:
        resolve("lms.example.com", 443)
    assert caught.value.code == "address_not_allowed"


def test_a_live_los_speaks_only_https(settings):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS, settings.IS_PRODUCTION = ["127.0.0.1"], True
    with pytest.raises(ValueError):
        check_address("http://127.0.0.1:8080")


def test_a_live_los_takes_its_configuration_only_from_a_live_system(desk, settings):
    id = desk.connect()
    desk.ready(id, "interest_rates")
    settings.IS_PRODUCTION = True  # asked of the assessment alone: the stand-in system speaks plain http
    found = sources.assess(["interest_rates"], Connection.objects.get(id=id), {"maxAgeMinutes": 1440})
    environment = next(entry for entry in found["checks"] if entry["key"] == "environment")
    assert (environment["ok"], environment["blocking"], found["ready"]) == (False, True, False) and "uat" in environment["detail"]
    Connection.objects.filter(id=id).update(environment="production")
    assert next(entry for entry in sources.assess(["interest_rates"], Connection.objects.get(id=id), {"maxAgeMinutes": 1440})["checks"] if entry["key"] == "environment")["ok"]


def test_a_redirect_is_not_followed(desk):
    id = desk.create()
    desk.provider.broken(Reply(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"}))
    tested = ok(desk.maker.send(f"/integrations/connections/{id}/test"))
    assert (tested["ok"], tested["code"]) == (False, "redirected") and len(desk.provider.requests) == 1


# --- what it does with an answer ------------------------------------------------------------


@pytest.mark.parametrize("reply, code", [
    (Reply(200, b"<html>maintenance</html>", content_type="text/html"), "unexpected_answer"),
    (Reply(200, b'{"data": {"items": [{"id": "101", "pricing": {"rate": NaN}}]}, "meta": {"total": 1}}', content_type="application/json"), "unexpected_answer"),
    (Reply(200, json_body={"data": {"things": []}}), "unexpected_answer"),
    (Reply(200, json_body={"data": {"items": "everything"}, "meta": {"total": 1}}), "unexpected_answer"),
    (Reply(200, json_body={"data": {"items": [product()]}, "meta": {"total": 7}}), "incomplete_answer"),
    (Reply(200, json_body={"data": {"items": [product(), product("102", "X")]}, "meta": {"total": 9}}), "repeating_pages"),
    (Reply(200, json.dumps({"data": {"items": [product(description="x" * 40000)]}, "meta": {"total": 1}}).encode(), content_type="application/json"), "answer_too_large"),
    (Reply(200, gzip.compress(b"{}"), content_type="application/json", headers={"Content-Encoding": "gzip"}), "unexpected_answer"),
    (Reply(500, b"Internal error: token " + SECRET.encode()), "provider_error"),
])
def test_an_answer_that_cant_be_trusted_changes_nothing(desk, reply, code):
    id = desk.external("interest_rates")
    ok(desk.maker.send(f"/integrations/connections/{id}", {"limits": {"maxResponseKb": 16, "maxAttempts": 1}}, method="patch"))
    before = list(Record.objects.order_by("id").values_list("id", "checksum", "status", "confirmed_at"))
    desk.provider.broken(reply)
    made = ok(desk.ask(id, "interest_rates"))
    sync.run(made["id"])
    desk.provider.mended()
    run = SyncRun.objects.get(id=made["id"])
    assert (run.status, run.error_code) in (("failed", code), ("retrying", code)) and SECRET not in (run.error_message or "")
    assert list(Record.objects.order_by("id").values_list("id", "checksum", "status", "confirmed_at")) == before  # nothing written
    assert desk.offered()["interestRate"] == 0.025


def test_xml_with_a_document_type_is_refused():
    from integrations.providers.soap_xml import parse
    bomb = b'<?xml version="1.0"?><!DOCTYPE lol [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]><Envelope><Body>&b;</Body></Envelope>'
    outside = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><Envelope><Body>&e;</Body></Envelope>'
    external_dtd = b'<?xml version="1.0"?><!DOCTYPE Envelope SYSTEM "http://169.254.169.254/latest/x.dtd"><Envelope><Body/></Envelope>'
    for body in (bomb, outside, external_dtd):
        with pytest.raises(ProviderError) as caught:
            parse(body)
        assert caught.value.code == "unexpected_answer"


def test_configuration_is_only_ever_read(desk):
    id = desk.connect()
    place = f"/integrations/connections/{id}/mappings/interest_rates"
    for path in ("/v1/products/create", "/v1/loans/disburse", "/v1/products"):
        assert "only sent to an operation whose name says it reads" in refused(desk.maker.send(place, desk.mapping("interest_rates", request={"method": "POST", "path": path}), method="put"), 400, "invalid_input")
    ok(desk.maker.send(place, desk.mapping("interest_rates", request={"method": "POST", "path": "/v1/products/search", "records": "data.items"}), method="put"))
    soap = desk.create("core", adapter="soap_xml")
    for operation in ("CreateLoan", "UpdateProduct", "GetAndDeleteProducts", "DisburseLoan"):
        sent = desk.mapping("interest_rates", request={"operation": operation, "namespace": "urn:x", "records": "GetProductsResponse.products.product"})
        assert "only an operation whose name says it reads" in refused(desk.maker.send(f"/integrations/connections/{soap}/mappings/interest_rates", sent, method="put"), 400, "invalid_input")
    desk.publish(id, "interest_rates")
    desk.sync(id, "interest_rates")
    assert {request["method"] for request in desk.provider.requests} == {"GET"}
    with pytest.raises(transactions.NotEnabled):
        transactions.execute(transactions.Instruction("disburse", "key-1", str(uuid.uuid4()), "a", "b"))


def test_what_is_sent_is_checked_and_nothing_unknown_is_ignored(desk):
    answer = desk.maker.send("/integrations/connections", {**desk.values(), "maxAgeMinute": 5})
    assert refused(answer, 400, "invalid_input") == "maxAgeMinute: isn’t something this accepts." and answer.json()["errors"] == {"maxAgeMinute": "isn’t something this accepts."}
    refused(desk.maker.send("/integrations/connections", ["not", "an", "object"]), 400, "invalid_input")
    refused(desk.maker.send("/integrations/connections", {**desk.values(), "limits": {"requestsPerMinute": 100000}}), 400, "invalid_input")
    refused(desk.maker.send("/integrations/syncs", {"connectionId": "not-an-id", "category": "interest_rates"}), 400, "invalid_input")
    refused(desk.maker.read("/integrations/records?status=everything"), 400, "invalid_input")
    assert desk.maker.read(f"/integrations/connections/{uuid.uuid4()}").status_code == 404


def test_their_text_is_kept_as_text(desk):
    words = "<script>alert(1)</script>'; DROP TABLE applications; --"
    desk.provider.lists["products"] = [product(title=words)]
    id = desk.connect()
    desk.publish(id, "loan_products")
    desk.sync(id, "loan_products")
    found = ok(desk.maker.read("/integrations/records?q=%27%3B%20DROP%20TABLE%20applications%3B%20--"))
    assert found["records"][0]["label"] == words
    assert fetch_one("SELECT to_regclass('public.applications') IS NOT NULL AS kept")["kept"]


def test_significant_steps_are_in_the_audit_trail(desk):
    id = desk.external("interest_rates")
    actions = {row["action"] for row in fetch_all("SELECT action FROM audit_log WHERE action LIKE 'integrations.%%'")}
    assert {"integrations.connection_created", "integrations.connection_credentials_changed", "integrations.connection_tested", "integrations.change_proposed", "integrations.change_applied", "integrations.mapping_drafted",
        "integrations.sync_requested", "integrations.sync_finished", "integrations.record_matched", "integrations.version_approved"} <= actions
    ok(desk.maker.send(f"/integrations/connections/{id}/activation", {"active": False, "reason": "Outage"}))
    ok(desk.maker.send("/integrations/sources/interest_rates/suspension", {"suspended": True, "reason": "Wrong rates"}))
    assert {"integrations.connection_deactivated", "integrations.source_suspended"} <= {row["action"] for row in fetch_all("SELECT action FROM audit_log WHERE action LIKE 'integrations.%%'")}


def test_the_connection_service_never_puts_a_secret_in_what_it_describes():
    """Every key describe() gives, for a connection with every kind of secret set."""
    secrets = {name: "enc:v1:" + SECRET for name in connection_service.SECRET_NAMES if name != "headers"} | {"headers": {"X-Sig": "enc:v1:" + SECRET}}
    connection = Connection(key="x", name="X", adapter="rest_json", system_type="lms", environment="uat", base_url="https://x.example.com", auth_type="basic", auth_settings={"username": "los"},
        headers={}, limits={}, capabilities=[], secrets=secrets, status="draft", config_version=1, editors=[])
    assert SECRET not in json.dumps(connection_service.describe(connection, used=[]), default=str)


def test_what_a_case_keeps_is_shown_and_amended_only_to_staff_who_may_see_the_case(desk, blobs):  # noqa: F811
    """Object-level authorisation (Phase 2 §7): the configuration a case was filed under is as private as the case. The
    permission alone isn't enough; the case has to be one the person may open."""
    desk.external(*PRICES)
    answer = submit(amount=20000, tenure=12)
    assert answer.status_code == 200, answer.content
    case = answer.json()["id"]
    role = new_role(f"case_worker_{uuid.uuid4().hex[:6]}", ["cases.work"], scope="own")
    holder, colleague = Colleague(role, branch_id="lusaka"), Colleague(role, branch_id="lusaka")
    execute("UPDATE applications SET branch_id='lusaka', assigned_officer=%s WHERE id=%s", [holder.id, case])
    assert ok(holder.read(f"/applications/{case}/configuration"))["product"]["interestRate"] == 0.025

    # The same permission, the same branch, but not a case of theirs: as if it didn't exist.
    for answer in (colleague.read(f"/applications/{case}/configuration"), colleague.send(f"/applications/{case}/configuration/amendments", {"reason": "Asked for"})):
        assert refused(answer, 404, "not_found") == "Application not found."
    # Their own case, moved to another branch: the same.
    execute("UPDATE applications SET branch_id='ndola' WHERE id=%s", [case])
    for answer in (holder.read(f"/applications/{case}/configuration"), holder.send(f"/applications/{case}/configuration/amendments", {"reason": "Asked for"})):
        assert refused(answer, 404, "not_found") == "Application not found."
    assert not fetch_all("SELECT 1 FROM integration_changes WHERE kind='application.amendment'")
