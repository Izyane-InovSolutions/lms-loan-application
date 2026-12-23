"""The configuration in force, read the same way by a request and by a background task (Phase 2 §6,
docs/integrations/CONSUMERS.md §6).

A request reads the configuration once (middleware.OneReading). A background task is one operation too: a Celery
worker that prescreens, pre-approves or writes an offer letter must not price with one version of a product and check
with another because a second person approved a new one meanwhile. Tasks that change the configuration themselves
(synchronisation, the tick) read it afresh, as the endpoints that change it do."""
from celery import shared_task

from integrations import effective
from .integration_case import PRICES, desk, provider  # noqa: F401

MEANWHILE = []  # what somebody else does between a task's two readings
SEEN = {}


def reads_twice(key):
    first = effective.today().product("personal")["interestRate"]
    for step in MEANWHILE:
        step()
    SEEN[key] = (first, effective.products_in_force()[0]["interestRate"], effective.today().product("personal")["interestRate"])


@shared_task(name="los.tests.reads_the_rate_twice")
def a_task(key):
    reads_twice(key)


@shared_task(name="los.integrations.tests_reads_the_rate_twice")
def a_task_that_changes_the_configuration(key):
    reads_twice(key)


def test_a_background_task_reads_the_configuration_once_as_a_request_does(desk):  # noqa: F811
    id = desk.external(*PRICES)
    desk.provider.lists["products"][0].update(pricing={"rate": "3"}, rev=2)
    desk.sync(id, "interest_rates")
    MEANWHILE[:] = [lambda: desk.approve("interest_rates")]  # a second person, in a request of their own
    try:
        result = a_task.apply(args=["task"])  # through Celery's tracer, as a worker runs it
        assert result.successful(), result.traceback
        assert SEEN["task"] == (0.025, 0.025, 0.025)  # the reading it started with, throughout
        assert effective.READING.get() is None  # and nothing left behind for whatever runs next
        assert effective.today().product("personal")["interestRate"] == 0.03  # the next operation sees the approval

        # Synchronisation and the tick change the configuration, so they read it afresh each time.
        desk.provider.lists["products"][0].update(pricing={"rate": "3.5"}, rev=3)
        desk.sync(id, "interest_rates")
        result = a_task_that_changes_the_configuration.apply(args=["changing"])
        assert result.successful(), result.traceback
        assert SEEN["changing"] == (0.03, 0.035, 0.035)
    finally:
        MEANWHILE.clear()
