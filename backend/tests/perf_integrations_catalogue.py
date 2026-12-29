"""Timing of the configuration in force and of GET /api/v1/products at realistic catalogue sizes, on one thread and on
eight at once (docs/integrations/PERFORMANCE.md). Not collected with the suite (its name doesn't start with test_):
timings depend on the machine, so nothing here asserts a duration. Run it by its path, from backend/, against a
parity stack's services:

    python -m pytest tests/perf_integrations_catalogue.py -p no:cacheprovider -s -q

The number of queries, which doesn't depend on the machine, is asserted in the suite:
test_integrations_hardening.py::test_reading_the_configuration_takes_the_same_queries_for_any_number_of_products."""
import statistics
import threading
import time

import pytest
from django.core.management import call_command
from django.db import connections
from django.test import Client

from integrations import effective
from workflow.versions import invalidate
from .test_integrations_hardening import catalogue_of

ROUNDS, THREADS, PER_THREAD = 15, 8, 10


def summary(samples):
    samples = sorted(samples)
    p95 = samples[max(0, round(0.95 * len(samples)) - 1)]
    return f"median {statistics.median(samples) * 1000:7.1f} ms  p95 {p95 * 1000:7.1f} ms  max {samples[-1] * 1000:7.1f} ms  (n={len(samples)})"


def timed(action):
    started = time.perf_counter()
    action()
    return time.perf_counter() - started


@pytest.mark.parametrize("count", [50, 200, 500, 1000])
def test_timings(transactional_db, count):
    call_command("ensure_defaults", verbosity=0)
    invalidate()
    catalogue_of(count)

    def build():
        configuration = effective.Configuration()
        assert configuration.catalog["types"]
        assert sum(1 for product in configuration.products if product["id"].startswith("loan-") and product["enabled"]) == count

    client = Client()

    def listed():
        answer = client.get("/api/v1/products")
        assert answer.status_code == 200
        assert sum(1 for product in answer.json()["products"] if product["id"].startswith("loan-")) == count

    listed()  # the first connection and imports
    building = [timed(build) for _ in range(ROUNDS)]
    listing = [timed(listed) for _ in range(ROUNDS)]

    concurrent, errors, lock = [], [], threading.Lock()

    def worker():
        mine = Client()
        try:
            for _ in range(PER_THREAD):
                spent = timed(lambda: mine.get("/api/v1/products"))
                with lock:
                    concurrent.append(spent)
        except Exception as error:  # noqa: BLE001 - reported by the assertion below, never swallowed
            errors.append(repr(error))
        finally:
            connections.close_all()

    threads = [threading.Thread(target=worker) for _ in range(THREADS)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    wall = time.perf_counter() - started
    assert not errors, errors
    print(f"\n[{count:5d} products] Configuration() + catalog : {summary(building)}")
    print(f"[{count:5d} products] GET /products, one thread : {summary(listing)}")
    print(f"[{count:5d} products] GET /products, {THREADS} threads : {summary(concurrent)}  throughput {len(concurrent) / wall:6.1f}/s")
