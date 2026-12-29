"""The database roles a deployment should give the LOS, tried on the database itself (docs/integrations/INTEGRITY.md
§8).

Three roles are made for each test, in the test's own transaction, so they are gone when it rolls back:

- the **application** role, which the API, the worker and beat use: it reads and writes rows, and owns nothing;
- a **reader**, for reports and support: it reads, and may not read the connections' secrets;
- the **owner** of the tables, which runs migrations: here the role the tests connect with.

The application's work is done as the application role (SET ROLE), from connecting a system to filing a case. What it
is refused is what would undo a decision. The owner can switch the triggers off, which is why the LOS must not connect
as the owner (ISSUES.md I-12)."""
import contextlib
import uuid

import pytest
from django.db import DatabaseError, transaction

from integrations import sources
from integrations.models import ApplicationConfiguration, Change, Connection, RecordVersion
from staff.db import execute, fetch_all, fetch_one
from .buyout_case import blobs, submit  # noqa: F401
from .integration_case import PRICES, desk, ok, provider  # noqa: F401

NOT_ALLOWED = "42501"  # insufficient_privilege
REFUSED_BY_TRIGGER = "23514"  # check_violation, raised by los_configuration_fixed and los_added_only


@pytest.fixture
def roles(db):
    """Made in the test's transaction: nothing outlives it."""
    names = {kind: f"los_test_{kind}_{uuid.uuid4().hex[:8]}" for kind in ("app", "reader")}
    app, reader = names["app"], names["reader"]
    for sql in (f"CREATE ROLE {app} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT",
                f"GRANT USAGE ON SCHEMA public TO {app}",
                f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {app}",
                f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {app}",
                f"CREATE ROLE {reader} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT",
                f"GRANT USAGE ON SCHEMA public TO {reader}",
                f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {reader}",
                f"REVOKE SELECT ON integration_connections FROM {reader}",
                f"GRANT SELECT (id, key, name, system_type, environment, status) ON integration_connections TO {reader}"):
        execute(sql)
    return names


@contextlib.contextmanager
def acting_as(role):
    """Everything on this connection is done as the role until the block ends. Outside any savepoint, so that a
    statement refused inside one doesn't take the role away."""
    execute(f"SET ROLE {role}")
    try:
        assert fetch_one("SELECT current_user AS who")["who"] == role
        yield
    finally:
        execute("RESET ROLE")


def refused(sql, params=(), *, because):
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        execute(sql, list(params))
    assert caught.value.__cause__.diag.sqlstate == because, caught.value
    return str(caught.value)


def the_database_role_check(connection_id):
    return next(entry for entry in sources.deployment_checks(Connection.objects.get(id=connection_id)) if entry["key"] == "databaseRole")


def test_the_application_role_runs_the_los_and_cant_undo_a_decision(desk, blobs, roles):  # noqa: F811
    with acting_as(roles["app"]):
        # Connecting, retrieving, matching, approving, switching and filing a case need nothing but rows.
        connection = desk.external(*PRICES)
        answer = submit(amount=20000, tenure=12)
        assert answer.status_code == 200, answer.content
        case = answer.json()["id"]
        assert ok(desk.maker.read(f"/applications/{case}/configuration"))["product"]["interestRate"] == 0.025

        check = the_database_role_check(connection)
        assert (check["ok"], check["detail"]) == (True, "It does.")

        approved = RecordVersion.objects.filter(status="approved").first()
        decided = Change.objects.filter(status="applied").first()
        kept = ApplicationConfiguration.objects.get(application_id=case)
        # What the triggers refuse, the application role is refused too.
        refused("UPDATE configuration_record_versions SET values='{}' WHERE id=%s", [approved.id], because=REFUSED_BY_TRIGGER)
        refused("DELETE FROM configuration_record_versions WHERE id=%s", [approved.id], because=REFUSED_BY_TRIGGER)
        refused("UPDATE integration_changes SET status='pending' WHERE id=%s", [decided.id], because=REFUSED_BY_TRIGGER)
        refused("UPDATE configuration_snapshots SET content='{}' WHERE id=%s", [kept.snapshot_id], because=REFUSED_BY_TRIGGER)
        refused("DELETE FROM application_configurations WHERE id=%s", [kept.id], because=REFUSED_BY_TRIGGER)
        # And it can't take the triggers away, or go round them.
        for sql in ("ALTER TABLE configuration_record_versions DISABLE TRIGGER los_configuration_fixed",
                    "ALTER TABLE configuration_record_versions DISABLE TRIGGER ALL",
                    "DROP TRIGGER los_configuration_fixed ON configuration_record_versions",
                    "CREATE OR REPLACE FUNCTION los_configuration_fixed() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RETURN NEW; END $$",
                    "DROP FUNCTION los_added_only() CASCADE",
                    "SET session_replication_role = replica",
                    "TRUNCATE configuration_record_versions",
                    "DROP TABLE configuration_snapshots",
                    "ALTER TABLE integration_connections ADD COLUMN extra text"):  # a migration needs the owner
            words = refused(sql, because=NOT_ALLOWED)
            assert "permission denied" in words or "must be owner" in words, words

    assert RecordVersion.objects.get(id=approved.id).values == approved.values
    assert Change.objects.get(id=decided.id).status == "applied"


def test_a_reader_reads_and_changes_nothing_and_never_sees_a_credential(desk, roles):  # noqa: F811
    connection = desk.external(*PRICES)
    with acting_as(roles["reader"]):
        assert fetch_all("SELECT id, status FROM configuration_record_versions")
        assert fetch_one("SELECT key, status FROM integration_connections WHERE id=%s", [connection])["status"] == "active"
        assert fetch_all("SELECT action FROM audit_log WHERE action LIKE 'integrations.%%'")
        refused("SELECT secrets FROM integration_connections WHERE id=%s", [connection], because=NOT_ALLOWED)
        refused("SELECT * FROM integration_connections", because=NOT_ALLOWED)
        pending = fetch_one("SELECT id FROM configuration_record_versions LIMIT 1")["id"]
        for sql, params in (("UPDATE configuration_record_versions SET decision_note='x' WHERE id=%s", [pending]),
                            ("DELETE FROM audit_log WHERE action LIKE 'integrations.%%'", []),
                            ("INSERT INTO audit_log (action) VALUES ('integrations.made_up')", []),
                            ("UPDATE integration_connections SET status='retired' WHERE id=%s", [connection])):
            refused(sql, params, because=NOT_ALLOWED)


def test_the_owner_can_switch_the_triggers_off_so_the_los_must_not_connect_as_it(desk, roles):  # noqa: F811
    connection = desk.external(*PRICES)
    approved = RecordVersion.objects.filter(status="approved").first()
    check = the_database_role_check(connection)
    assert (check["ok"], check["blocking"]) == (False, False)  # the tests connect as the owner, and are told so

    # The owner (a superuser here) can do what no other role can: shown, then undone with the savepoint.
    execute("SET CONSTRAINTS ALL IMMEDIATE")  # Django's foreign keys wait for the commit, and ALTER TABLE won't run past them
    with pytest.raises(RuntimeError), transaction.atomic():
        execute("ALTER TABLE configuration_record_versions DISABLE TRIGGER los_configuration_fixed")
        execute("UPDATE configuration_record_versions SET values='{}' WHERE id=%s", [approved.id])
        assert RecordVersion.objects.get(id=approved.id).values == {}
        raise RuntimeError("undo")
    execute("SET CONSTRAINTS ALL DEFERRED")
    assert RecordVersion.objects.get(id=approved.id).values == approved.values
    # Whatever the owner did in the savepoint is gone, the trigger included.
    assert fetch_one("SELECT tgenabled FROM pg_trigger WHERE tgname='los_configuration_fixed' AND tgrelid='configuration_record_versions'::regclass")["tgenabled"] == "O"
