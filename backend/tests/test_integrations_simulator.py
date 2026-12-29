"""The whole life of configuration from another system, against the simulated one (tests/provider_simulator.py,
docs/integrations/SIMULATOR.md): signing in, every category over REST, a catalogue over SOAP, paging, changes only,
one record, a change of price, a product discontinued, and each way the other system can go wrong.

The simulated system is nobody's product. Passing here shows that the LOS does its part, not that any real system
would work (PROVIDER-ONBOARDING.md)."""
import datetime as dt
from urllib.parse import parse_qs, urlsplit

import pytest
from django.utils import timezone
from lxml import etree

from integrations.categories import CATEGORIES
from integrations.models import Record, RecordVersion, SyncRun
from integrations import sync
from .integration_case import PRICES, SECRET, desk, ok, provider  # noqa: F401
from .provider_simulator import FAULTS, NAMESPACE, SOAP_PATH, Simulator, rest_mapping, soap_mapping


@pytest.fixture
def simulator():
    with Simulator(products=25) as running:
        running.require_bearer(SECRET)
        yield running


def connect(desk, system, key="sim", **changes):
    return desk.connect(key, baseUrl=system.url, testPath="/sim/v1/ping", **changes)


def publish(desk, connection, category, mapping):
    place = f"/integrations/connections/{connection}/mappings/{category}"
    ok(desk.maker.send(place, mapping, method="put"))
    desk.agree(desk.maker.send(f"{place}/publication", {"reason": "Tried against the simulated system"}))


def asked(system, path):
    """The query of each request made for a list, in order."""
    return [{key: values[0] for key, values in parse_qs(urlsplit(request["path"]).query).items()} for request in system.requests if urlsplit(request["path"]).path == path]


def soap_asked(system):
    found = []
    for request in system.requests:
        if request["method"] == "POST" and urlsplit(request["path"]).path == SOAP_PATH:
            operation = etree.fromstring(request["body"])[0][0]
            found.append((etree.QName(operation).localname, {etree.QName(child).localname: child.text for child in operation}))
    return found


def test_signing_in_is_refused_with_the_wrong_credentials_and_works_with_the_right_ones(desk, simulator):  # noqa: F811
    id = desk.create("sim", credentials={"token": "not-the-token"}, baseUrl=simulator.url, testPath="/sim/v1/ping")
    tried = ok(desk.maker.send(f"/integrations/connections/{id}/test"))
    assert (tried["ok"], tried["code"]) == (False, "not_authorised")
    ok(desk.maker.send(f"/integrations/connections/{id}/credentials", {"token": SECRET}, method="put"))
    assert ok(desk.maker.send(f"/integrations/connections/{id}/test"))["ok"]

    # OAuth 2.0: a token from its sign-in address, then that token everywhere.
    simulator.require_oauth("los", SECRET)
    oauth = desk.create("sim-oauth", credentials={"clientSecret": "not-the-secret"}, baseUrl=simulator.url, testPath="/sim/v1/ping", authType="oauth2_client_credentials",
        authSettings={"tokenUrl": simulator.url + "/sim/oauth/token", "clientId": "los"})
    assert ok(desk.maker.send(f"/integrations/connections/{oauth}/test"))["code"] == "not_authorised"
    ok(desk.maker.send(f"/integrations/connections/{oauth}/credentials", {"clientSecret": SECRET}, method="put"))
    assert ok(desk.maker.send(f"/integrations/connections/{oauth}/test"))["ok"] and simulator.requests[-1]["headers"]["authorization"] == "Bearer sim-token-1"


def test_every_category_comes_over_rest_page_by_page(desk, simulator):  # noqa: F811
    connection = connect(desk, simulator)
    for category in CATEGORIES:
        publish(desk, connection, category, rest_mapping(category))
        run = desk.sync(connection, category)
        expected = len(simulator.lists[rest_mapping(category)["request"]["path"].rsplit("/", 1)[1]])
        assert (run["status"], run["counts"]["received"], run["counts"]["invalid"]) == ("succeeded", expected, 0), (category, run)
    pages = asked(simulator, "/sim/v1/products")
    assert [query["page"] for query in pages[:3]] == ["1", "2", "3"] and {query["size"] for query in pages} == {"10"}  # 25 products, 10 a page
    assert Record.objects.filter(connection_id=connection, category="interest_rates").count() == 25


def set_aside_all_but(desk, connection, external_id):
    """What an administrator does with the products the LOS doesn't offer: each is set aside, with a reason."""
    for record in Record.objects.filter(connection_id=connection, internal_key__isnull=True, ignored=False).exclude(external_id=external_id):
        ok(desk.maker.send(f"/integrations/records/{record.id}/match", {"ignored": True, "reason": "Not a product this LOS offers"}))


def test_a_catalogue_through_its_life_over_rest(desk, simulator):  # noqa: F811
    simulator.lists["products"] = simulator.lists["products"][:12]  # two pages of ten
    connection = connect(desk, simulator)
    for category in PRICES:
        publish(desk, connection, category, rest_mapping(category))
        assert desk.sync(connection, category)["counts"]["received"] == 12
    ok(desk.match("loan_products", internalKey="personal"))
    set_aside_all_but(desk, connection, "101")
    desk.approve()
    desk.agree(desk.switch(connection, *PRICES))
    assert desk.offered()["interestRate"] == 0.025 and desk.offered()["name"] == "Salary Advance"

    # The price changes: only what changed is asked for, it waits for a second person, then it is offered.
    simulator.change("products", "101", pricing={"rate": "2.75"})
    run = desk.sync(connection, "interest_rates", "incremental")
    assert (run["status"], run["counts"]["received"]) == ("succeeded", 1) and "updatedSince" in asked(simulator, "/sim/v1/products")[-1]
    assert desk.offered()["interestRate"] == 0.025
    desk.approve("interest_rates")
    assert desk.offered()["interestRate"] == 0.0275

    # One record on its own.
    simulator.change("products", "101", limits={"min": "2,000", "max": "60,000.00"})
    run = desk.sync(connection, "amount_limits", "single", externalId="101")
    assert (run["status"], run["counts"]["received"]) == ("succeeded", 1) and simulator.requests[-1]["path"].startswith("/sim/v1/products/101")
    desk.approve("amount_limits")
    assert (desk.offered()["minAmount"], desk.offered()["maxAmount"]) == (2000, 60000)

    # Discontinued: it stops being offered at once, without waiting for anybody.
    simulator.discontinue("products", "101")
    run = desk.sync(connection, "loan_products", "incremental")
    assert run["counts"]["discontinued"] == 1 and desk.offered() is None


def test_a_catalogue_over_soap(desk, simulator):  # noqa: F811
    connection = desk.connect("sim-soap", adapter="soap_xml", systemType="core_banking", baseUrl=simulator.url, testPath=f"{SOAP_PATH}?wsdl")
    for category in ("interest_rates", "amount_limits", "fees"):
        publish(desk, connection, category, soap_mapping(category))
        run = desk.sync(connection, category)
        assert (run["status"], run["counts"]["received"], run["counts"]["invalid"]) == ("succeeded", 25, 0), (category, run)
    calls = soap_asked(simulator)
    assert [(name, given["page"], given["size"]) for name, given in calls[:3]] == [("GetProducts", "1", "10"), ("GetProducts", "2", "10"), ("GetProducts", "3", "10")]
    assert simulator.requests[-1]["headers"]["soapaction"] == f'"{NAMESPACE}/GetProducts"'
    values = {version.record.category: version.values for version in RecordVersion.objects.select_related("record").filter(record__external_id="101", record__connection_id=connection)}
    assert (float(values["interest_rates"]["interestRate"]), float(values["amount_limits"]["minAmount"]), float(values["fees"]["facilityFee"])) == (0.025, 1000, 0.03)

    simulator.change("products", "101", pricing={"rate": "3.1"})
    run = desk.sync(connection, "interest_rates", "incremental")
    assert (run["status"], run["counts"]["received"]) == ("succeeded", 1) and soap_asked(simulator)[-1][1].get("updatedSince")
    run = desk.sync(connection, "interest_rates", "single", externalId="102")
    assert (run["status"], run["counts"]["received"]) == ("succeeded", 1) and soap_asked(simulator)[-1] == ("GetProduct", {"id": "102"})


EXPECTED = {
    "unauthorised": ("failed", "not_authorised"),       # credentials refused: trying again won't help
    "unavailable": ("retrying", "provider_error"),      # 503
    "rate_limited": ("retrying", "provider_busy"),      # 429, with Retry-After
    "timeout": ("retrying", "timeout"),                 # slower than the connection's read timeout
    "slow": ("succeeded", None),                        # slow but within it
    "malformed": ("failed", "unexpected_answer"),       # JSON cut off
    "unexpected_format": ("failed", "unexpected_answer"),  # a maintenance page where JSON was expected
    "partial": ("retrying", "incomplete_answer"),       # it says there are more than it sends
    "duplicates": ("partial", "some_invalid"),          # the same identifier twice in one answer
}


@pytest.mark.parametrize("how", FAULTS)
def test_what_goes_wrong_changes_nothing_in_force_and_is_handled_as_designed(desk, simulator, how):  # noqa: F811
    connection = connect(desk, simulator)
    publish(desk, connection, "interest_rates", rest_mapping("interest_rates"))
    assert desk.sync(connection, "interest_rates")["status"] == "succeeded"
    ok(desk.match("interest_rates", internalKey="personal"))
    desk.approve("interest_rates")
    approved = set(RecordVersion.objects.filter(status="approved").values_list("id", flat=True))
    assert approved  # product 101's rate, matched and approved
    pending = set(RecordVersion.objects.filter(status="pending").values_list("id", flat=True))  # the 24 products nobody matched
    simulator.change("products", "101", pricing={"rate": "4.5"})

    def new_rate_filed():
        return any(float(version.values["interestRate"]) == 0.045 for version in RecordVersion.objects.filter(record__external_id="101", record__connection_id=connection))

    simulator.fail(how, from_page=2 if how == "unavailable" else 1, seconds=3.0 if how == "timeout" else None)  # 503 midway through the list
    made = ok(desk.ask(connection, "interest_rates"))["id"]
    sync.run(made)
    run = SyncRun.objects.get(id=made)
    assert (run.status, run.error_code) == EXPECTED[how], (how, run.status, run.error_code, run.error_message)
    assert set(RecordVersion.objects.filter(status="approved").values_list("id", flat=True)) == approved  # nothing in force moved
    if how == "slow":
        assert new_rate_filed()
    elif how == "duplicates":
        assert not new_rate_filed()  # the record named twice isn't used; the others are
    else:
        assert not new_rate_filed() and set(RecordVersion.objects.filter(status="pending").values_list("id", flat=True)) == pending  # a failed run files nothing
    if how == "rate_limited":
        assert run.next_attempt_at >= timezone.now() + dt.timedelta(seconds=29)  # its Retry-After is respected

    # Once it works again, the same run (if it is to be tried again) or a new one takes the change.
    simulator.mend()
    if run.status == "retrying":
        SyncRun.objects.filter(id=made).update(next_attempt_at=timezone.now())
        sync.run(made)
    elif run.status != "succeeded":
        made = ok(desk.ask(connection, "interest_rates"))["id"]
        sync.run(made)
    assert SyncRun.objects.get(id=made).status == "succeeded" and new_rate_filed()
    assert RecordVersion.objects.filter(record__external_id="101", record__connection_id=connection, status="pending").count() == 1
