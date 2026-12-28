# Infrastructure failure and recovery

What happens to configuration from other systems when PostgreSQL, Redis, a Celery worker or the other system fails for real, and how it recovers. This is Phase 2's infrastructure failure report (§4). Earlier tests made the database and Redis *raise* the errors they raise when they go away ([INTEGRITY.md §7](INTEGRITY.md#7-limits-of-what-was-shown), I-19). Here they were stopped, paused, restarted and killed.

## 1. How it was done

- **The drill.** `tests/drill_integrations_infrastructure.py`. It isn't collected by pytest; it is run by its path. It starts its own PostgreSQL 18 and Redis 8 in Docker, configured as `deploy/docker/compose.yaml` configures production's (PostgreSQL on a volume; Redis with an append-only file and `noeviction`). Both are bound to 127.0.0.1, labelled `los.drill=1`, and removed with their volumes at the end.
- **The processes.** Real Celery workers (`celery -A los worker -P solo -Q los`) and a real beat, as separate processes, killed with `TerminateProcess`. The tick is every 5 seconds instead of 60.
- **Isolation.**
  - It reads no `.env` file. It clears every `LOS_`, `DJANGO_`, `DATABASE_`, `REDIS_` and similar variable from its environment, and sets its own, with a random `LOS_SECRETS_KEY`.
  - It touches no other database. No production system or credential was involved.
  - Nothing was deployed, and no live infrastructure was changed.
- **The other system.** The tests' stand-in (`integration_case.Provider`), listing 60 products two to a page, so a full run asks for 30 pages. It follows no vendor's specification.
- **What isn't real** is said in each scenario. Waits the LOS measures in minutes are shortened by moving recorded times back, never by changing the code:
  - a run's 15-minute lease;
  - a message counted as lost after 5 minutes;
  - a retry's back-off;
  - a day without confirmation;
  - since Phase 2, the circuit's 300-second pause.

  The failure itself is real each time.
- **Machine.** One Windows 11 workstation, Docker Desktop, Python 3.12.10. The machine was kept from sleeping during runs (the first attempt was spoiled by sleep: §5).
- **Reproduce:**

  ```
  cd backend
  python tests/drill_integrations_infrastructure.py --out <folder>
  python tests/drill_integrations_infrastructure.py --out <folder> --only redis_down prolonged_outage
  ```

## 2. Results

Two runs on 21 December 2026, from the working tree after Phase 2's changes.

- **The full run:** 11 scenarios passed and 1 failed, in 1,255 s. The failure was the drill's own expectation, not the LOS (§4.1).
- **The second run:** after that expectation was corrected and the health report fixed (§4.2), the three scenarios concerned were run again, after the warm-up. Results are in §2.2. A `throughput` scenario, added for Phase 2 §5, was run on its own afterwards ([PERFORMANCE.md](PERFORMANCE.md)).

### 2.1 The full run

| Scenario | What was done | Outcome | Checks |
|---|---|---|---|
| `warm_up` | A run through a real worker, with nothing failing | Passed | 2 of 2 |
| `worker_killed` | The worker was killed outright on page 3 of a run, and another started | Passed. Nobody took the run back while its lease could still be held. Once the lease ran out, the tick took it back, and it succeeded on attempt 2 | 12 of 12 |
| `delivered_twice_competing_workers` | Three workers, four runs, each task sent twice more (12 deliveries); then six people asked for the same run at once | Passed. Each run ran once (attempt 1), and every record was written once. Deliveries were spread over the workers (20, 3 and 1). One of the six requests made a run; five got 409 `sync_in_progress` | 8 of 8 |
| `postgres_paused` | `docker pause` of PostgreSQL for 20 s on page 3 | Passed. The worker waited, and the run succeeded on attempt 1 | 9 of 9 |
| `postgres_restarted` | PostgreSQL stopped (fast shutdown: every session ended) on page 3, down 15 s, then started on the same volume | Passed. Nothing of the run was written and the worker stayed up. After the lease, the run was taken back and succeeded on attempt 2, on the same worker | 12 of 12 |
| `write_interrupted` | The worker's database connection was ended (`pg_terminate_backend`) while its transaction had written everything and was waiting on its last lock before commit | Passed. PostgreSQL had given the transaction an id (it had written rows). Everything was rolled back: no history, no version. The retry succeeded | 13 of 13 |
| `provider_fails_midway` | The stand-in answered 503 from page 4 of 30 | Passed. What three pages said wasn't written, and nothing on the other 27 was taken as gone. The retry succeeded | 12 of 12 |
| `redis_down` | Redis stopped on page 3 of a run, then started. Then a run was asked for while Redis was down | Passed (§4.2): the run stopped with `store_unavailable`, wrote nothing, and succeeded on attempt 2 once Redis was back. Applicants could read the products throughout. A run asked for while Redis was down was accepted; the request took **17.9 s** (§4.3) | 29 of 29 |
| `redis_restarted` | Redis restarted with a message waiting; then Redis was emptied, as a restart without an append-only file would | Passed. The append-only file kept the message (3 before, 3 after), and the run ran once from it. With the queue lost, the run stayed `queued` until the tick sent it again, and it succeeded on attempt 1 | 20 of 20 |
| `application_restarted` | The worker and beat killed together on page 3, then started again | Passed. The lease was respected; the run succeeded on attempt 2 | 10 of 10 |
| `prolonged_outage` | The stand-in answered 503 through every attempt; the records then went unconfirmed for longer than `maxAgeMinutes`; then the stand-in returned | **Failed, on the drill's expectation** (§4.1). Before that point every check passed: it gave up after 5 attempts; administrators were told; the failure was in the audit trail; nothing in force changed; and the product stopped being offered once its rate was too old | 6 of 6, then a timeout |
| `history_protected` | After everything: an attempt to change an approved version | Passed. 11 approved versions, none lost. No run left open, no advisory lock held. The database refused the change (`los_configuration_fixed`) | 3 of 3 |

Every scenario that changed the rate also checked the same things afterwards:

- one pending version with the new rate, and only one;
- the rate offered still the approved one;
- no record twice, none retired or added;
- every earlier approval unchanged;
- no advisory lock left held;
- each record named once in the run's history;
- 60 records received;
- the new rate offered once a second person approved it.

### 2.2 The second run

After §4.1 and §4.2 were corrected: **4 passed, 0 failed, in 417 s**. Run on 21 December 2026 at 08:56, on fresh containers.

| Scenario | Outcome | Checks |
|---|---|---|
| `warm_up` | Passed | 2 of 2 |
| `redis_down` | Passed. Health answered within its contract while Redis was down (`circuit: open`, `recentFailures: 0`, the reason named). Asking for a run with Redis down again took 17.9 s (§4.3) | 29 of 29 |
| `prolonged_outage` | Passed. It gave up after 5 attempts, and administrators were told. The product stopped being offered once its rate was too old. The circuit was open, and health said so. The new run waited with `circuit_open` and asked nothing. Once the circuit's pause ended, a run succeeded and the product was offered again at the approved rate, with nothing new to approve | 11 of 11 |
| `history_protected` | Passed | 3 of 3 |

Taken together, every scenario has passed on real infrastructure: the 10 that passed in the full run, and the 3 run again here. The `throughput` scenario's measurements are in [PERFORMANCE.md §6](PERFORMANCE.md#6-phase-2-measured-at-100-1000-and-10000).

### 2.3 The final run, on the final code

After Phase 2's last changes to the code (one reading per background task, and the first synchronisation's two queries a record), the whole drill was run once more, with the upgraded packages, on fresh containers: **13 passed, 0 failed, in 1,675 s**, on 21 December 2026 at 13:40. No container was left behind.

| Scenario | Checks | Seconds |
|---|---|---:|
| `warm_up` | 2 of 2 | 1.7 |
| `worker_killed` | 12 of 12 | 105.2 |
| `delivered_twice_competing_workers` | 8 of 8 | 39.3 |
| `postgres_paused` | 9 of 9 | 33.7 |
| `postgres_restarted` | 12 of 12 | 216.6 |
| `write_interrupted` | 13 of 13 | 46.8 |
| `provider_fails_midway` | 12 of 12 | 41.9 |
| `redis_down` | 29 of 29 | 114.3 |
| `redis_restarted` | 20 of 20 | 88.1 |
| `application_restarted` | 10 of 10 | 156.5 |
| `prolonged_outage` | 11 of 11 | 260.7 |
| `throughput` | 4 of 4 | 442.1 |
| `history_protected` | 3 of 3 | 0.2 |

Every scenario passed in one run, on the code proposed for commit.

## 3. What the LOS does, failure by failure

| Failure | What happens | Recovery |
|---|---|---|
| A worker dies mid-run | The run stays `running` under the dead worker's lease. Nothing it retrieved is written: writing is one transaction at the end | The tick takes it back 15 minutes after its last heartbeat (`retrying`, `interrupted`), and any worker retries it |
| A message is delivered twice, or to competing workers | The first claim wins (`UPDATE … WHERE status = 'queued'` with a new lease); the other deliveries find nothing to do | None needed |
| PostgreSQL pauses | The worker's queries wait | It carries on when PostgreSQL answers |
| PostgreSQL restarts | The worker's session is ended mid-transaction, so nothing is written. The run's row still says `running` | After the lease, as for a dead worker |
| The connection ends before commit | PostgreSQL rolls the whole transaction back | The retry writes it once |
| The other system fails part-way | The run is `retrying`, and nothing is written | Back-off of 1, 2, 4 and 8 minutes, up to 5 attempts; then `failed`, and administrators are told |
| The other system is down for long | After 5 failed requests in a row the circuit opens for `circuitOpenSeconds` (300), and nothing is asked. Once records are older than `maxAgeMinutes`, their products stop being offered (or Settings' are, with `use_internal`) | The first run after the circuit closes takes everything again. Products are offered again as soon as it succeeds |
| Redis stops | Nothing is asked of the other system (D-25). A run in progress stops with `store_unavailable`, writes nothing, and is tried again. Applicants are unaffected: what they are offered is read from PostgreSQL | When Redis is back, the run is retried when due |
| Redis restarts with its append-only file | Queued messages survive | None needed |
| Redis loses its data | Queued messages are lost; the runs stay `queued` | The tick sends a message again for any run queued for 5 minutes |
| Worker and beat stop together | As a dead worker, and nothing is scheduled meanwhile | As a dead worker, once they start |

## 4. Findings

### 4.1 The drill's expectation after a long outage (not a defect)

The first run of `prolonged_outage` expected a run to succeed within 150 s of the stand-in returning. But five failures in a row had opened the circuit, as designed. The new run was told `circuit_open` and set to retry after 300 s, so the wait timed out.

The scenario now checks three things before it waits for the new run:

1. the circuit is open, and health says so;
2. the new run waits with `circuit_open`, and asks nothing;
3. after that, it ends the circuit's pause early, as its own expiry would (the only part that isn't real).

### 4.2 The health report while Redis is down (fixed in Phase 2)

At first, the health report gave `circuit: unknown` and `recentFailures: null` while Redis was down. The contract allows neither (`openapi.integrations.yaml`: `circuit` is `open` or `closed`, and `recentFailures` is an integer).

It now gives `open`, which is what the LOS does then (it asks nothing), and `0`, and names the problem (D-28). The drill and `test_integrations_monitoring.py` check the corrected answer. Adding `unknown` would change the contract, so it is left for approval (B-15).

### 4.3 Asking for a run while Redis is down takes about 18 seconds (not changed)

With the broker unreachable, Celery retries publishing the message: 4 attempts, each with a 5-second connection timeout (`CELERY_TASK_PUBLISH_RETRY_POLICY`, `socket_connect_timeout`). Then `core/after.dispatch` runs the task in a thread of the web process, as Node did. The run is accepted, stops at once with `store_unavailable`, and is retried later. So the request succeeds, but takes about 18 s.

This is the platform's dispatch, shared by every background task of the LOS, not something of the integrations. Changing it would change every other task's behaviour during an outage, so it is recorded as I-24 rather than changed.

### 4.4 Lock waits are where they should be

`write_interrupted` held the lock a run takes last (its category's sync state). The worker was found waiting on exactly that lock, with a transaction id, having written everything else. Ending its connection rolled it all back.

The drill reads `pg_stat_activity` and `pg_blocking_pids` after `pg_stat_clear_snapshot()`, because inside a transaction PostgreSQL otherwise shows the first snapshot it took. That was the cause of the drill's own early timeouts, not of the LOS.

## 5. Problems met while running it

- **The machine slept** during one early run, which made a 150-second wait come out negative. Runs since are wrapped in a small helper that keeps Windows awake (`SetThreadExecutionState`), outside the repository.
- **A failed scenario left a run open**, which made every later one fail with 409 `sync_in_progress`. After a failed scenario, the drill now gives its runs a minute to end, then ends any still open itself, says so, and never counts it as the LOS's doing (`reset_open_runs`).

## 6. Evidence

- **The full run:** `drill.json` (every check, note and timing) and `console.txt`, with each worker's and beat's log, in the run's output folder. On the machine that ran it: `%TEMP%\claude\s\779342740461\scratchpad\phase2\infra\final`. Those files are outside the repository and will not survive a cleanup of that folder. The drill writes the same evidence wherever it is run.
- **The second run:** `…\phase2\infra\final2` and `…\phase2\infra\throughput`.
- **Containers:** none left after either run (`docker ps -a --filter label=los.drill=1` is empty).

## 7. Limits

- **One machine, one PostgreSQL and one Redis.** No network partition between workers was caused, no replica or failover, and no Redis cluster or Sentinel. A staging cluster is still the place for those (I-19, now partly resolved).
- **The other system is a stand-in.** How a real LMS or core banking system fails is unknown until one is connected (I-1).
- **Backdated times** stand in for waits of minutes, as §1 says. Each is the LOS's own reading of a time it recorded; the code was never changed to shorten one.
