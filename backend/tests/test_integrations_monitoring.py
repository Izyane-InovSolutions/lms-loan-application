"""What administrators see when synchronisation goes wrong (docs/integrations/MONITORING.md): a run that stopped
without saying so, one that gave up, one that could use nothing it received, and one that could use only part of it.
All through GET /integrations/health, which shows statuses, times and counts, and never a credential or anything the
other system said."""
import datetime as dt
import uuid

from django.utils import timezone
from redis import exceptions as redis_errors

from integrations import sync
from integrations.models import RecordVersion, SyncRun
from integrations.providers import http
from ._integration_servers import Reply
from .integration_case import SECRET, desk, forget, ok, product, provider, text_of  # noqa: F401

CATEGORY = "interest_rates"


def health(desk):
    return ok(desk.maker.read("/integrations/health"))


def entry(report):
    return next(found for found in report["categories"] if found["category"] == CATEGORY)


def until_it_ends(desk, connection):
    """A run, tried again each time it is due, until it ends one way or the other."""
    made = ok(desk.ask(connection, CATEGORY))["id"]
    for _ in range(sync.MOST_ATTEMPTS + 1):
        sync.run(made)
        run = SyncRun.objects.get(id=made)
        if run.status != "retrying":
            return run
        SyncRun.objects.filter(id=made).update(next_attempt_at=timezone.now())
    raise AssertionError("it never ended")


def test_a_synchronisation_that_stopped_without_saying_so_is_reported(desk):  # noqa: F811
    connection = desk.external(CATEGORY)
    at = timezone.now()
    run = SyncRun.objects.create(connection_id=connection, category=CATEGORY, kind="full", trigger="manual", status="running", attempt=1, lease=uuid.uuid4(), started_at=at - dt.timedelta(minutes=14),
        heartbeat_at=at - dt.timedelta(minutes=13), requested_by_name="Schedule")
    found = entry(health(desk))
    assert found["running"] and found["state"] == "attention"
    assert any(problem.startswith("A synchronisation has given no sign of life for 13 minutes: its worker may have stopped. It is taken back 15 minutes") for problem in found["problems"]), found["problems"]

    # One that is working, however long it has been at it, isn't reported.
    SyncRun.objects.filter(id=run.id).update(heartbeat_at=at - dt.timedelta(minutes=1))
    assert not any("no sign of life" in problem for problem in entry(health(desk))["problems"])

    # One nobody has started: the tick sends it again after five minutes, so after ten no worker is taking any.
    SyncRun.objects.filter(id=run.id).update(status="queued", lease=None, heartbeat_at=None, started_at=None, attempt=0, created_at=at - dt.timedelta(minutes=11))
    assert "A synchronisation has waited 11 minutes for a worker. Check that the workers are running." in entry(health(desk))["problems"]
    SyncRun.objects.filter(id=run.id).update(created_at=at - dt.timedelta(minutes=4))
    assert not any("for a worker" in problem for problem in entry(health(desk))["problems"])


def test_what_the_last_synchronisation_couldnt_do_is_reported_in_our_words_only(desk):  # noqa: F811
    connection = desk.external(CATEGORY)
    assert not any(problem.startswith("The last synchronisation") for problem in entry(health(desk))["problems"])

    # Their system is down through every attempt.
    desk.provider.broken(Reply(503, json_body={"error": "maintenance window, call 0977 000000", "token": SECRET}))
    run = until_it_ends(desk, connection)
    assert (run.status, run.attempt) == ("failed", sync.MOST_ATTEMPTS)
    report = health(desk)
    found = entry(report)
    assert f"The last synchronisation gave up after {sync.MOST_ATTEMPTS} attempts: It answered with an error of its own (503)." in found["problems"]
    assert found["state"] == "attention" and report["status"] in ("attention", "failing")
    assert SECRET not in text_of(report) and "maintenance window" not in text_of(report) and "0977" not in text_of(report)

    assert next(found for found in report["connections"] if found["id"] == connection)["circuit"] == "open"  # five failures in a row

    # It answers again, once the circuit has waited its few minutes, but nothing it sends can be used: the mapping is
    # the likely cause.
    desk.provider.mended()
    forget()
    desk.provider.lists["products"][0]["pricing"]["rate"] = "a lot"
    run = until_it_ends(desk, connection)
    assert (run.status, run.error_code) == ("failed", "all_invalid")
    assert "The last synchronisation could use none of the 1 record it received. Check the mapping." in entry(health(desk))["problems"]

    # Part of what it sends can be used.
    desk.provider.lists["products"] = [product(), product(id="102", code="PL02", pricing={"rate": "a lot"})]
    run = until_it_ends(desk, connection)
    assert run.status == "partial"
    assert "1 record in the last synchronisation could not be used. Check them, or the mapping." in entry(health(desk))["problems"]

    # And all is well again: nothing about the last one is reported.
    desk.provider.lists["products"] = [product()]
    assert until_it_ends(desk, connection).status == "succeeded"
    assert not any(problem.startswith(("The last synchronisation", "1 record")) for problem in entry(health(desk))["problems"])


class Unreachable:
    """Redis, as the connection's client finds it when it has stopped."""

    def __getattr__(self, name):
        def call(*args, **kwargs):
            raise redis_errors.ConnectionError("Error 10061 connecting to 127.0.0.1:6379. No connection could be made.")
        return call


def test_without_redis_nothing_is_asked_and_the_run_waits_to_be_tried_again(desk, monkeypatch):  # noqa: F811
    """Redis keeps each connection's request count and circuit for every worker. Without it neither can be kept, so
    the other system isn't asked at all (RECOVERY.md §3). Health still answers, and says why."""
    connection = desk.external(CATEGORY)
    desk.provider.lists["products"][0]["pricing"]["rate"] = "0.031"
    asked, waiting = len(desk.provider.requests), RecordVersion.objects.filter(status="pending").count()
    monkeypatch.setattr(http, "kv", Unreachable())

    made = ok(desk.ask(connection, CATEGORY))["id"]
    sync.run(made)
    run = SyncRun.objects.get(id=made)
    assert (run.status, run.error_code, run.error_message) == ("retrying", "store_unavailable", http.STORE_UNAVAILABLE)
    assert len(desk.provider.requests) == asked and RecordVersion.objects.filter(status="pending").count() == waiting

    report = health(desk)
    shown = next(found for found in report["connections"] if found["id"] == connection)
    # Within the contract: nothing is asked, which is what an open circuit means, and the reason is given.
    assert (shown["circuit"], shown["recentFailures"], shown["state"], shown["problems"]) == ("open", 0, "attention", [http.STORE_UNAVAILABLE])
    tried = ok(desk.maker.send(f"/integrations/connections/{connection}/test"))
    assert (tried["ok"], tried["code"]) == (False, "store_unavailable") and len(desk.provider.requests) == asked

    # Back again: the same run, tried again when it is due, takes the change.
    monkeypatch.undo()
    SyncRun.objects.filter(id=made).update(next_attempt_at=timezone.now())
    sync.run(made)
    run = SyncRun.objects.get(id=made)
    assert (run.status, run.attempt) == ("succeeded", 2) and RecordVersion.objects.filter(status="pending").count() == waiting + 1
    assert next(found for found in health(desk)["connections"] if found["id"] == connection)["circuit"] == "closed"
