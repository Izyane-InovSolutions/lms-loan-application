# Monitoring configuration from other systems

What an administrator or an operations team can see of the integration framework, where each item is, what should raise an alert, and what is never shown. This is Phase 2's monitoring guide (§11). The day-to-day "what to do when" table is in [OPERATIONS.md](OPERATIONS.md#when-something-goes-wrong). How each failure was caused on real infrastructure is in [RECOVERY.md](RECOVERY.md).

## 1. Where to look

| Source | Who can read it | What it is for |
|---|---|---|
| `GET /api/v1/integrations/health` | `integrations.view` | One answer with every item below. Poll it from the monitoring system, signed in as a member of staff who holds `integrations.view` and nothing else |
| `GET /api/v1/integrations/sources` | `integrations.view` | Which system each of the 24 categories comes from now, and its policy |
| `GET /api/v1/integrations/syncs`, `…/syncs/{id}` | `integrations.view` | Each run: its status, attempt, error code, counts, and what it found about each record (in pages, on the run itself) |
| The application log | Whoever runs the servers | One JSON line per request to another system and per run (§4) |
| `audit_log`, actions `integrations.*` | Auditors, through the existing audit endpoints | Every proposal, decision, test, credential change (names only), run, match, override and expiry |
| The bell and email | People with `integrations.approve` or `integrations.manage` | New versions to approve; failed retrievals, invalid records, conflicts, stale records and applications filed outside this backend. Each at most once every `notifications.repeatHours` (24) |

## 2. What the health report shows

The report's `status` is the worst of its parts: `ok`, `attention` or `failing`. Each part has its own `state` and `problems`, in plain words.

| What §11 asks to see | Where in the report | When it is a problem |
|---|---|---|
| Provider availability | `connections[].lastTestOk`, `lastTestAt`, `circuit`, `recentFailures`; `categories[].failures` | `circuit` is `open`; a category's last runs failed |
| Last successful synchronisation | `categories[].lastSuccessAt`, `ageMinutes`, `nextDueAt` | Never, by itself: see staleness |
| Stale configuration | `categories[].staleRecords`, compared with `maxAgeMinutes`; `productsNotOffered[].problems` with `stale` | Any stale record makes the category `failing`, and its products are no longer offered (or Settings' are, with `whenUnavailable: use_internal`) |
| Pending approvals | `work.versionsToApprove`, `work.changesToDecide`, `work.openConflicts` | Counts only. How long is too long is the institution's call (§3) |
| Validation failures | `work.invalidRecords`; a category's problem "N records in the last synchronisation could not be used" | The last run was `partial` |
| Invalid mappings | A category's problem "The last synchronisation could use none of the N records it received. Check the mapping."; `work.recordsToMatch` | The last run failed with `all_invalid`. Records waiting to be matched aren't offered |
| Open circuit breakers | `connections[].circuit` = `open` | After `circuitFailures` (5) failed requests in a row, for `circuitOpenSeconds` (300) |
| Stuck synchronisations | `categories[].running`; the problems "A synchronisation has given no sign of life for N minutes…" and "A synchronisation has waited N minutes for a worker…" | Running and silent for longer than `CELERY_TASK_TIME_LIMIT` (12 minutes), or queued for 10 minutes. The tick takes a silent run back 15 minutes (`LEASE`) after its last sign |
| Retry exhaustion | The problem "The last synchronisation gave up after N attempts: …" | The run `failed`, after up to 5 attempts (`MOST_ATTEMPTS`) or at once for an error that retrying can't mend |
| The authoritative source of each category | `categories[].connection` (the connection's key) and `mode` (`internal`, `lms`, `core_banking` or `hybrid`) | A category absent from `categories` is the LOS's own. `GET /integrations/sources` lists all 24 |
| The scheduler | `scheduler.lastRunAt`, `scheduler.state` | `failing` when a category has a schedule and nothing has been scheduled for five minutes |
| Applications filed outside this backend | `unrecordedApplications` | `failing` as soon as one exists ([CUTOVER.md](CUTOVER.md)) |
| Redis unreachable | The connection problem "This server's shared store (Redis) can't be reached, so the connection's limits can't be kept. Nothing was asked." | Phase 2. While Redis can't be read, `circuit` is given as `open` and `recentFailures` as `0`, because nothing is asked of the other system and its failures can't be counted (§5) |
| Client certificates | `connections[].certificateExpiresAt` | `attention` within 30 days; `failing` once expired |
| Products not offered | `productsNotOffered[]`, each with its problems | Any |

Tests: `tests/test_integrations_monitoring.py` (stuck, unstarted, retries exhausted, all invalid, partial, Redis unreachable), and the health checks in `test_integrations_flow.py`, `_resilience.py` and `_hardening.py`.

## 3. Alerts

The thresholds below are a starting point for operations, not an institutional policy. The institution sets how long approvals may wait, because that depends on who approves and when they work.

| Severity | Condition | Why |
|---|---|---|
| Page | `status` is `failing` | Something is no longer offered, a certificate has expired, the scheduler is down, or an application was filed without its configuration |
| Page | The health endpoint itself fails or takes more than 10 seconds, twice in a row | The API or its database isn't answering |
| Page | A connection has the Redis problem for more than 2 polls | Every synchronisation is waiting; products become stale after `maxAgeMinutes` |
| Warn | `status` is `attention` for more than 15 minutes | Something needs a person but nothing has stopped yet |
| Warn | `circuit` is `open` on two polls 5 minutes apart | Their system kept failing after the breaker let requests through again |
| Warn | A category's `ageMinutes` is more than half its `maxAgeMinutes` | Time to act before its products stop being offered |
| Warn | Any "no sign of life", "waited for a worker" or "gave up after" problem | A worker stopped, the queue isn't consumed, or retries are exhausted |
| Warn | `certificateExpiresAt` within 30 days | Renew it with the other system's owner |
| Ticket | `versionsToApprove`, `changesToDecide` or `openConflicts` above zero for longer than the institution allows | Changes at the source aren't in force until decided |
| Ticket | `recordsToMatch` or `invalidRecords` above zero | Records the LOS can't use yet |

From the log (§4): alert when the share of `integration_request` lines whose outcome isn't `2xx` exceeds 20 % over 15 minutes for one connection, or when any `integration_sync` line has the outcome `failed`.

## 4. Logs

Two kinds of structured line, one JSON object each:

```
{"event":"integration_request","connection":"lms","method":"GET","outcome":"200","ms":31,"requestId":"…"}
{"event":"integration_sync","run":"…","connection":"lms","category":"interest_rates","kind":"full","outcome":"succeeded","ms":84}
```

and `{"event":"integration_sync","run":"…","outcome":"lease_lost"}` when a worker finds its run was taken back. An error in our own code during a run is logged with its traceback (`[integrations] run … failed`) and reported to the error log as "TypeName in a synchronisation", with the run's id only.

The `requestId` is sent as `X-Request-ID`, so the other system's owner can find the same request.

## 5. What is never shown

- **No credential.** The health report, the run endpoints and the log give a connection's key and name, never its address's query, its headers, its secrets or a token. Credentials appear in API answers only as the names of the secrets that are set ([SECURITY.md](SECURITY.md)).
- **No payload.** No answer of the other system is shown or logged. A run's items give what the LOS made of each record, after mapping. An error message is one of the LOS's own (`integrations/providers/base.py`), never the other system's text.
- **No guess presented as a fact.** While Redis can't be reached, the circuit and failure count can't be read. The contract allows `circuit` to be only `open` or `closed`, and `recentFailures` to be an integer. So the report says `open`, which is what the LOS does (it asks nothing), gives `0`, and names the problem. Adding a value `unknown` would change the contract, and is left for approval ([API-PRESERVATION.md](API-PRESERVATION.md)).
