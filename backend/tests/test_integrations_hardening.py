"""What the acceptance audit asked to be shown beyond the scenarios (docs/integrations/TRACEABILITY.md): one reading of
the configuration per operation, nothing written that was decided, the rest of the backend never passing over what
another system is the source of, an application filed by anything else noticed, and the edges of governance,
networking, failure and reading only. The other system is tests/integration_case.py's Provider."""
import base64
import datetime as dt
import ipaddress
import pathlib
import socket
import ssl
import subprocess
import tempfile
import uuid
from collections import Counter
from urllib.parse import urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from django.db import IntegrityError, OperationalError, connection as database, transaction
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from applications import matching
from applications.products import build_collateral_catalog, build_products
from core.json import dumps
from core.kv import kv
from core.settings_store import get_setting
from integrations import effective, sync
from integrations.models import ApplicationConfiguration, Change, Conflict, Connection, Governance, Mapping, Override, Record, RecordVersion, Snapshot, Source, SyncRun
from integrations.providers import base, transactions
from integrations.providers.base import ProviderError
from integrations.providers.http import Http, check_address, resolve
from integrations.providers.soap_xml import as_value, parse
from integrations.routes import ROUTES
from staff.db import fetch_all
from ._integration_servers import Reply
from .buyout_case import Office, blobs, submit  # noqa: F401
from .integration_case import PRICES, SECRET, Colleague, Provider, desk, key, ok, provider, refused, text_of, versions_of  # noqa: F401
from .test_buyout_security import quiet  # noqa: F401
from .test_db_schema import psycopg, recreate, run_django_migrate, server, url_for  # noqa: F401
from .test_draft_concurrency import together

pytestmark = pytest.mark.django_db


def filed(amount=20000, tenure=12):
    answer = submit(amount=amount, tenure=tenure)
    assert answer.status_code == 200, answer.content
    return answer.json()["id"]


def kept(desk, case):
    return ok(desk.maker.read(f"/applications/{case}/configuration"))


def rejected_by(rule, attempt):
    with pytest.raises(IntegrityError) as caught, transaction.atomic():
        attempt()
    assert caught.value.__cause__.diag.constraint_name == rule


# --- what was decided stays decided, however it is asked ------------------------------


def test_what_was_decided_cant_be_changed_through_the_orm_either(desk, blobs):  # noqa: F811
    desk.external(*PRICES)
    case = filed()
    row = ApplicationConfiguration.objects.get(application_id=case)
    snapshot, approved = row.snapshot, RecordVersion.objects.filter(status="approved").first()
    snapshot.content, approved.values = {}, {}
    for attempt in (lambda: Snapshot.objects.filter(id=snapshot.id).update(content={}), snapshot.save, lambda: Snapshot.objects.bulk_update([snapshot], ["content"]),
                    lambda: RecordVersion.objects.filter(id=approved.id).update(values={}), approved.save, lambda: RecordVersion.objects.filter(id=approved.id).update(status="rejected"),
                    lambda: RecordVersion.objects.filter(id=approved.id).delete()):
        rejected_by("los_configuration_fixed", attempt)
    for attempt in (lambda: ApplicationConfiguration.objects.filter(id=row.id).update(pinned=False), lambda: ApplicationConfiguration.objects.filter(id=row.id).delete()):
        rejected_by("los_added_only", attempt)
    assert kept(desk, case)["product"]["interestRate"] == 0.025


def test_taking_the_tables_out_is_refused_while_it_would_change_what_is_in_use(server):
    """Reversing the migrations, on a database of its own: never while a category names the fields an override may
    replace (that would widen it to every field), nor while an application keeps the configuration it was made under."""
    name = "los_schema_kept"
    recreate(server, name)
    try:
        run_django_migrate(name)
        with psycopg.connect(url_for(name), autocommit=True) as conn:
            conn.execute("""INSERT INTO configuration_sources (category, overridable_fields) VALUES ('interest_rates', '["interestRate"]')""")
            application = conn.execute("""INSERT INTO applications (reference, submission_key, loan_type, applicant_email, applicant_name, amount, tenure, total_repayable, monthly_instalment, data)
                VALUES ('LOS-KEPT-1', 'kept-1', 'personal', 'kept@example.com', 'Kept', 1000, 6, 1100, 183.34, '{}') RETURNING id""").fetchone()[0]
            snapshot = conn.execute("INSERT INTO configuration_snapshots (checksum, content) VALUES ('kept', '{}') RETURNING id").fetchone()[0]
            conn.execute("INSERT INTO application_configurations (application_id, number, snapshot_id, reason, pinned) VALUES (%s, 1, %s, 'submitted', true)", [application, snapshot])
        with pytest.raises(subprocess.CalledProcessError) as raised:
            run_django_migrate(name, "integrations", "zero")
        assert "replace only the fields they name" in raised.value.stderr
        with psycopg.connect(url_for(name), autocommit=True) as conn:
            assert conn.execute("SELECT overridable_fields FROM configuration_sources").fetchone()[0] == ["interestRate"]
            conn.execute("UPDATE configuration_sources SET overridable_fields = NULL")
        with pytest.raises(subprocess.CalledProcessError) as raised:  # 0002 goes now, and 0001 refuses
            run_django_migrate(name, "integrations", "zero")
        assert "keep the configuration they were made under" in raised.value.stderr
        with psycopg.connect(url_for(name), autocommit=True) as conn:
            assert conn.execute("SELECT count(*) FROM application_configurations").fetchone()[0] == 1
    finally:
        server.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


# --- one reading for one operation -------------------------------------------------------


def test_one_request_reads_the_configuration_once_however_many_modules_ask(desk, blobs, monkeypatch):  # noqa: F811
    desk.external(*PRICES)
    desk.agree(desk.maker.send("/integrations/governance", {"policy": {"applications": {"submitted": "follow_until_approval", "internalConfiguration": "follow"}}, "reason": "Cases follow today's until approved"}, method="put"))
    case = filed()
    assert kept(desk, case)["followsToday"]  # undecided, so it follows today's configuration
    asked, built, real_today, real_init = [], [], effective.today, effective.Configuration.__init__

    def counted_init(self, sources=None, *, at=None):
        if sources is None and at is None:
            built.append(1)
        real_init(self, sources, at=at)
    monkeypatch.setattr(effective, "today", lambda: (asked.append(1), real_today())[1])
    monkeypatch.setattr(effective.Configuration, "__init__", counted_init)
    ok(desk.maker.read(f"/applications/{case}/obligations"))
    assert len(asked) >= 2 and len(built) == 1, (len(asked), len(built))


def test_a_version_approved_meanwhile_isnt_seen_by_an_operation_under_way(desk):
    id = desk.external(*PRICES)
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    with effective.one_reading():
        first = effective.configuration_for().product("personal")["interestRate"]
        desk.approve("interest_rates")  # somebody else, in a request of their own
        assert first == effective.today().product("personal")["interestRate"] == effective.products_in_force()[0]["interestRate"] == 0.025
    assert effective.today().product("personal")["interestRate"] == 0.03  # the next operation sees it


# --- nothing passes over what another system says ------------------------------------------


def test_a_draft_is_valued_with_the_haircuts_in_force_once_one_comes_from_another_system(desk):
    data = {"collateral": {"items": [{"type": "motor_vehicle", "description": "Toyota Hilux", "value": 100000}]}}
    built_in = next(entry for entry in build_collateral_catalog()["types"] if entry["key"] == "motor_vehicle")
    assert effective.today().valuing_drafts() is None  # every collateral rule ours: valued as before, and as Node values it
    before = matching.eligibility_facts("personal", data, [], effective.today().valuing_drafts())["collateral_lending_value"]
    assert before == pytest.approx(100000 * (1 - built_in["haircut"]) * built_in["ltv"])
    desk.external("haircuts", "ltv_ratios")
    after = matching.eligibility_facts("personal", data, [], effective.today().valuing_drafts())["collateral_lending_value"]
    assert after == pytest.approx(100000 * 0.7 * 0.6)  # the LMS's 30% haircut and 60% LTV, as submission will use


def test_settings_refuses_only_what_another_system_is_the_source_of(desk):
    desk.external("haircuts")
    catalog = build_collateral_catalog(get_setting("collateral"))
    changed = lambda **values: {**catalog, "types": [{**entry, **values} if entry["key"] == "motor_vehicle" else entry for entry in catalog["types"]]}  # noqa: E731
    answer = desk.maker.send("/settings/collateral", changed(haircut=0.1), method="put")
    assert refused(answer, 400, "externally_owned") and (answer.json()["category"], answer.json()["field"]) == ("haircuts", "haircut")
    ok(desk.maker.send("/settings/collateral", changed(haircut=0.3, label="Motor vehicle or truck"), method="put"))  # the figure in force, and a name that is ours
    personal = next(entry for entry in build_products(get_setting("products")) if entry["id"] == "personal")
    ok(desk.maker.send("/settings/products", {"personal": {**personal, "interestRate": 0.031}}, method="put"))  # rates are still the LOS's own
    ok(desk.maker.send("/settings/offers", get_setting("offers"), method="put"))  # and every other setting is untouched by this


# --- something else filing applications --------------------------------------------------------


def test_an_application_filed_outside_this_backend_is_noticed(desk, blobs):  # noqa: F811
    office = Office()
    office.own_loan("before@unit.test", status="submitted", lms_reference=None)  # before any switch: not counted
    assert ok(desk.maker.read("/integrations/health"))["unrecordedApplications"] == {"count": 0, "firstReference": None, "state": "ok", "problems": []}
    desk.external(*PRICES)
    filed()  # this backend keeps its configuration
    office.own_loan("sample@unit.test", status="submitted", lms_reference=None, data=dumps({"__demo": True}))  # a sample case: not counted
    # As the previous backend would file it. A test is one transaction, so the database's clock says when that began.
    outside = office.own_loan("outside@unit.test", status="submitted", lms_reference=None, created_at=timezone.now())
    health = ok(desk.maker.read("/integrations/health"))
    assert (health["status"], health["unrecordedApplications"]["count"], health["unrecordedApplications"]["firstReference"]) == ("failing", 1, outside["reference"])
    sync.tick()
    told = fetch_all("SELECT user_id FROM notifications WHERE title = 'Applications were filed outside this backend'")
    assert {str(entry["user_id"]) for entry in told} >= {desk.maker.id, desk.checker.id} and len(told) == len({entry["user_id"] for entry in told})


# --- governance at its edges ----------------------------------------------------------------------


def test_only_the_version_that_was_reviewed_can_be_approved(desk):
    id = desk.external("interest_rates")
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    reviewed = RecordVersion.objects.get(status="pending")
    desk.provider.lists["products"][0].update(pricing={"rate": "9"}, rev=3)
    desk.sync(id, "interest_rates")  # a newer one replaces it before anybody decides
    answer = desk.checker.send("/integrations/versions/decisions", {"versionIds": [str(reviewed.id)], "decision": "approve", "note": "The 3% I read"})
    assert answer.status_code == 409 and versions_of("interest_rates") == [(1, "approved"), (2, "replaced"), (3, "pending")] and desk.offered()["interestRate"] == 0.025


def test_what_was_rejected_cant_be_approved_afterwards(desk):
    id = desk.external("interest_rates")
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    [version] = desk.pending("interest_rates")
    ok(desk.checker.send("/integrations/versions/decisions", {"versionIds": [version["id"]], "decision": "reject", "note": "Not what was agreed"}))
    for who in (desk.checker, Colleague("admin")):
        refused(who.send("/integrations/versions/decisions", {"versionIds": [version["id"]], "decision": "approve", "note": "After all"}), 409, "stale")
    assert versions_of("interest_rates") == [(1, "approved"), (2, "rejected")] and desk.offered()["interestRate"] == 0.025
    # A change of source, a connection put into service, anything proposed: once rejected, it is over.
    other = desk.create("lms-two")
    tested = ok(desk.maker.send(f"/integrations/connections/{other}/test"))
    assert tested["ok"]
    proposal = ok(desk.maker.send(f"/integrations/connections/{other}/activation", {"active": True, "reason": "Tested"}))
    assert ok(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "reject", "note": "Not yet"}))["status"] == "rejected"
    for who in (desk.checker, Colleague("admin")):
        refused(who.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "After all"}), 409, "stale")
    assert ok(desk.maker.read(f"/integrations/connections/{other}"))["status"] == "draft"


def test_two_changes_to_one_category_cant_wait_at_once(desk):
    with Provider() as other:
        first = desk.connect("lms")
        second = desk.connect("lms2", baseUrl=other.url)
        desk.ready(first, "interest_rates")
        desk.ready(second, "interest_rates")
        ok(desk.switch(first, "interest_rates"))
        refused(desk.switch(second, "interest_rates"), 409, "change_pending")


def test_automatic_activation_is_itself_a_change_somebody_else_approves(desk):
    id = desk.external("interest_rates")
    proposal = ok(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"activation": "automatic"}, "reason": "Their rates are authoritative"}, method="put"))
    assert proposal["waiting"] and Source.objects.get(category="interest_rates").activation == "approval_required"
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    assert versions_of("interest_rates")[-1] == (2, "pending")  # not yet: the policy isn't in force
    assert ok(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Agreed with risk"}))["status"] == "applied"
    desk.provider.lists["products"][0].update(pricing={"rate": "3.5"}, rev=3)
    desk.sync(id, "interest_rates")
    assert versions_of("interest_rates")[-1] == (3, "approved") and desk.offered()["interestRate"] == 0.035  # now the policy says so


def test_an_override_replaces_only_the_fields_the_policy_names(desk):
    desk.external(*PRICES)
    record = desk.record("interest_rates")
    policy = lambda value: desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": value, "reason": "Which of theirs ours may replace"}, method="put")  # noqa: E731
    refused(policy({"ownership": "local_override", "overridableFields": ["minAmount"]}), 400, "invalid_input")  # a field, but of amounts
    refused(policy({"ownership": "local_override", "overridableFields": []}), 400, "invalid_input")  # none is external_read_only
    refused(policy({"ownership": "local_override", "overridableFields": ["interestType", "interestType"]}), 400, "invalid_input")
    desk.agree(policy({"ownership": "local_override", "overridableFields": ["interestType"]}))
    assert ok(desk.maker.read("/integrations/sources/interest_rates"))["policy"]["overridableFields"] == ["interestType"]
    rate = {"field": "interestRate", "value": "0.02", "reason": "Staff rate"}
    refused(desk.maker.send(f"/integrations/records/{record.id}/overrides", rate), 409, "not_overridable")
    # Any field again. Then a narrower list is proposed while nothing stands in its way, and an override of a field
    # it leaves out is approved before it is: deciding it is refused, and the override stays.
    desk.agree(policy({"overridableFields": None}))
    narrower = ok(policy({"overridableFields": ["interestType"]}))
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", rate))
    refused(desk.checker.send(f"/integrations/changes/{narrower['change']['id']}/decision", {"decision": "approve", "note": "Agreed"}), 409, "overrides_active")
    assert Source.objects.get(category="interest_rates").overridable_fields is None and desk.offered()["interestRate"] == 0.02
    ok(desk.checker.send(f"/integrations/changes/{narrower['change']['id']}/decision", {"decision": "reject", "note": "The staff rate stays"}))
    refused(policy({"overridableFields": ["interestType"]}), 409, "overrides_active")  # and proposing it now is refused at once


# --- where a connection may lead ---------------------------------------------------------------------


@pytest.mark.parametrize("host", ["2130706433", "0x7f000001", "017700000001", "127.1", "0177.0.0.1", "::ffff:7f00:1", "0:0:0:0:0:ffff:127.0.0.1", "localhost", "%31%32%37.0.0.1"])
def test_an_address_written_another_way_still_leads_nowhere_private(settings, host):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = []
    with pytest.raises(ProviderError) as caught:
        resolve(host, 443)
    assert caught.value.code in ("address_not_allowed", "host_not_found")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "gopher://lms.example.com/", "ftp://lms.example.com/", "data:text/plain,hi", "javascript:alert(1)", "https://user:secret@lms.example.com/",
    "https://lms.example.com/a/../b", "https://lms.example.com/api?key=1", "https://lms.example.com/#x", "https://lms.example.com\\@10.0.0.1/", "http://lms.example.com/"])
def test_an_address_that_isnt_plain_https_isnt_saved(settings, url):
    settings.LOS_INTEGRATION_PRIVATE_HOSTS = []
    with pytest.raises(ValueError):
        check_address(url)


def test_a_proxy_in_the_environment_isnt_used(desk, monkeypatch):
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    id = desk.create()
    assert ok(desk.maker.send(f"/integrations/connections/{id}/test"))["ok"] and len(desk.provider.requests) == 1  # straight to the system


def test_a_name_is_looked_up_once_and_the_connection_goes_where_it_was_checked(desk, settings, monkeypatch):
    """DNS rebinding: a name whose second answer would lead elsewhere is never asked twice. Shown with a host the
    deployment lists, since its first answer must be reachable from this machine."""
    port, real_lookup, real_connect, asked, reached = urlsplit(desk.provider.url).port, socket.getaddrinfo, socket.create_connection, [], []

    def lookup(host, *args, **kwargs):
        if host != "lms.internal.test":
            return real_lookup(host, *args, **kwargs)
        asked.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1" if len(asked) == 1 else "10.255.255.1", port))]

    def connect(address, *args, **kwargs):
        if address[1] == port:
            reached.append(address[0])
        return real_connect(address, *args, **kwargs)

    settings.LOS_INTEGRATION_PRIVATE_HOSTS = ["lms.internal.test"]
    id = desk.create(baseUrl=f"http://lms.internal.test:{port}")
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    monkeypatch.setattr(socket, "create_connection", connect)
    assert ok(desk.maker.send(f"/integrations/connections/{id}/test"))["ok"]
    assert (asked, reached) == (["lms.internal.test"], ["127.0.0.1"]) and desk.provider.requests[-1]["path"] == "/v1/ping"


def test_certificates_are_checked_as_strictly_as_the_platform_does(desk):
    context = Http(Connection.objects.get(id=desk.create())).context()
    assert (context.verify_mode, context.check_hostname, context.minimum_version) == (ssl.CERT_REQUIRED, True, ssl.TLSVersion.TLSv1_2)


class Authority:
    """A certificate authority of a test's own, with what it issued: a server's certificate for one address, and ours."""

    def __init__(self, address="127.0.0.1"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Test authority {uuid.uuid4().hex[:8]}")])
        self.certificate = self.issue(self.name, self.key, authority=True)
        self.server_key, self.client_key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
        self.server = self.issue(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, address)]), self.server_key, use=ExtendedKeyUsageOID.SERVER_AUTH, address=address)
        self.client = self.issue(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "the-los")]), self.client_key, use=ExtendedKeyUsageOID.CLIENT_AUTH)

    def issue(self, subject, key, *, authority=False, use=None, address=None):
        now = timezone.now()
        built = (x509.CertificateBuilder().subject_name(subject).issuer_name(self.name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - dt.timedelta(minutes=5)).not_valid_after(now + dt.timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=authority, path_length=None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.KeyUsage(digital_signature=not authority, key_cert_sign=authority, crl_sign=authority, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, encipher_only=False, decipher_only=False), critical=True))
        if not authority:
            built = built.add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(self.key.public_key()), critical=False).add_extension(x509.ExtendedKeyUsage([use]), critical=False)
        if address:
            built = built.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(address))]), critical=False)
        return built.sign(self.key, hashes.SHA256())

    @staticmethod
    def pem(item):
        if isinstance(item, x509.Certificate):
            return item.public_bytes(serialization.Encoding.PEM).decode()
        return item.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()

    def serving(self, folder):
        """The stand-in system behind TLS, asking for a certificate this authority issued."""
        chain = folder / f"server-{uuid.uuid4().hex}.pem"
        chain.write_text(self.pem(self.server) + self.pem(self.server_key))
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        context.load_cert_chain(chain)
        context.load_verify_locations(cadata=self.pem(self.certificate))
        context.verify_mode = ssl.CERT_REQUIRED
        system = Provider()
        system.server.socket = context.wrap_socket(system.server.socket, server_side=True)
        return system


def tried(desk, id):
    return ok(desk.maker.send(f"/integrations/connections/{id}/test"))


def test_a_server_is_trusted_only_as_far_as_its_connection_says_and_ours_is_presented(desk, tmp_path):
    authority, elsewhere = Authority(), Authority("10.255.255.1")
    ours = {"token": SECRET, "clientCertificate": authority.pem(authority.client), "clientKey": authority.pem(authority.client_key)}
    left_behind = set(pathlib.Path(tempfile.gettempdir()).glob("los-mtls-*"))
    with authority.serving(tmp_path) as secure, elsewhere.serving(tmp_path) as misnamed:
        address = f"https://127.0.0.1:{secure.port}"
        unknown = tried(desk, desk.create("unknown-authority", baseUrl=address, credentials=ours))  # this authority isn't in the platform's trust store
        assert (unknown["ok"], unknown["code"]) == (False, "certificate_not_trusted") and secure.requests == []
        for_another = tried(desk, desk.create("another-name", baseUrl=f"https://127.0.0.1:{misnamed.port}", caCertificate=elsewhere.pem(elsewhere.certificate),
            credentials={**ours, "clientCertificate": elsewhere.pem(elsewhere.client), "clientKey": elsewhere.pem(elsewhere.client_key)}))
        assert (for_another["ok"], for_another["code"]) == (False, "certificate_not_trusted") and misnamed.requests == []  # issued for 10.255.255.1
        without_ours = tried(desk, desk.create("no-certificate", baseUrl=address, caCertificate=authority.pem(authority.certificate)))
        assert (without_ours["ok"], without_ours["code"]) == (False, "unreachable") and secure.requests == []  # it asks for ours
        mutual = desk.create("mutual", baseUrl=address, caCertificate=authority.pem(authority.certificate), credentials=ours)
        assert tried(desk, mutual)["ok"] and [request["path"] for request in secure.requests] == ["/v1/ping"]
        assert secure.requests[0]["headers"]["authorization"] == f"Bearer {SECRET}"
    assert set(pathlib.Path(tempfile.gettempdir()).glob("los-mtls-*")) == left_behind  # our key was on disk only while it was read
    described = ok(desk.maker.read(f"/integrations/connections/{mutual}"))
    assert {"clientCertificate", "clientKey"} <= set(described["credentialsSet"]) and "PRIVATE KEY" not in text_of(described)


@pytest.mark.parametrize("kind, about, credentials, sent", [
    ("basic", {"username": "los"}, {"password": SECRET}, ("authorization", "Basic " + base64.b64encode(f"los:{SECRET}".encode()).decode())),
    ("bearer", {}, {"token": SECRET}, ("authorization", f"Bearer {SECRET}")),
    ("api_key", {}, {"apiKey": SECRET}, ("x-api-key", SECRET)),
    ("api_key", {"header": "X-Partner-Key"}, {"apiKey": SECRET}, ("x-partner-key", SECRET)),
    ("oauth2_client_credentials", {"clientId": "los"}, {"clientSecret": SECRET}, ("authorization", "Bearer token-of-the-day")),
])
def test_each_way_of_signing_in_sends_what_it_should_and_nothing_more(desk, kind, about, credentials, sent):
    if kind.startswith("oauth2"):
        about = {**about, "tokenUrl": desk.provider.url + "/oauth/token"}
    id = desk.create(f"sign-in-{kind.replace('_', '-')}", authType=kind, authSettings=about, credentials=credentials)
    assert tried(desk, id)["ok"]
    ping = next(request for request in desk.provider.requests if request["path"] == "/v1/ping")
    name, value = sent
    assert ping["headers"][name] == value
    assert not [header for header, written in ping["headers"].items() if header != name and SECRET in written]  # the credential goes in one place only
    if kind == "api_key":
        assert "authorization" not in ping["headers"]


def test_xml_nested_too_deeply_or_too_large_is_refused():
    deep = b"<a>" * 200 + b"x" + b"</a>" * 200
    with pytest.raises(ProviderError) as caught:
        as_value(parse(deep))
    assert caught.value.code == "unexpected_answer"
    wide = b"<a>" + b"<b>1</b>" * 300000 + b"</a>"
    with pytest.raises(ProviderError) as caught:
        parse(wide)
    assert caught.value.code == "answer_too_large"


def test_a_soap_description_is_never_followed(desk):
    desk.provider.broken(Reply(200, b'<definitions><types><xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:import schemaLocation="http://169.254.169.254/x.xsd"/></xs:schema></types></definitions>', content_type="text/xml"))
    id = desk.create("core", adapter="soap_xml", testPath="/?wsdl")
    assert ok(desk.maker.send(f"/integrations/connections/{id}/test"))["ok"] and [request["path"] for request in desk.provider.requests] == ["/?wsdl"]


# --- failures while a run is under way ---------------------------------------------------------


def test_a_mapping_published_while_a_run_was_retrieving_is_tried_again(desk, monkeypatch):
    id = desk.connect()
    desk.publish(id, "loan_products")
    made, retrieve = ok(desk.ask(id, "loan_products")), sync.retrieve

    def republished(*args):
        found = retrieve(*args)
        Mapping.objects.filter(connection_id=id, category="loan_products", status="active").update(status="replaced")
        return found
    monkeypatch.setattr(sync, "retrieve", republished)
    assert sync.run(made["id"]) == "retrying" and SyncRun.objects.get(id=made["id"]).error_code == "changed_meanwhile" and not Record.objects.exists()


def test_the_database_failing_halfway_through_writing_leaves_nothing_and_the_retry_writes_it_once(desk, monkeypatch):
    desk.provider.lists["products"].append(dict(desk.provider.lists["products"][0], id="102", code="PL02"))
    id = desk.connect()
    desk.publish(id, "loan_products")
    made, take, taken = ok(desk.ask(id, "loan_products")), sync.Intake.take, []

    def fails_on_the_second(self, entry):
        taken.append(entry)
        if len(taken) == 2:
            raise OperationalError("server closed the connection unexpectedly")
        return take(self, entry)
    monkeypatch.setattr(sync.Intake, "take", fails_on_the_second)
    assert sync.run(made["id"]) == "retrying" and not Record.objects.exists() and not RecordVersion.objects.exists()
    monkeypatch.undo()
    SyncRun.objects.filter(id=made["id"]).update(next_attempt_at=timezone.now())
    assert sync.run(made["id"]) == "succeeded" and Record.objects.count() == 2 and RecordVersion.objects.count() == 2


def test_redis_going_away_stops_a_run_and_nothing_else(desk, monkeypatch):
    import redis
    id = desk.external("interest_rates")
    before = list(Record.objects.values_list("id", "checksum", "confirmed_at"))
    made = ok(desk.ask(id, "interest_rates"))

    def gone(*args, **kwargs):
        raise redis.exceptions.ConnectionError("Connection refused")
    for name in ("get", "set", "incr", "expire", "delete"):
        monkeypatch.setattr(kv, name, gone)
    outcome = sync.run(made["id"])
    monkeypatch.undo()
    assert outcome == "retrying" and list(Record.objects.values_list("id", "checksum", "confirmed_at")) == before
    assert effective.Configuration().product("personal")["interestRate"] == 0.025  # what applicants are offered doesn't need it


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", ["full", "incremental"])
def test_requests_with_different_keys_at_the_same_moment_make_one_run(desk, quiet, kind):  # noqa: F811
    """Each request committed on its own connection, as five people's would be: a key of its own doesn't let a second
    run of the same category start. (The same key five times is tests/test_integrations_integrity.py's.)"""
    id = desk.connect()
    desk.publish(id, "loan_products")
    people, keys = [Colleague("admin") for _ in range(5)], [key() for _ in range(5)]
    answers = together([lambda person=person, mine=mine: person.send("/integrations/syncs", {"connectionId": id, "category": "loan_products", "kind": kind, "requestKey": mine}) for person, mine in zip(people, keys, strict=True)])
    assert sorted(answer.status_code for answer in answers) == [200, 409, 409, 409, 409] and SyncRun.objects.count() == 1
    assert {answer.json()["code"] for answer in answers if answer.status_code == 409} == {"sync_in_progress"}
    assert SyncRun.objects.get().kind == kind


# --- reading only -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE"])
def test_a_mapping_cant_send_anything_but_a_reading(desk, method):
    id = desk.connect()
    answer = desk.maker.send(f"/integrations/connections/{id}/mappings/interest_rates", desk.mapping("interest_rates", request={"method": method, "path": "/v1/products/search", "records": "data.items"}), method="put")
    refused(answer, 400, "invalid_input")


def test_nothing_financial_can_be_reached_or_switched_on(desk):
    assert {name for name in vars(base.Adapter) if not name.startswith("_")} == {"key", "label", "check_request", "pages", "can", "test"}
    assert all(not entry["enabled"] for entry in ok(desk.maker.read("/integrations/catalogue"))["transactions"])
    assert {entry["operation"] for entry in transactions.described() if entry["financial"]} == {"create_loan_account", "disburse", "create_schedule", "close_loan", "post_to_ledger"}
    for operation, _ in transactions.OPERATIONS.items():
        with pytest.raises(transactions.NotEnabled):
            transactions.execute(transactions.Instruction(operation, f"key-{uuid.uuid4()}", str(uuid.uuid4()), "maker", "checker"))
    assert not any("transaction" in path or "disburse" in path for _, path, _ in ROUTES)


# --- size --------------------------------------------------------------------------------------------------


def catalogue_of(count):
    """`count` products that only one system has, each with everything it needs, made as a synchronisation would leave them."""
    connection = Connection.objects.create(key=f"big{count}", name="Big LMS", adapter="rest_json", system_type="lms", environment="uat", base_url="https://lms.example.com", status="active")
    values = {"loan_products": lambda i: {"name": f"Loan {i}", "form": "personal", "available": True}, "interest_rates": lambda i: {"interestRate": "0.025", "interestBasis": "month"},
        "amount_limits": lambda i: {"minAmount": "1000", "maxAmount": "50000"}, "tenures": lambda i: {"minTenure": 1, "maxTenure": 24}, "fees": lambda i: {"facilityFee": "0.03", "facilityFeeType": "percent"},
        "debt_service_ratios": lambda i: {"repaymentShare": "0.4"}}
    at = timezone.now()
    for category, made in values.items():
        records = Record.objects.bulk_create([Record(id=uuid.uuid4(), category=category, connection=connection, external_id=str(i), internal_key=f"loan-{i}", status="active", sync_status="synced", confirmed_at=at) for i in range(count)])
        RecordVersion.objects.bulk_create([RecordVersion(id=uuid.uuid4(), record=record, number=1, values=made(i), checksum=f"{category}-{i}", status="approved", decided_by_name="Checker") for i, record in enumerate(records)])
        Source.objects.update_or_create(category=category, defaults={"connection": connection, "max_age_minutes": 1440, "internal_records": "keep"})


@pytest.mark.parametrize("count", [5, 200])
def test_reading_the_configuration_takes_the_same_queries_for_any_number_of_products(desk, count):
    catalogue_of(count)
    with CaptureQueriesContext(database) as queries:
        configuration = effective.Configuration()
        catalog = configuration.catalog
    offered = [product for product in configuration.products if product["id"].startswith("loan-") and product["enabled"]]
    assert len(offered) == count and catalog["types"] and len(queries) <= 8, [query["sql"][:120] for query in queries]


def test_each_record_a_first_synchronisation_brings_costs_two_queries(desk):
    """A first synchronisation of a large catalogue inserts each record and its first version and asks nothing more
    about them: a record made in the same transaction has no versions to replace, number or compare with. Phase 2
    measured five queries a record before (PERFORMANCE.md §6). The versions are what they were: number 1, waiting,
    and every value a change from nothing."""
    from .integration_case import REQUEST, product as described

    def first_run(key, count):
        desk.provider.lists["products"] = [described(id=f"{key}-{i}", code=f"{key.upper()}{i:03d}", title=f"Loan {key} {i}") for i in range(count)]
        connection = desk.connect(key)
        desk.publish(connection, "interest_rates", request={**desk.mapping("interest_rates")["request"], "pagination": {**REQUEST["pagination"], "size": 100}})  # one page each: a page costs a heartbeat
        made = ok(desk.ask(connection, "interest_rates"))["id"]
        with CaptureQueriesContext(database) as queries:
            sync.run(made)
        run = SyncRun.objects.get(id=made)
        assert (run.status, run.counts["new"]) == ("succeeded", count), run.counts
        filed = RecordVersion.objects.filter(record__connection_id=connection)
        assert filed.count() == count and {(version.number, version.status) for version in filed} == {(1, "pending")}
        assert all(version.changes == {name: {"from": None, "to": value} for name, value in version.values.items()} and version.changes for version in filed)
        return Counter(" ".join(query["sql"].split()[:3]) for query in queries)

    few, more = first_run("lms", 5), first_run("cbs", 25)
    assert more.total() - few.total() <= 2 * 20, more - few


# ---------------------------------------------------------------------------
# Every operation, one by one (audit §14)
# ---------------------------------------------------------------------------


def test_what_only_the_permission_test_reached_answers_as_documented(desk):
    """Six operations were called by no test but the one that turns away whoever may not use them. Each is used here as
    an administrator would, and every answer is checked against its documented schema (Colleague) as well as for what
    it says."""
    desk.external(*PRICES)
    record = desk.record("interest_rates")
    detail = ok(desk.maker.read(f"/integrations/records/{record.id}"))
    assert (detail["record"]["id"], detail["record"]["suspended"], [version["status"] for version in detail["versions"]]) == (str(record.id), False, ["approved"])
    refused(desk.maker.read(f"/integrations/records/{uuid.uuid4()}"), 404, "not_found")
    # Out of use at once, by one person; back in use only when a second agrees.
    stopped = ok(desk.maker.send(f"/integrations/records/{record.id}/suspension", {"suspended": True, "reason": "Wrong rate at the source"}))
    assert stopped["record"]["suspended"] and (stopped["change"], stopped["waiting"]) == (None, False) and desk.offered() is None
    assert [(entry["category"], entry["problem"]) for entry in desk.product()["problems"]] == [("interest_rates", "suspended")]
    refused(desk.maker.send(f"/integrations/records/{record.id}/suspension", {"suspended": True, "reason": "Again"}), 409, "invalid_state")
    back = ok(desk.maker.send(f"/integrations/records/{record.id}/suspension", {"suspended": False, "reason": "Corrected at the source"}))
    assert back["waiting"] and back["record"]["suspended"] and desk.offered() is None
    change = ok(desk.checker.read(f"/integrations/changes/{back['change']['id']}"))
    assert (change["kind"], change["status"], change["createdByName"], change["after"]) == ("record.resume", "pending", "Mutale Maker", {"suspended": False})
    refused(desk.checker.read(f"/integrations/changes/{uuid.uuid4()}"), 404, "not_found")
    ok(desk.checker.send(f"/integrations/changes/{change['id']}/decision", {"decision": "approve", "note": "Corrected"}))
    assert desk.offered()["interestRate"] == 0.025 and desk.product()["problems"] == []
    # An override of ours, listed, then withdrawn by two people.
    desk.agree(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"ownership": "local_override"}, "reason": "We may set our own"}, method="put"))
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", {"field": "interestRate", "value": "0.02", "reason": "Staff rate"}))
    listed = ok(desk.maker.read("/integrations/overrides"))
    assert ([(entry["field"], entry["status"], entry["approvedByName"]) for entry in listed["overrides"]], listed["total"]) == ([("interestRate", "active", "Chanda Checker")], 1)
    assert desk.offered()["interestRate"] == 0.02
    withdrawal = ok(desk.maker.send(f"/integrations/overrides/{listed['overrides'][0]['id']}/withdrawal", {"reason": "The staff rate ends"}))
    assert withdrawal["waiting"] and desk.offered()["interestRate"] == 0.02  # not until somebody else agrees
    ok(desk.checker.send(f"/integrations/changes/{withdrawal['change']['id']}/decision", {"decision": "approve", "note": "Agreed"}))
    assert ok(desk.maker.read("/integrations/overrides"))["total"] == 0 and desk.offered()["interestRate"] == 0.025
    assert [entry["status"] for entry in ok(desk.maker.read("/integrations/overrides?status=all"))["overrides"]] == ["ended"]
    refused(desk.maker.send(f"/integrations/overrides/{listed['overrides'][0]['id']}/withdrawal", {"reason": "Again"}), 409, "stale")
    # The governance as it stands: what a new deployment starts with.
    governance = ok(desk.maker.read("/integrations/governance"))
    assert governance["policy"]["applications"] == {"submitted": "keep", "internalConfiguration": "follow"}
    assert {entry["key"] for entry in governance["permissions"]} == {"integrations.view", "integrations.manage", "integrations.sync", "integrations.approve"}


def traces():
    """Everything an accepted request to an integration operation leaves behind."""
    return (fetch_all("SELECT count(*) AS n FROM audit_log")[0]["n"], list(Change.objects.values_list("id", "status").order_by("id")),
        list(Connection.objects.values_list("key", "name", "status", "config_version", "secrets").order_by("key")), list(Mapping.objects.values_list("id", "status").order_by("id")),
        SyncRun.objects.count(), list(Source.objects.values_list("category", "version", "suspended_at", "ownership").order_by("category")),
        list(Record.objects.values_list("id", "internal_key", "suspended_at", "ignored").order_by("id")), list(RecordVersion.objects.values_list("id", "status").order_by("id")),
        list(Override.objects.values_list("id", "status").order_by("id")), list(Conflict.objects.values_list("id", "status").order_by("id")),
        list(Governance.objects.values_list("version", flat=True)), list(ApplicationConfiguration.objects.values_list("application_id", "snapshot_id").order_by("application_id")))


def test_every_operation_that_takes_input_refuses_what_it_doesnt_accept_and_changes_nothing(desk, blobs):  # noqa: F811
    """Each of the 23 operations that read a body is sent a name it doesn't know, and then something that isn't an
    object. Each answers 400 `invalid_input`, as its documentation says, and nothing is proposed, recorded or changed.
    Every id in a path is a real one, so it is the input that is refused, not the address. The lists that take
    filters refuse a value they don't know the same way."""
    connection = desk.external(*PRICES)
    record = desk.record("interest_rates")
    desk.agree(desk.maker.send("/integrations/sources/interest_rates/policy", {"policy": {"ownership": "local_override"}, "reason": "We may set our own"}, method="put"))
    desk.agree(desk.maker.send(f"/integrations/records/{record.id}/overrides", {"field": "interestRate", "value": "0.02", "reason": "Staff rate"}))
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.resync(connection, "interest_rates")
    override, conflict, case = Override.objects.get(status="active"), Conflict.objects.get(status="open"), filed()
    waiting = ok(desk.maker.send("/integrations/sources/fees/rollback", {"reason": "Back to ours"}))["change"]["id"]
    run = SyncRun.objects.filter(connection_id=connection).order_by("-created_at").values_list("id", flat=True).first()
    taking = {
        ("POST", "/integrations/connections"): "/integrations/connections",
        ("PATCH", "/integrations/connections/:id"): f"/integrations/connections/{connection}",
        ("PUT", "/integrations/connections/:id/credentials"): f"/integrations/connections/{connection}/credentials",
        ("POST", "/integrations/connections/:id/activation"): f"/integrations/connections/{connection}/activation",
        ("PUT", "/integrations/connections/:id/mappings/:category"): f"/integrations/connections/{connection}/mappings/interest_rates",
        ("POST", "/integrations/connections/:id/mappings/:category/preview"): f"/integrations/connections/{connection}/mappings/interest_rates/preview",
        ("POST", "/integrations/connections/:id/mappings/:category/publication"): f"/integrations/connections/{connection}/mappings/interest_rates/publication",
        ("POST", "/integrations/sources/assessment"): "/integrations/sources/assessment",
        ("POST", "/integrations/sources/changes"): "/integrations/sources/changes",
        ("PUT", "/integrations/sources/:category/policy"): "/integrations/sources/interest_rates/policy",
        ("POST", "/integrations/sources/:category/rollback"): "/integrations/sources/interest_rates/rollback",
        ("POST", "/integrations/sources/:category/suspension"): "/integrations/sources/interest_rates/suspension",
        ("POST", "/integrations/syncs"): "/integrations/syncs",
        ("PUT", "/integrations/internal-records/:category/:key"): "/integrations/internal-records/interest_rates/personal",
        ("POST", "/integrations/records/:id/match"): f"/integrations/records/{record.id}/match",
        ("POST", "/integrations/records/:id/suspension"): f"/integrations/records/{record.id}/suspension",
        ("POST", "/integrations/records/:id/overrides"): f"/integrations/records/{record.id}/overrides",
        ("POST", "/integrations/versions/decisions"): "/integrations/versions/decisions",
        ("POST", "/integrations/overrides/:id/withdrawal"): f"/integrations/overrides/{override.id}/withdrawal",
        ("POST", "/integrations/conflicts/:id/resolution"): f"/integrations/conflicts/{conflict.id}/resolution",
        ("POST", "/integrations/changes/:id/decision"): f"/integrations/changes/{waiting}/decision",
        ("PUT", "/integrations/governance"): "/integrations/governance",
        ("POST", "/applications/:id/configuration/amendments"): f"/applications/{case}/configuration/amendments",
    }
    bodiless = {("POST", "/integrations/connections/:id/test"), ("POST", "/integrations/syncs/:id/cancellation")}
    assert set(taking) | bodiless == {(method, path) for method, path, _ in ROUTES if method != "GET"}  # every one, and only these
    before = traces()
    for (method, _), path in taking.items():
        for sent in ({"unexpected": 1}, ["not", "an", "object"]):
            # The checker, who set nothing in motion here, so that no four-eyes refusal comes first.
            answer = desk.checker.send(path, sent, method=method.lower())
            assert (answer.status_code, answer.json()["code"]) == (400, "invalid_input"), (method, path, sent, answer.content)
        assert traces() == before, (method, path)
    for path in ("/integrations/syncs?status=forgotten", f"/integrations/syncs/{run}?outcome=forgotten", "/integrations/records?category=forgotten", "/integrations/records?matched=perhaps",
            "/integrations/versions?status=forgotten", "/integrations/overrides?status=forgotten", "/integrations/overrides?recordId=101", "/integrations/conflicts?status=forgotten",
            "/integrations/changes?kind=forgotten", "/integrations/changes?status=forgotten"):
        refused(desk.checker.read(path), 400, "invalid_input")
