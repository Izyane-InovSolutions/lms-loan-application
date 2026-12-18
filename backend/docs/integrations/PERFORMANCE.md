# Performance

The acceptance audit's §13 asked for performance at realistic catalogue sizes and under concurrent requests. This is what was measured, what was changed because of it, and what is left.

## 1. How it was measured

- **Where:** one Windows 11 development machine, PostgreSQL 18 and Redis 8 in Docker (an isolated parity stack), and Django's test client in-process. So the time is the backend's own, without a network or a web server.
- **What:** a catalogue of 50, 200, 500 and 1,000 products that exist only in another system. Each has every pricing category (name, rate, amounts, tenures, fee, DSR), stored as a synchronisation leaves them (`catalogue_of` in `tests/test_integrations_hardening.py`).
- **Measured:** building the configuration in force (`Configuration()` with its collateral catalogue), and `GET /api/v1/products`. Each was run 15 times on one thread, then 8 threads made 10 requests each at once.
- **The script** is `tests/perf_integrations_catalogue.py`. It isn't collected with the suite, because timings depend on the machine and nothing in it asserts a duration. Run it by its path: `python -m pytest tests/perf_integrations_catalogue.py -p no:cacheprovider -s -q`.
- **Queries:** `test_reading_the_configuration_takes_the_same_queries_for_any_number_of_products` asserts that a reading takes **8 queries or fewer**, the same for 5 products and for 200. There is no N+1.

## 2. Results

After the changes of §3. Each figure is a median, with the 95th percentile in brackets.

| Products | Building the configuration | `GET /products`, one thread | `GET /products`, 8 threads at once | Throughput, 8 threads |
|---:|---:|---:|---:|---:|
| 50 | 47 ms (58) | 59 ms (78) | 419 ms (525) | 18.8 a second |
| 200 | 126 ms (185) | 174 ms (279) | 1,189 ms (1,447) | 6.7 a second |
| 500 | 292 ms (389) | 369 ms (402) | 2,718 ms (3,254) | 2.9 a second |
| 1,000 | 598 ms (686) | 700 ms (829) | 4,808 ms (5,892) | 1.6 a second |

For comparison, the same before §3:

| Products | Building the configuration | Throughput, 8 threads |
|---:|---:|---:|
| 50 | 56 ms | 16.3 a second |
| 500 | 384 ms | 2.3 a second |
| 1,000 | 823 ms | 1.2 a second |

Runs on this machine vary by up to about 40 %. A later run of the same code gave 415 ms instead of 292 ms at 500 products, on a development machine doing other work. So read these figures as orders of magnitude.

**What it means.** The cost grows in step with the number of products, at about 0.6 ms each, and almost all of it is Python. Eight threads in one process share one interpreter lock, so they queue and don't run in parallel. A deployment scales by gunicorn worker processes, each with its own lock, so throughput there grows with the number of workers. That wasn't measured here.

**Realistic sizes.** A lending institution's catalogue is usually tens of products. At 50, `GET /products` takes about 60 ms. At several hundred it becomes slow.

## 3. What was changed

A profile at 500 products showed where the time went:
- About 6,000 ORM objects built for each reading: 500 products × 6 categories, a record and a version each.
- The product list built twice when products exist only in another system.
- A list of 3,000 record ids sent back to the database for the versions and overrides.

The last two were changed (`integrations/effective.py`), with no change in behaviour:
- **The product list is built once**, with the products only another system has.
- **Versions and overrides are chosen by the database,** with the same record filter as a subquery, instead of a list of ids sent back to it.

The whole suite and the query-count test pass after the change.

## 4. What is left

| Item | Why it wasn't done now | What would be done |
|---|---|---|
| ORM objects for every record and version | The overlay's objects are passed on to the snapshot, the provenance and the override services, which use them in ORM filters. Plain rows there would be a wider change than an audit should make | Load `values()` rows for reading, and fetch model objects only where a service writes |
| No cache across requests | A cache of the configuration must be thrown away on every approval, switch, override, policy change, Settings save and expiry, and when a category becomes too old. Getting one wrong would offer figures that are no longer approved | A cache keyed by a generation number that every one of those writes advances, plus the minute for staleness. It should be added only with tests for each invalidation |
| Not measured: a real web server, several workers, a network, PostgreSQL on its own host | One development machine | A load test on a UAT environment before production ([READINESS.md](READINESS.md)) |

Synchronisation itself runs in Celery, outside requests, and is bounded by `maxRecords` (5,000 by default, at most 20,000) and `maxPages`. Its timing against a real provider can only be measured against that provider.
