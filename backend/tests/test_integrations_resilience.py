"""When the other system is down, slow, refuses us or answers in parts, and when what was retrieved grows old
(docs/integrations/OPERATIONS.md). What was approved before stays in use; nothing falls back to ours unless the
policy says so; applicants are never kept waiting on the other system.

The other system is tests/integration_case.py's Provider, and for SOAP a stub of this file's own. Neither follows any
vendor's specification."""
import datetime as dt
import time
import uuid
from decimal import Decimal

import pytest
from django.utils import timezone
from lxml import etree

from core.kv import kv
from integrations import sync
from integrations.categories import CATEGORIES
from integrations.models import Connection, Override, Record, RecordVersion, SyncRun, SyncState
from integrations.providers.http import Http, circuit
from staff.db import fetch_all
from ._integration_servers import HttpStub, Reply
from .buyout_case import blobs, submit  # noqa: F401
from .integration_case import FIELDS, PRICES, RECORD, SECRET, age, desk, ok, product, provider, refused  # noqa: F401

pytestmark = pytest.mark.django_db

LIMITS = {"maxAttempts": 1, "connectTimeoutMs": 1000, "readTimeoutMs": 2000, "backoffMs": 100, "requestsPerMinute": 600}


def published(desk, *categories, **changes):
    id = desk.connect(**changes)
    desk.publish(id, *categories)
    return id


def health(desk):
    return ok(desk.maker.read("/integrations/health"))


def category_in(report, key):
    return next(entry for entry in report["categories"] if entry["category"] == key)


def again(*ids):
    """As if the wait before the next attempt were over."""
    SyncRun.objects.filter(id__in=ids).update(next_attempt_at=timezone.now())


def tick():
    kv.delete(sync.TICK_KEY)  # a minute later
    return sync.tick()


# --- unavailable, slow, refusing -------------------------------------------------


def test_an_error_of_theirs_is_tried_again_later_each_time_after_longer(desk):
    id = published(desk, "loan_products")
    desk.provider.broken(Reply(500, json_body={"error": "down"}))
    made, waits = ok(desk.ask(id, "loan_products")), []
    for attempt in range(1, sync.MOST_ATTEMPTS + 1):
        before = timezone.now()
        outcome = sync.run(made["id"])
        run = SyncRun.objects.get(id=made["id"])
        assert (run.attempt, run.error_code) == (attempt, "provider_error")
        if attempt < sync.MOST_ATTEMPTS:
            assert outcome == "retrying" and sync.run(made["id"]) is None  # not due yet
            waits.append((run.next_attempt_at - before).total_seconds())
            again(run.id)
    assert outcome == "failed" and run.finished_at and run.next_attempt_at is None
    for wait, least in zip(waits, (60, 120, 240, 480), strict=True):
        assert least <= wait <= least * 1.2 + 2, waits
    assert not Record.objects.exists() and SyncState.objects.get(connection_id=id, category="loan_products").failures == 1


def test_within_one_attempt_a_connection_asks_again_after_a_pause(desk):
    id = published(desk, "loan_products", limits={**LIMITS, "maxAttempts": 3, "backoffMs": 200})
    desk.provider.broken(Reply(503), times=2)
    count = len(desk.provider.requests)
    assert desk.sync(id, "loan_products")["status"] == "succeeded"
    asked = desk.provider.requests[count:]
    assert len(asked) == 3 and asked[1]["at"] - asked[0]["at"] >= 0.2 and asked[2]["at"] - asked[1]["at"] >= 0.4
    assert circuit(Connection.objects.get(id=id)) == {"state": "closed", "failures": 0, "known": True}  # an answer clears the failures before it; Redis was read (D-28)


@pytest.mark.parametrize("slow", [Reply(json_body={"data": {"items": []}}, delay=2.5), Reply(json_body={"data": {"items": [product()] * 3}, "meta": {"total": 3}}, drip=0.03)], ids=["no answer", "an answer a byte at a time"])
def test_an_answer_that_takes_too_long_is_given_up_on_and_tried_later(desk, slow):
    """The read timeout is for each wait; an answer that keeps coming, slowly, is cut off after twice that in all."""
    id = published(desk, "loan_products", limits={**LIMITS, "readTimeoutMs": 1000})
    desk.provider.broken(slow)
    started = time.monotonic()
    run = desk.sync(id, "loan_products")
    assert (run["status"], run["errorCode"]) == ("retrying", "timeout") and time.monotonic() - started < 6
    assert not Record.objects.exists()


def test_refused_credentials_are_not_asked_again(desk):
    id = published(desk, "loan_products", limits={**LIMITS, "maxAttempts": 3})
    desk.provider.broken(Reply(401, json_body={"error": "expired", "echo": SECRET}))
    count = len(desk.provider.requests)
    run = desk.sync(id, "loan_products")
    assert (run["status"], run["errorCode"], run["attempt"]) == ("failed", "not_authorised", 1) and len(desk.provider.requests) == count + 1
    assert SECRET not in run["errorMessage"]


def test_a_connection_failing_again_and_again_is_left_alone_for_a_while(desk):
    id = published(desk, "loan_products", "interest_rates", limits={**LIMITS, "circuitFailures": 2, "circuitOpenSeconds": 60})
    desk.provider.broken(Reply(502))
    runs = [desk.sync(id, category)["id"] for category in ("loan_products", "interest_rates")]
    [linked] = health(desk)["connections"]
    assert (linked["circuit"], linked["recentFailures"], linked["state"]) == ("open", 2, "attention")
    count = len(desk.provider.requests)
    again(*runs)
    assert [sync.run(run) for run in runs] == ["retrying", "retrying"] and len(desk.provider.requests) == count  # not asked at all
    assert set(SyncRun.objects.values_list("error_code", flat=True)) == {"circuit_open"}
    desk.provider.mended()
    kv.delete(Http(Connection.objects.get(id=id))._keys()[1])  # the minute is over
    again(*runs)
    assert [sync.run(run) for run in runs] == ["succeeded", "succeeded"]
    [linked] = health(desk)["connections"]
    assert (linked["circuit"], linked["recentFailures"], linked["state"]) == ("closed", 0, "ok")


def test_applicants_are_served_from_what_is_kept_here_while_the_lms_is_down(desk, blobs):  # noqa: F811
    id = desk.external(*PRICES)
    desk.provider.broken(Reply(503))
    count = len(desk.provider.requests)
    assert desk.offered()["interestRate"] == 0.025
    answer = submit(amount=20000, tenure=12)
    assert answer.status_code == 200, answer.content
    assert ok(desk.maker.read(f"/applications/{answer.json()['id']}"))["product"]["interestRate"] == 0.025
    assert len(desk.provider.requests) == count  # nobody asked it anything
    assert desk.sync(id, "interest_rates")["status"] == "retrying"
    assert desk.offered()["interestRate"] == 0.025  # and its failure changed nothing


# --- the schedule ------------------------------------------------------------------


def test_a_run_whose_worker_stopped_is_started_again(desk):
    id = published(desk, "loan_products", "interest_rates")
    made, alive = ok(desk.ask(id, "loan_products")), ok(desk.ask(id, "interest_rates"))
    quiet_since = timezone.now() - sync.LEASE - dt.timedelta(minutes=1)
    SyncRun.objects.filter(id=made["id"]).update(status="running", lease=uuid.uuid4(), attempt=1, heartbeat_at=quiet_since, started_at=quiet_since)
    SyncRun.objects.filter(id=alive["id"]).update(status="running", lease=uuid.uuid4(), attempt=1, heartbeat_at=timezone.now(), started_at=timezone.now())
    assert tick()["recovered"] == 1
    assert sync.tick() is None  # a second beat within the minute does nothing
    run = SyncRun.objects.get(id=made["id"])
    assert (run.status, run.error_code, run.lease) == ("retrying", "interrupted", None) and SyncRun.objects.get(id=alive["id"]).status == "running"
    again(run.id)
    assert tick()["started"] == 1  # queued again for a worker
    assert sync.run(made["id"]) == "succeeded" and SyncRun.objects.get(id=made["id"]).attempt == 2


def test_the_schedule_starts_what_is_due_and_nothing_twice(desk):
    id = desk.external("loan_products", policy={"syncEveryMinutes": 60})
    kv.delete(sync.SCHEDULED_KEY)  # the scheduler has stopped since
    assert health(desk)["scheduler"]["state"] == "failing"  # a schedule, and nothing has run it
    assert tick()["started"] == 0  # attempted moments ago
    assert health(desk)["scheduler"]["state"] == "ok"
    SyncState.objects.filter(connection_id=id).update(last_attempt_at=timezone.now() - dt.timedelta(minutes=61))
    assert tick()["started"] == 1
    run = SyncRun.objects.get(trigger="schedule")
    assert (run.kind, run.requested_by_name) == ("incremental", "Schedule")  # a full one was done with this mapping today
    assert tick()["started"] == 0  # it is waiting for a worker: not asked for again
    assert sync.run(run.id) == "succeeded" and "updatedSince=" in desk.provider.paths()[-1]


def test_an_override_ends_when_it_expires(desk):
    desk.external(*PRICES)
    record = desk.record("interest_rates")
    desk.agree(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"ownership": "local_override"}, "reason": "We may set our own"}, method="put"))
    until = (timezone.now() + dt.timedelta(days=30)).isoformat()
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", {"field": "interestRate", "value": "0.02", "reason": "Staff rate for a month", "expiresAt": until}))
    assert desk.offered()["interestRate"] == 0.02
    Override.objects.filter(record=record).update(expires_at=timezone.now() - dt.timedelta(seconds=1))
    assert tick()["expired"] == 1
    assert desk.offered()["interestRate"] == 0.025 and Override.objects.get(record=record).status == "ended"
    assert tick()["expired"] == 0


def test_what_is_too_old_stops_people_are_told_once_and_it_comes_back_when_confirmed(desk):
    id = desk.external(*PRICES)
    age("interest_rates", 2000)  # the policy allows 1,440 minutes
    assert desk.offered() is None
    report = health(desk)
    entry = category_in(report, "interest_rates")
    assert (report["status"], entry["state"], entry["staleRecords"]) == ("failing", "failing", 1) and "personal" in {product["id"] for product in report["productsNotOffered"]}
    tick()
    tick()
    told = [row["user_id"] for row in fetch_all("SELECT user_id FROM notifications WHERE title=%s", [f"{CATEGORIES['interest_rates'].label} are too old to rely on"])]
    assert {desk.maker.id, desk.checker.id} <= {str(user) for user in told} and len(told) == len(set(told))
    assert desk.sync(id, "interest_rates")["status"] == "succeeded"
    assert desk.offered()["interestRate"] == 0.025 and category_in(health(desk), "interest_rates")["staleRecords"] == 0


def test_an_answer_with_part_of_the_list_changes_nothing(desk):
    """It says there are three and sends two: what is missing could be anything, so nothing is taken."""
    id = desk.external("loan_products")
    desk.provider.lists["products"].append(product("102", "PL02"))
    desk.provider.total = 3
    run = desk.sync(id, "loan_products")
    assert run["status"] in ("failed", "retrying") and run["errorCode"] and not Record.objects.filter(external_id="102").exists()
    assert desk.record("loan_products").status == "active" and desk.offered()


# --- SOAP ------------------------------------------------------------------------------

NAMESPACE = "urn:unit:products"
SOAP = {"path": "/soap/products", "operation": "GetProducts", "namespace": NAMESPACE, "action": f"{NAMESPACE}/GetProducts", "records": "GetProductsResponse.products.product", "parameters": {"channel": "LOS"}}


def envelope(inside):
    return (f'<?xml version="1.0" encoding="utf-8"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body>'
            f'<p:GetProductsResponse xmlns:p="{NAMESPACE}">{inside}</p:GetProductsResponse></soap:Body></soap:Envelope>')


def item(id, code, rate):
    return f"<p:product><p:id>{id}</p:id><p:code>{code}</p:code><p:title>Salary Advance</p:title><p:state>ACTIVE</p:state><p:rev>1</p:rev><p:pricing><p:rate>{rate}</p:rate></p:pricing></p:product>"


class SoapSystem(HttpStub):
    """A system that answers one operation, GetProducts, and its address with ?wsdl."""

    def __init__(self):
        super().__init__(self.reply)
        self.answer = envelope(f"<p:products>{item('101', 'PL01', '2.5')}{item('102', 'PL02', '3.25')}</p:products>")

    def reply(self, request):
        if request["method"] == "GET":
            return Reply(body="<definitions/>", content_type="text/xml")
        return Reply(body=self.answer, content_type="text/xml; charset=utf-8")


@pytest.fixture
def soap():
    with SoapSystem() as running:
        yield running


def test_rates_from_a_soap_operation(desk, soap):
    id = desk.connect("core", adapter="soap_xml", systemType="core_banking", baseUrl=soap.url, testPath="/?wsdl")
    desk.publish(id, "interest_rates", request=SOAP, record=RECORD, fields=FIELDS["interest_rates"])
    run = desk.sync(id, "interest_rates")
    assert run["status"] == "succeeded" and run["counts"]["received"] == 2
    asked = soap.requests[-1]
    assert (asked["method"], asked["path"], asked["headers"]["soapaction"], asked["headers"]["authorization"]) == ("POST", "/soap/products", f'"{NAMESPACE}/GetProducts"', f"Bearer {SECRET}")
    body = etree.fromstring(asked["body"])
    operation = body[0][0]
    assert (etree.QName(operation).namespace, etree.QName(operation).localname, operation[0].text) == (NAMESPACE, "GetProducts", "LOS") and b"<!DOCTYPE" not in asked["body"]
    rates = {version.record.external_id: Decimal(str(version.values["interestRate"])) for version in RecordVersion.objects.select_related("record")}
    assert rates == {"101": Decimal("0.025"), "102": Decimal("0.0325")}


def test_a_soap_fault_changes_nothing_and_isnt_repeated(desk, soap):
    id = desk.connect("core", adapter="soap_xml", systemType="core_banking", baseUrl=soap.url, testPath="/?wsdl")
    desk.publish(id, "interest_rates", request=SOAP, record=RECORD, fields=FIELDS["interest_rates"])
    soap.answer = ('<?xml version="1.0"?><soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><soap:Fault><faultcode>soap:Server</faultcode>'
                   f"<faultstring>Bad token {SECRET}</faultstring></soap:Fault></soap:Body></soap:Envelope>")
    run = desk.sync(id, "interest_rates")
    assert (run["status"], run["errorCode"]) == ("failed", "provider_fault") and SECRET not in run["errorMessage"] and not Record.objects.exists()
    refused(desk.maker.send(f"/integrations/connections/{id}/mappings/interest_rates", desk.mapping("interest_rates", request={**SOAP, "operation": "UpdateProducts"}), method="put"), 400, "invalid_input")
