# Deployment and operations

What whoever runs the servers needs: the settings, the migration, routing, what to watch, what to do when something goes wrong, and how to roll back. The general deployment guides are [../DEPLOY-LINUX-DJANGO.md](../DEPLOY-LINUX-DJANGO.md) and [../DEPLOY-DOCKER-DJANGO.md](../DEPLOY-DOCKER-DJANGO.md).

## Settings

| Variable | Default | Means |
|---|---|---|
| `LOS_INTEGRATIONS_SECONDS` | `60` (at least 5) | How often Celery beat sends `los.integrations.tick`. It does nothing while every category is internal |
| `LOS_CURRENCY` | `ZMW` | The currency this LOS lends in. A product from another system in any other currency is never offered |
| `LOS_INTEGRATION_PRIVATE_HOSTS` | empty | Host names, separated by commas, that a connection may reach on a private network. List hosts, not networks. Cloud metadata and link-local addresses stay out of reach even for these. Outside production, plain `http` is allowed to these hosts only |
| `LOS_INTEGRATION_EXTRA_ADAPTERS` | empty | Dotted paths of further adapter classes, separated by commas ([PROVIDER-ONBOARDING.md §5](PROVIDER-ONBOARDING.md#5-a-protocol-that-isnt-rest-or-soap)) |

It also relies on settings that exist already:

- `LOS_SECRETS_KEY` encrypts every credential. Changing it means entering every connection's credentials again.
- `IS_PRODUCTION`: a production LOS speaks only `https`, and switches only to connections whose environment is `production`.
- Redis holds circuit breakers, rate limits, cached access tokens (encrypted) and the schedule's lock.
- `CELERY_TASK_TIME_LIMIT` (12 minutes) must stay below the 15-minute lease of a run (`integrations/sync.py` `LEASE`).

## Deploying

1. **Migrate.** `python manage.py migrate` applies `integrations.0001_initial` after `db.0003_buyout_controls`. It adds 14 tables, their indexes and constraints, five triggers and one function (`los_configuration_fixed`; `los_added_only` exists already). It doesn't change any of Node's tables. It reverses cleanly (`migrate integrations zero`), which `tests/test_db_schema.py` checks.
2. **Restart all three:** the API (`los-api`), the worker (`los-worker`) and beat (`los-beat`), or `api`, `worker` and `beat` in Docker. The tasks are `los.integrations.synchronise` and `los.integrations.tick`, on the default queue `los`, which the worker already consumes. Run exactly one beat, as before.
3. **Routing.** These paths must go to Django. Node has none of them, and a switch is refused while any route is served elsewhere.

   | Path | nginx / Caddy group |
   |---|---|
   | `/api/v1/integrations/*` | `default` (`rest`) |
   | `/api/v1/products/{id}/configuration` | `default` (`rest`). The `cases` group matches only `/api/v1/products` exactly |
   | `/api/v1/applications/{id}/configuration`, `…/amendments` | `cases` |

   With every group on `los_django` (the shipped `los-routes.conf`), nothing needs changing.
4. **Outbound network.** The LOS calls the other system's address from the worker and from the API (connection tests and previews). Open that address on the firewall, and give the other system's owner the addresses it calls from if they keep an allow-list.

Nothing is connected or switched by deploying. Every category stays internal until administrators connect a system and two people approve a switch ([ADMIN-GUIDE.md](ADMIN-GUIDE.md)).

## Watching

- **`GET /integrations/health`** (permission `integrations.view`). `status` is `ok`, `attention` or `failing`. It is `failing` when:
  - records are too old to rely on;
  - a category is suspended;
  - a client certificate has expired;
  - a schedule exists but nothing has been scheduled for five minutes (beat or the worker isn't running).

  It shows statuses, times and counts only.
- **Logs.** One JSON line for each request to another system and for each run:
  - `{"event":"integration_request","connection":"lms","method":"GET","outcome":"200","ms":31,"requestId":"…"}`
  - `{"event":"integration_sync","run":"…","connection":"lms","category":"interest_rates","kind":"full","outcome":"succeeded","ms":84}`

  No address query, answer or credential is logged. The `requestId` is sent as `X-Request-ID`, so the other system's owner can find the same request.
- **The audit trail** (`audit_log`, action `integrations.*`) has every proposal, decision, test, credential change (names only), run, match, override and expiry.
- **People are told** in the bell (and by email where staff emails are on):
  - approvers, about new versions;
  - managers, about failed retrievals, invalid records, conflicts and stale records.

  Each failure is told at most once every `notifications.repeatHours` (24).

## When something goes wrong

| What you see | What it means | What to do |
|---|---|---|
| Runs `retrying` with `provider_error`, `timeout` or `unreachable` | Their system is down or slow | Nothing at once. What was approved stays in use, and runs are tried after 1, 2, 4 and 8 minutes. After `circuitFailures` (5) failed requests in a row, a connection is left alone for `circuitOpenSeconds` (300). Tell their owner, with the `requestId` from the log |
| Runs `failed` with `not_authorised` | Their system refused our credentials | Get new credentials, enter them (`PUT …/credentials`), test, and have the connection approved again |
| Products in `productsNotOffered` with `stale` | Nothing has confirmed them for `maxAgeMinutes` | Fix retrieval, then run a full synchronisation. They are offered again as soon as it succeeds. If the business needs them offered meanwhile, an administrator can propose `whenUnavailable: use_internal`, which a second person approves |
| A run `failed` with `empty_answer` or `too_many_losses` | Their list is empty, or shrank by more than allowed | Ask their owner whether it is real. If it is, somebody with `integrations.approve` starts a run with `acceptLosses` |
| Runs `partial`, or records `invalid` | Some records don't fit the mapping | Look at the run's items. Correct the mapping (a new draft, published by a second person), or ask their owner to correct the data |
| A run `running` for a long time | A worker died | After 15 minutes without a heartbeat the schedule starts it again. To stop it sooner: `POST /integrations/syncs/{id}/cancellation` |
| A wrong value approved | Somebody approved what they shouldn't have | Suspend the record or the category (`…/suspension`), which takes effect at once. Then reject the next version or override the value. Cases already filed keep what they were filed with |
| The scheduler `failing` in health | Beat or the worker isn't running | Start them. Due runs start at the next tick |

## Rolling back

- **One category:** `POST /integrations/sources/{category}/rollback` (approved by a second person) goes back to the source before, usually the LOS. Filed cases keep their snapshots.
- **Code, before anything was switched:** deploy the previous version. Then `migrate integrations zero` removes the tables, or leave them, since nothing reads them. The reversal is refused, before anything is dropped, while any application keeps the configuration it was made under (0001) or any category limits its overrides to named fields (0002): dropping either would change a decision already taken ([DECISIONS.md D-23](DECISIONS.md#d-23-migrations-that-would-lose-a-decision-cant-be-reversed)).
- **Code, after categories were switched:** roll every category back to the LOS first and check `GET /integrations/sources` says `internal` everywhere. Only then deploy the previous version. Otherwise the previous code would read Settings at once, and every external value would stop applying without anybody approving it. Removing the tables also removes each case's snapshot, so cases would follow Settings again. Keep the tables unless the owner decides otherwise.

## Data kept

Everything is kept, except what a run found about each record (`integration_sync_items`), which is deleted after `history.itemDays` (90 days) by the daily part of the schedule. Versions, changes, snapshots and application configurations are never deleted. They are in the normal database backup.
