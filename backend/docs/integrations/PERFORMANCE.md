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

## 5. Phase 2: what was measured

Phase 2 §5 asked for synchronisation and reading at 100, 1,000, 10,000 and, where practical, 50,000 records. It asked for time, queries, processor, memory, database connections, Celery throughput, queue depth, lock contention and concurrency, and for measured figures to be kept apart from projected ones. Two scripts did it, on the same machine as §1–2 (one Windows 11 development machine, PostgreSQL 18 and Redis 8 in Docker on that machine). Neither is collected with the suite, and neither asserts a duration: each asserts only that the work came out right.

| Script | What it drives | What it measures |
|---|---|---|
| `tests/perf_integrations_load.py` | The real synchronisation (`sync.run`), the real endpoints through Django's test client, and the tests' stand-in system in the same process, at 100, 1,000 and 10,000 products | A full synchronisation that finds everything new, one that finds nothing changed, and one asking only for what changed (1 %): time, processor time, every query, and the most memory Python held. Approving every version through `POST /integrations/versions/decisions`, 500 at a time. Building the configuration in force. `GET /api/v1/products` on one thread, on eight, and on eight while a synchronisation writes and a second person approves, with the most database connections open and whether any advisory lock is left held. At 50,000: that the run is refused before everything is read |
| `tests/drill_integrations_infrastructure.py`, scenario `throughput` | Real Celery workers (`--pool=solo`) and beat, against PostgreSQL and Redis in disposable containers ([RECOVERY.md](RECOVERY.md)) | Eight connections each asked for a full run of 60 records at once: by one worker, then by three. Runs a minute, the deepest the `los` queue got, the most database connections, and the most lock requests waiting at once (`pg_locks` where not granted) |

**What these figures are not.** They come from one machine with everything on it, the stand-in answering at once, and Django's test client rather than a web server. They show how the cost grows and where it goes. They aren't what a deployment will see, and nothing here is a projection unless it says so.

## 6. Phase 2: measured at 100, 1,000 and 10,000

Measured on 21 December 2026, on the code as it is now (after §6.3). Evidence: `…\phase2\perf\load-after.txt`, `ab-10000.txt` and `load-before.txt`, and `…\phase2\infra\throughput\drill.json`, in the Phase 2 scratch folder. Every run passed: the script checks that each step came out right (all records new, all unchanged, exactly the changed ones modified, every version approved, every product offered, no advisory lock left held).

### 6.1 Synchronisation and approval

| Records | First synchronisation (all new) | Nothing changed | Changes only (1 % changed) | Approving every version, 500 a request | Most memory Python held |
|---:|---:|---:|---:|---:|---:|
| 100 | 0.69 s, 234 queries | 0.32 s, 127 queries | 0.10 s, 40 queries | 1.43 s (1 request) | 0.7 MB |
| 1,000 | 6.89 s, 2,040 queries | 2.74 s, 1,033 queries | 0.41 s, 85 queries | 15.1 s (2 requests, 6.5 and 8.6 s) | 5.0 MB |
| 10,000 | 49.2 s, 20,103 queries | 28.8 s, 10,080 queries | 2.70 s, 539 queries | 141.9 s (20 requests, 5.1 to 8.8 s each) | 48.6 MB |

Processor time was between 36 and 68 % of each figure, and 41 to 47 % of most; the rest was mostly waiting on PostgreSQL, about 1.4 ms a query on this machine (Docker on Windows).

- **The cost is linear in the records.** A first synchronisation costs two queries a record (§6.3), one with nothing changed costs one (each record's sighting is written). Changes only costs what changed, plus a constant.
- **Approval doesn't slow down as more is approved.** Each request of 500 took between 5.1 and 8.8 s at 10,000, the first no faster than the last. A profile of one request found six queries a version (the approved version it follows, the decision, the category's source, open conflicts, the record, and the audit entry), and the same 7.3 to 7.7 s with 1,000 or 10,000 waiting and with 9,500 already approved.
- **Memory grows with what one run holds**, about 5 KB a record: the records of the category, and what was received. At the most a connection may take (20,000), that is about 100 MB in the worker. *Projected from the measured line, not measured.*

### 6.2 More than a connection may take: 50,000

`maxRecords` is at most 20,000 (§4). A synchronisation of a source with 50,000 is **refused** (`failed`, `too_many_records`) after 21 pages of 1,000, without the rest being asked for: 17.8 s, 42 queries, 21.7 MB at most, and **nothing written**. Almost all of the 17.8 s is the in-process stand-in producing and parsing 21,000 records' JSON. So 50,000 isn't "slow": it is refused by design, before it is read, and before anything changes.

### 6.3 What was changed: a first synchronisation, 50,103 queries to 20,103

A first synchronisation made five queries a new record: insert the record, then, for its first version, mark any waiting version replaced, find the highest number, find the approved version, and insert. A record created a moment earlier in the same transaction has no versions, so the middle three can't find anything. `file_version(first=True)`, from `Intake.add` only, skips them. The version is what it was (number 1, waiting, every value a change from nothing); `test_each_record_a_first_synchronisation_brings_costs_two_queries` checks both that and the count, and fails if the change is undone.

Measured the same way, one after the other, on a flushed database each time:

| 10,000 new records | Time | Processor | Queries |
|---|---:|---:|---:|
| Without the change | 102.6 s | 49.8 s | 50,103 |
| With it | 41.9 s | 18.9 s | 20,103 |

The first run of the script, before the change, reported 161.8 s. That figure isn't comparable: it counted queries with Django's debugging cursor, which formats every statement and costs processor time of its own. The script now counts with an execute wrapper, which also counts past the 9,000 queries Django's log keeps. That run's approval figure (315.8 s for 10,000) has the same cause; approval wasn't changed.

### 6.4 Reading: the configuration in force and the product list

| Products | Building the configuration in force | `GET /products`, one thread | 8 threads at once | 8 threads while a synchronisation writes and a second person approves | Database connections, most |
|---:|---:|---:|---:|---:|---:|
| 100 | 0.13 s, 5 queries | 97 ms (157) | 1.0 s (1.4), 7.5 a second | 0.8 s (1.0), 9.3 a second | 9; 10 while writing |
| 1,000 | 0.85 s, 5 queries | 869 ms (1,144) | 7.5 s (9.9), 1.0 a second | 7.0 s (9.8), 1.1 a second | 9; 10 |
| 10,000 | 6.58 s, 5 queries | 8.1 s (8.3) | 57 s (61), 0.1 a second | 57 s (65), 0.1 a second | 9; 10 |

Medians, with the 95th percentile in brackets.

- **The number of queries doesn't grow** (5, at every size), as `test_reading_the_configuration_takes_the_same_queries_for_any_number_of_products` asserts. The time does, at 0.8 to 1 ms a product, and is almost all Python (§3, §4).
- **Writing doesn't hold readers up.** With a synchronisation writing and approvals being made, readers were no slower: PostgreSQL's readers don't wait for writers, and the advisory lock a run holds is only taken by other runs of the same connection and category.
- **Eight threads in one process are no faster than one**, because of Python's interpreter lock (§2). A deployment's throughput comes from worker processes; that wasn't measured here.
- **I-6 is unchanged, and stays outstanding.** A catalogue of tens of products, which is what lending institutions have, is listed in well under 100 ms. At 1,000 products the list takes about 0.9 s, and at 10,000 about 8 s, which no one could use. Making it faster means the wider change of §4 (rows instead of ORM objects) or a cache, and Phase 2 §6 allows a cache only if it is provably safe. Neither is justified by a realistic catalogue, so neither was done ([CONSUMERS.md §6](CONSUMERS.md#6-phase-2-how-the-configuration-in-force-is-resolved)).

### 6.5 Celery: throughput, queue depth, connections and lock waits

From the drill's `throughput` scenario, with real workers (`--pool=solo`), beat, PostgreSQL and Redis in containers ([RECOVERY.md](RECOVERY.md)). Eight connections each asked for a full run of 60 records at once:

| Round | Runs | Time | Runs a minute | Queue, deepest | Database connections, most | Lock requests waiting, most |
|---|---:|---:|---:|---:|---:|---:|
| First retrieval, one worker | 8 | 40.3 s | 12 | 8 | 2 | 0 |
| Nothing changed, one worker | 8 | 14.9 s | 32 | 17 | 2 | 0 |
| Nothing changed, three workers | 8 | 6.4 s | 75 | 6 | 4 | 0 |

- Each run took 0.83 to 2.67 s; asking for all eight took 265 to 484 ms. Every run succeeded once, and none was run twice.
- Three workers took 0.43 of the time one did. Runs for different connections don't wait for each other; two runs for the same connection and category can't both run (the advisory lock and the index on open runs; [INTEGRITY.md](INTEGRITY.md)).
- The queue's depth includes beat's ticks and the notices a run sends, not only runs.
- **Run again inside the whole drill** on the final code ([RECOVERY.md §2.3](RECOVERY.md#23-the-final-run-on-the-final-code)), after eleven other scenarios had left messages behind, the same rounds gave 8 runs in 131.7 s (4 a minute, queue at most 26), 41.8 s (11 a minute, queue 38) and, with three workers, 9.7 s (50 a minute, queue 5), with at most 2, 2 and 4 database connections and no lock request waiting. Every run again succeeded once. The table above is the run on its own; the difference shows how much a busier queue and machine change throughput on one development machine, which is why a staging cluster is still needed (I-18).

### 6.6 Projected, not measured

These follow from the measured lines above. They are estimates for planning, not results.

| What | Projection | From |
|---|---|---|
| A first synchronisation of 20,000 (the most a connection may take) | About 1.5 minutes, about 100 MB in the worker | §6.1 and §6.3, linear |
| A scheduled full synchronisation of 20,000 with nothing changed | About 1 minute | §6.1 |
| How long a run may take | Well within the worker's 12-minute time limit and the 15-minute lease | §6.1, [OPERATIONS.md](OPERATIONS.md) |

What a real provider adds (its own response time, network, pages) can only be measured against it (I-1), and a staging cluster with the institution's catalogue is still needed (I-18).
