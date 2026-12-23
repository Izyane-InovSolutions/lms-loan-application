"""What a deployment must have before anything comes from another system, enforced when a category is switched
rather than only written down (docs/integrations/CUTOVER.md §2): a scheduler that runs, and credentials this
deployment can read. Whether the LOS connects as the owner of its tables is shown, and left to the institution."""
from django.utils import timezone

from core.kv import kv
from integrations import sync
from integrations.models import Source
from .integration_case import desk, ok, provider, refused  # noqa: F401

CATEGORY = "interest_rates"


def assessment(desk, connection):
    return ok(desk.maker.send("/integrations/sources/assessment", {"categories": [CATEGORY], "connectionId": connection, "policy": {"maxAgeMinutes": 1440}}))


def the(found, key):
    return next(entry for entry in found["checks"] if entry["key"] == key)


def test_nothing_is_switched_to_another_system_without_a_scheduler_that_runs(desk):  # noqa: F811
    connection = desk.connect("lms")
    desk.ready(connection, CATEGORY)
    assert the(assessment(desk, connection), "scheduler")["ok"]

    kv.delete(sync.SCHEDULED_KEY)  # no beat, or no worker to take what it sends
    found = assessment(desk, connection)
    assert not found["ready"] and {key: the(found, "scheduler")[key] for key in ("ok", "blocking")} == {"ok": False, "blocking": True}
    assert "Start the worker and beat first" in the(found, "scheduler")["detail"]
    assert "The scheduler is running" in refused(desk.switch(connection, CATEGORY), 409, "not_ready")
    assert not Source.objects.filter(category=CATEGORY).exists()

    # Running when the switch was proposed, stopped before it was approved: still refused, and nothing changes.
    kv.set(sync.SCHEDULED_KEY, timezone.now().isoformat(), ex=600)
    proposal = ok(desk.switch(connection, CATEGORY))
    kv.delete(sync.SCHEDULED_KEY)
    answer = desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Read and compared"})
    assert "The scheduler is running" in refused(answer, 409, "not_ready")
    assert not Source.objects.filter(category=CATEGORY).exists()

    # The proposal waits; once the scheduler runs again, the same one can be approved.
    kv.set(sync.SCHEDULED_KEY, timezone.now().isoformat(), ex=600)
    ok(desk.checker.send(f"/integrations/changes/{proposal['change']['id']}/decision", {"decision": "approve", "note": "Read and compared"}))
    assert Source.objects.get(category=CATEGORY).connection_id is not None


def test_nothing_is_switched_to_a_connection_whose_credentials_this_deployment_cant_read(desk, settings):  # noqa: F811
    connection = desk.connect("lms")
    desk.ready(connection, CATEGORY)
    assert the(assessment(desk, connection), "credentials")["ok"]

    settings.LOS_SECRETS_KEY = "a key other than the one they were entered with"
    found = assessment(desk, connection)
    assert not found["ready"] and not the(found, "credentials")["ok"] and the(found, "credentials")["blocking"]
    assert the(found, "credentials")["detail"] == "1 can’t be read with this deployment’s LOS_SECRETS_KEY, which has changed since they were entered. Enter them again."
    assert "This deployment can read the connection’s credentials" in refused(desk.switch(connection, CATEGORY), 409, "not_ready")
    assert not Source.objects.filter(category=CATEGORY).exists()


def test_the_database_role_is_shown_and_doesnt_block(desk):  # noqa: F811
    connection = desk.connect("lms")
    desk.ready(connection, CATEGORY)
    found = assessment(desk, connection)
    role = the(found, "databaseRole")
    assert role["blocking"] is False
    # The tests connect as the owner of the tables, as most development databases do, and the check says so.
    assert role["ok"] is False and "Give it a role of its own" in role["detail"]
    assert found["ready"]
