"""Round trip through every model: insert a minimal row (only the NOT NULL columns without a
database default), read it back, and check the database defaults and Python types. Catches a
wrong column name, type, nullability or default in db/models.py.

Runs in pytest-django's test database, which `0001_initial` builds from Drizzle's SQL (the
schema `test_db_schema.py` proves identical to Node's). Every test is rolled back. Skipped when
no database is reachable at DATABASE_URL.
"""

import datetime
import os
import uuid
from decimal import Decimal

import pytest

psycopg = pytest.importorskip("psycopg")


def _database_reachable():
    url = os.environ.get("DATABASE_URL", "postgres://los:los@127.0.0.1:5432/los")
    try:
        psycopg.connect(url, connect_timeout=3).close()
        return True
    except psycopg.OperationalError:
        return False


pytestmark = [
    pytest.mark.skipif(not _database_reachable(), reason="No database reachable at DATABASE_URL."),
    pytest.mark.django_db,
]

from django.apps import apps  # noqa: E402
from django.db import connection  # noqa: E402
from django.utils import timezone  # noqa: E402

from db import models as m  # noqa: E402

LATER = datetime.datetime(2030, 1, 2, 3, 4, 5, 678000, tzinfo=datetime.UTC)


@pytest.fixture
def user():
    return m.User.objects.create(email="a@example.com", name="Ann", role="admin")


@pytest.fixture
def application(user):
    return m.Application.objects.create(
        reference="LOS-2030-000001", submission_key="sk-1", loan_type="personal",
        applicant_email="a@example.com", applicant_name="Ann",
        amount=Decimal("1000.50"), tenure=12, total_repayable=Decimal("1200.00"),
        monthly_instalment=Decimal("100.00"), data={"a": 1}, customer=user,
    )


def fresh(obj):
    return type(obj).objects.get(pk=obj.pk)


def assert_recent(value):
    assert isinstance(value, datetime.datetime) and value.tzinfo is not None
    assert abs((timezone.now() - value).total_seconds()) < 3600


def test_all_tables_are_modelled():
    """Node's 24 and the 11 of 0002_loan_buyouts and 0003_buyout_controls, which only Django has, and the 14 of the
    integrations (docs/integrations/), modelled in their own app."""
    tables = {model._meta.db_table for model in apps.get_app_config("db").get_models()}
    assert len(tables) == 35
    added = {model._meta.db_table for model in apps.get_app_config("integrations").get_models()}
    assert len(added) == 14 and not added & tables
    with connection.cursor() as cursor:
        cursor.execute(
            "select table_name from information_schema.tables where table_schema = 'public'"
            " and table_name not like 'django\\_%'"
        )
        assert {row[0] for row in cursor.fetchall()} == tables | added


def test_every_model_column_exists_with_its_nullability():
    with connection.cursor() as cursor:
        for model in apps.get_app_config("db").get_models():
            table = model._meta.db_table
            cursor.execute(
                "select column_name, is_nullable = 'YES' from information_schema.columns"
                " where table_schema = 'public' and table_name = %s",
                [table],
            )
            db_columns = dict(cursor.fetchall())
            model_columns = {f.column: f.null for f in model._meta.concrete_fields}
            assert model_columns == db_columns, table


def test_user(user):
    row = fresh(user)
    assert isinstance(row.id, uuid.UUID) and row.id == user.id
    assert (row.status, row.is_demo, row.approval_min, row.notification_prefs) == ("invited", False, 0, {})
    assert row.approval_max is None and row.recovery_codes is None
    assert_recent(row.created_at)
    assert_recent(row.updated_at)
    report = m.User.objects.create(email="b@example.com", name="Bob", role="officer", manager=user)
    assert list(user.reports.all()) == [report]


def test_role_and_setting():
    role = m.Role.objects.create(key="officer", label="Officer")
    row = fresh(role)
    assert (row.scope, row.permissions, row.description) == ("own", [], None)
    assert_recent(row.created_at)
    setting = m.Setting.objects.create(key="branding", value={"name": "LOS", "n": [1, 2]})
    assert fresh(setting).value == {"name": "LOS", "n": [1, 2]}
    assert_recent(fresh(setting).updated_at)


def test_session_and_password_token(user):
    session = m.Session.objects.create(id="a" * 64, user=user, expires_at=LATER)
    row = fresh(session)
    assert row.expires_at == LATER and row.user_id == user.id
    assert_recent(row.last_seen_at)
    token = m.PasswordToken.objects.create(id="t" * 64, user=user, purpose="invite", expires_at=LATER)
    assert fresh(token).used_at is None
    user.delete()  # ON DELETE CASCADE
    assert not m.Session.objects.exists() and not m.PasswordToken.objects.exists()


def test_audit_log_error_report_and_events_use_bigserial(application):
    entry = m.AuditLog.objects.create(actor_label="system", action="test")
    assert isinstance(entry.id, int)
    row = fresh(entry)
    assert row.detail == {} and row.ip is None
    assert_recent(row.at)
    error = m.ErrorReport.objects.create(fingerprint="fp", source="client", message="boom")
    assert (fresh(error).count, fresh(error).detail) == (1, {})
    event = m.ApplicationEvent.objects.create(application=application, actor_label="system", type="note")
    row = fresh(event)
    assert isinstance(row.id, int) and (row.detail, row.visible_to_customer) == ({}, False)


def test_application_defaults_and_numbers(application, user):
    row = fresh(application)
    assert row.amount == Decimal("1000.50") and isinstance(row.amount, Decimal)
    assert (row.status, row.version, row.channel, row.lms_sync_status, row.lms_attempts) == (
        "submitted", 0, "self", "not_configured", 0,
    )
    assert (row.checks, row.stage_progress, row.verifications, row.valuations) == ({}, {}, {}, {})
    assert row.data == {"a": 1} and row.customer_id == user.id
    assert row.approved_amount is None and row.kyc is None
    assert_recent(row.submitted_at)
    with connection.cursor() as cursor:
        cursor.execute("select nextval('application_reference_seq')")
        assert cursor.fetchone()[0] >= 1
    user.delete()  # ON DELETE SET NULL
    assert fresh(application).customer_id is None


def test_partner_staff():
    row = fresh(m.PartnerStaff.objects.create(partner_id="p1", list_version=1, nrc="123456/10/1"))
    assert row.name is None
    assert_recent(row.created_at)


def test_application_draft_needs_its_own_id(user):
    draft_id = uuid.uuid4()
    m.ApplicationDraft.objects.create(
        id=draft_id, email="a@example.com", loan_type="personal", expires_at=LATER,
        sourced_by=user, amount=Decimal("250.00"),
    )
    row = m.ApplicationDraft.objects.get(pk=draft_id)
    assert (row.current_step, row.step_count, row.document_count, row.channel, row.started_by_staff) == (
        0, 5, 0, "self", False,
    )
    assert row.amount == Decimal("250.00") and row.sourced_by_id == user.id


def test_application_children(application, user):
    doc = m.ApplicationDocument.objects.create(
        application=application, slot="nrc", doc_type="id", label="NRC", pathname="a/b.pdf",
        url="https://x/a/b.pdf", filename="b.pdf", size=10,
    )
    assert (fresh(doc).source, fresh(doc).meta) == ("applicant", {})
    pre = m.Prescreen.objects.create(
        application=application, ruleset_version=1, facts={}, rule_results=[], outcome="pass",
    )
    assert fresh(pre).rule_results == []
    appraisal = m.Appraisal.objects.create(
        application=application, kind="credit", verdict="approve", rationale="ok", officer_name="O",
        amount=Decimal("999.99"),
    )
    assert fresh(appraisal).amount == Decimal("999.99")
    consent = m.Consent.objects.create(
        application=application, type="crb", granted=True, notice_version="v1", method="web",
    )
    assert fresh(consent).granted is True
    location = m.Location.objects.create(
        application=application, source="gps", latitude=Decimal("-15.416667"),
        longitude=Decimal("28.283333"),
    )
    assert (fresh(location).latitude, fresh(location).longitude) == (Decimal("-15.416667"), Decimal("28.283333"))
    assert_recent(fresh(location).captured_at)
    crb = m.CrbReport.objects.create(application=application, provider="stub", report={"s": 1})
    assert fresh(crb).score is None
    note = m.Notification.objects.create(user=user, type="t", title="T", application=application)
    assert fresh(note).read_at is None
    signature = m.Signature.objects.create(
        application=application, signer_name="Ann", signer_email="a@example.com", method="draw",
        image="data:", captured_by=user,
    )
    row = fresh(signature)
    assert (row.code_verified, row.documents, row.seal) == (False, [], None)
    assert_recent(row.signed_at)
    application.delete()  # ON DELETE CASCADE for every child
    for model in (m.ApplicationDocument, m.Prescreen, m.Appraisal, m.Consent, m.Location,
                  m.CrbReport, m.Notification, m.Signature):
        assert not model.objects.exists(), model.__name__


def test_versioned_documents():
    ruleset = m.Ruleset.objects.create(status="draft", rules=[{"id": "r1"}])
    assert fresh(ruleset).version is None and fresh(ruleset).rules == [{"id": "r1"}]
    workflow = m.WorkflowVersion.objects.create(status="draft", definition={"states": []})
    assert fresh(workflow).legacy is False
    legal = m.LegalDocument.objects.create(kind="privacy", status="draft", title="P", body="B")
    assert fresh(legal).version is None
    template = m.DocumentTemplate.objects.create(kind="offer", version=1, status="draft", title="O")
    assert (fresh(template).source, fresh(template).fields) == ("text", [])


def test_data_request_due_in_30_days(user):
    request = m.DataRequest.objects.create(email_hash="h", type="access", handled_by=user)
    row = fresh(request)
    assert row.status == "open"
    assert row.due_at - row.received_at == datetime.timedelta(days=30)
