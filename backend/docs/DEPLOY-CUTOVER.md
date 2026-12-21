# Cutting production over from Node to Django

> **Note (15 December 2026).** This runbook describes the cut-over from Node to Django on a live
> site, with both backends running side by side. It must be done before branch
> `chore/remove-node` lands, because that branch removes Node and the side-by-side setup. Follow
> it from commit `6bf11c9`, where its commands and the guides it links still describe that setup.

This is the runbook for moving a live LOS site from the Node backend to the Django backend.
It is for the owner, who approves the cut-over, and for the operator, who carries it out.

The steps work for both self-hosted layouts:

- Docker: see [DEPLOY-DOCKER-DJANGO.md](DEPLOY-DOCKER-DJANGO.md).
- Linux/systemd: see [DEPLOY-LINUX-DJANGO.md](DEPLOY-LINUX-DJANGO.md).

Nothing here happens automatically. Each step that touches production says so.
Node stays installed throughout, and for at least two weeks afterwards (see [NODE-RETIREMENT.md](NODE-RETIREMENT.md)).

## How the move works

- **Shared state:** Node and Django share one Postgres database, one Redis and one documents folder. Either backend can serve any request at any moment.
- **Route groups:** the proxy (nginx on Linux, the Caddy edge on Docker) sends each API *route group* to one backend.
  - The groups are `auth`, `cases`, `workflow`, `settings`, `partners`, `cron` and `default`.
  - They move one at a time and can move back one at a time.
  - A move is a proxy reload, so no request is dropped.
- **No database rollback needed:** Django's migrations add only their own bookkeeping tables (`django_migrations`, `django_content_type`) and, for loan buyouts ([loan-buyouts.md](loan-buyouts.md)), eleven empty tables and one trigger on `applications`. The trigger does nothing for a normal loan. They change no existing LOS column, row or Drizzle record.
- **Keep loan buyouts switched off during the move.** Node doesn't know about their checks. The system refuses to switch them on until every route group, the worker and the schedule are on Django and Node has run no daily work for two days. [LOAN_BUYOUT_RELEASE_CHECKLIST.md](LOAN_BUYOUT_RELEASE_CHECKLIST.md) has the steps.
- **One daily run:** the daily maintenance run is guarded by a Redis lock for each day (`los:cron:daily:<date>`). During the move, Node's scheduler and Django's beat never both run it.

## 0. Approval (owner)

The cut-over needs the owner's explicit, written go-ahead: a dated message naming the date and the layout (Docker or Linux).
Without it, stop after step 2.

**Where production runs today.** The GitHub deployment records show Vercel's Git integration (`vercel[bot]`) is connected:

- **Production:** a deployment for every change to `main`. The latest at the time of writing was `19a394c` on 2 December 2026, the merge of PR #64.
- **Preview:** a deployment for other branches.

So a merge to `main` deploys production, outside GitHub Actions; never merge this work without the go-ahead. Whether a self-hosted copy runs as well is not recorded in the repository; the owner confirms it.

**Recommended route.** Django does not run on Vercel (owner decision #4: self-hosted only), so there is no in-place cut-over from Vercel. In order:

1. **Self-host Node first, unchanged.** Use the Docker layout (recommended) or Linux, and move the data across:
   - the database, with a `pg_dump` from Vercel's Postgres restored into the stack's Postgres;
   - the stored documents, keeping their pathnames;
   - Vercel KV, which can be left behind: every key Node writes expires (codes, rate limits, caches, document-analysis results, the daily lock). Losing them costs at most a re-sent code or a repeated analysis.

   Then point the domain at the new stack, and run it for a while. This step is the owner's decision. It is not covered by this runbook, and nothing in this branch does it.
2. **Cut Node over to Django** with this runbook:
   - Docker: the compose override with route groups at the edge, rehearsed end to end with the rollbacks (`backend/deploy/rehearsal/docker.sh`).
   - Linux: `install-django.sh`, rehearsed on Ubuntu 24.04 in a disposable systemd container.
3. **After that, the owner decides what happens to the Vercel project.** That includes disconnecting its Git integration so `main` no longer deploys there. `vercel.json` stays in the repository until Node retirement (NODE-RETIREMENT.md).

Before approving, the owner reviews this evidence:

| Evidence | Where | Expected |
|---|---|---|
| Parity suite, Node vs Django, run twice | `backend/parity` (`stack.sh test`) | 1,049 passed and 1 skipped each time: 965 on ordinary stacks, and on a `PARITY_ZRA_UAT=1` stack 20 marked `demo` and 64 ZRA UAT |
| Django unit suite | `pytest` in `backend` | all passed |
| API schema | `manage.py spectacular --validate --fail-on-warn` and `manage.py contract_diff` | no warnings; "The served schema matches the contract." (169 operations, and 38 only Django has: #20 and loan buyouts) |
| Takeover rehearsal on a database filled by Node | `backend/deploy/rehearsal/takeover.sh` | passed, again on 17 December with the loan buyout tables: only they, their trigger and Django's bookkeeping added, 0 LOS rows changed, Drizzle unchanged |
| Celery rehearsal | `backend/deploy/rehearsal/celery.sh` | all PASS: 13 follow-ups, unsafe payloads refused, one maintenance run across two workers, fallback without Redis |
| Docker cut-over rehearsal | `backend/deploy/rehearsal/docker.sh` (disposable `los-rehearsal` project) | passed. Covers: Node stack, then the edge with all groups on Node, then all on Django (ETag/304, page `no-cache`), shared sessions, one maintenance run across Node and beat, a one-group rollback and a full rollback. Also, with `LOS_DEMO_ENABLED=true`: Django refuses Node's sample administrator, shows the API docs to administrators only, and won't start in an unnamed or contradictory environment. |
| Production-copy rehearsal (step 2) | `backend/deploy/rehearsal/.run/<time>/` | passed, with every `REVIEW` line explained |
| CI | the `django` job in `.github/workflows/ci.yml` | green |

The owner also confirms these behaviour decisions. Each is in [coverage/README.md](coverage/README.md) or [coverage/platform.md](coverage/platform.md).

- **Approved fixes:** fixes #1–#4 and #10–#19 change visible behaviour. For example:
  - a malformed id gives 404, not 500;
  - negative amounts are refused;
  - JSON errors carry a `code`;
  - branding carries a `version` and an ETag;
  - simultaneous draft writes keep every document, and one that waits too long answers 503 `busy` (#18);
  - demo sign-in is refused in production even with `LOS_DEMO_ENABLED=true` (#19).
- **Privacy decision #5:** unchanged, exactly as previously agreed.
- **Writes made by GET requests:** platform.md §8.1 lists them. Opening a privacy request's summary or export still marks it `in_progress`, as Node does. This item is flagged for the owner.

## 1. Before the day (no production change)

1. **Install Django on a staging copy** of the layout and walk through the deploy guide end to end, including a rollback.
2. **Check Node's migrations are current:** production must be at Drizzle 0022.
   ```sql
   select count(*) from drizzle.__drizzle_migrations;
   ```
   The query must return `23`. If it doesn't, deploy the current Node release first and wait a day.
3. **Build the site from this branch.** `src/components/brand/BrandingProvider.jsx` now sends `If-None-Match` and keeps the branding `version`.
   - It works unchanged against Node, which sends no version.
   - On Docker the site is built into `los-site`. On Linux it is the usual `npm run build`.
4. **Plan the window:** about an hour, at a quiet time and not near `LOS_MAINTENANCE_HOUR`. Name who watches the logs.
5. **Check that the server names its environment.** Django doesn't start without `NODE_ENV=production` (Linux: `/etc/los.env`; on Docker the compose file sets it). Then check whether demo sign-in is on in Node today: [proposals/NODE-FAIL-CLOSED.md](proposals/NODE-FAIL-CLOSED.md), "Checking a live server safely".

## 2. Rehearse on a copy of production (required)

Django's first migration (`db.0001_initial`) creates the LOS schema only when the database is empty.

- **On a database Node already runs:** it checks that Drizzle reached 0022, then records itself.
- **`--fake-initial`:** has nothing to fake there, so plain `migrate` behaves the same.

Never run either against production without first passing this step:

- on a copy of **that** production database;
- taken no more than **7 days** before the window;
- with no Node migration released since the copy was taken.

The production dump contains personal data, so it never leaves the production host unsanitized. It is restored and sanitized there, in a throwaway Postgres container with no network. Only the sanitized dump is copied to the rehearsal machine.

**On the production host**, from `deploy/docker` of the deployed checkout. This is the Docker layout. On Linux, make the dump with DEPLOY-LINUX.md "Backups" using `pg_dump --format=custom`, and mount its folder as `/backups`.

```bash
docker compose run --rm backup now                 # writes backups/los-db-<stamp>.dump
stamp=<stamp>                                      # e.g. 2026-12-14_0300, from the file name
docker run -d --name los-sanitize --network none -e POSTGRES_PASSWORD="$(openssl rand -hex 16)" \
  -v "$PWD/backups:/backups:ro" -v "$PWD/../../backend/deploy/rehearsal:/rehearsal:ro" postgres:18-alpine
docker exec los-sanitize sh -c 'until pg_isready -q -U postgres; do sleep 1; done; sleep 2; until pg_isready -q -U postgres; do sleep 1; done'
docker exec los-sanitize createdb -U postgres los_rehearsal
docker exec los-sanitize pg_restore -U postgres --no-owner --no-privileges -d los_rehearsal "/backups/los-db-$stamp.dump"
docker exec los-sanitize psql -U postgres -v ON_ERROR_STOP=1 -d los_rehearsal -f /rehearsal/sanitize.sql
docker exec los-sanitize pg_dump -U postgres --format=custom -d los_rehearsal > "los-rehearsal-sanitized-$stamp.dump"
docker rm -f los-sanitize                          # the unsanitized restore goes with the container
```

**On the rehearsal machine** (Postgres 18, this repository checked out), with the sanitized dump only:

```bash
createdb los_rehearsal
pg_restore --no-owner --no-privileges -d los_rehearsal los-rehearsal-sanitized-<stamp>.dump
# An env file made for this machine: NODE_ENV=production, its own APP_URL and LOS_SECRETS_KEY, no
# production credentials.
set -a; . ./rehearsal.env; set +a
bash backend/deploy/rehearsal/production_copy.sh postgres://<user>:<password>@127.0.0.1:5432/los_rehearsal
```

What `sanitize.sql` does:

- **Refusal:** it refuses any database whose name lacks "rehearsal".
- **Kept:** every id and foreign key, plus workflows, settings, templates, rulesets, statuses, states, amounts and dates.
- **Removed:** sessions and password tokens, and encrypted secrets in settings.
- **Pseudonymised:** each email address gets one salted pseudonym, so a customer's cases still join to their account. The salt exists only during the run.
- **Replaced:** names, phones, identity data (KYC, checks, verifications, AI output), free text and IP addresses.
- **Loan buyouts:** institutions, account numbers, references, reasons and officers' names are replaced too. A dump from before the cut-over has no such tables, and that step is skipped.

It was checked on a seeded copy:

- 22 foreign keys, 0 orphans;
- row counts unchanged except sessions and tokens;
- every email link kept;
- the data the migrations read is unchanged;
- no seeded personal value left in a data dump.

The whole sequence above was then run end to end against a simulated production database, and `production_copy.sh` passed on the result.

`production_copy.sh` checks that:

- the copy is sanitized;
- Drizzle is at 0022;
- `migrate --plan`, then `migrate --fake-initial`, added only Django's bookkeeping and the loan buyout tables, functions and triggers to the schema;
- no LOS row changed outside Django's one-time setup;
- `makemigrations --check` reports no changes;
- a second migrate does nothing;
- Drizzle's table is untouched.

It stops at the first failure.

**`REVIEW` lines.** Django's setup migrations (`configuration` 0001–0004) do once what Node does the first time it reads settings, legal documents, templates, rulesets and workflows:

- **What they do:** create missing default rows, and apply the same workflow, template and ruleset upgrades Node would make.
- **On a database Node has been serving:** they find nothing to do, so expect no `REVIEW` lines.
- **If they appear:** each one names a table. Read the rows in `rows-before-only.sql` and `rows-after-only.sql` and explain them before the owner signs off.
- **`public.applications`:** a line naming it means cases were moved onto the current workflow version. That needs particular care.

Keep the evidence folder until the cut-over is signed off, then delete it and the `los_rehearsal` database.

## 3. On the day (production, with the owner's go-ahead)

### 3.1 Back up

| Docker | Linux |
|---|---|
| `docker compose run --rm backup now` (from `deploy/docker`) | `sudo -u postgres pg_dump -Fc los_db > /backups/los_db_$(date +%F_%H%M).dump` and `sudo tar czf /backups/los_files_$(date +%F_%H%M).tgz /var/lib/los /etc/los.env` |

Copy the backups off the server. Record:

- the commit you are deploying;
- `select count(*), max(created_at) from drizzle.__drizzle_migrations`;
- `select count(*) from applications`.

### 3.2 Install Django beside Node, with every group still on Node

The site keeps working on Node throughout this step.

**Docker** (from `deploy/docker`; `DC` as in DEPLOY-DOCKER-DJANGO.md):

```bash
cat >> .env <<'EOF'
LOS_ROUTE_AUTH=node:3001
LOS_ROUTE_CASES=node:3001
LOS_ROUTE_WORKFLOW=node:3001
LOS_ROUTE_SETTINGS=node:3001
LOS_ROUTE_PARTNERS=node:3001
LOS_ROUTE_CRON=node:3001
LOS_ROUTE_DEFAULT=node:3001
EOF
$DC build api app
$DC run --rm migrate && $DC run --rm django-migrate
$DC --profile node-fallback up -d          # app becomes the edge in front of node; a few seconds' restart
```

After this, beat runs the daily maintenance. The Node fallback runs with `LOS_SCHEDULER=false`. Redis is already in the Docker stack, so there is nothing to import.

**Linux:**

```bash
cd /opt/los/app && sudo -u los git pull --ff-only
sudo -u los npm ci && sudo -u los npm run build
sudo bash backend/deploy/linux/install-django.sh prepare
```

`prepare` does the following:

- installs Redis and adds `REDIS_URL` to `/etc/los.env`;
- stops Node, copies the live drafts, codes and limits from Node's file store into Redis (`manage.py import_local_kv --apply`), and starts Node on Redis. This is a few seconds of downtime.
- runs both migrators;
- starts `los-api` and `los-worker`;
- installs the nginx site with every group on Node.

Until the last group moves, `/etc/cron.d/los` keeps doing the daily run.

**Check, both layouts:**

- the site loads and signs in;
- Django answers on its own port (`curl -fsS http://127.0.0.1:8000/healthz` on Linux, `$DC exec api python manage.py contract_diff | tail -1` on Docker);
- the worker answers `celery -A los inspect ping`.

### 3.3 Move the route groups

Move one group at a time, in this order, checking after each (3.4).
Move the next group after about 15 minutes of normal traffic with no new errors.

| Order | Group | Why here |
|---|---|---|
| 1 | `default` | `/healthz` and the few routes not in another group: least traffic |
| 2 | `settings` | Branding, legal documents and templates. The site's branding fetch moves here. |
| 3 | `workflow` | Admin-only configuration |
| 4 | `partners` | Partners, partner requests, privacy requests, ZRA |
| 5 | `cases` | Applications, drafts, AI, dashboard, reports: the busiest group |
| 6 | `auth` | Sign-in, sessions, users. Sessions are shared rows, so nobody is signed out. |
| 7 | `cron` | Last. On Linux this removes the cron job, starts beat and stops Node. |

| Docker | Linux |
|---|---|
| Delete the group's `LOS_ROUTE_…` line from `.env`, then `$DC up -d app` | `sudo bash backend/deploy/linux/install-django.sh switch <group>` |

### 3.4 Check after each move

- `curl -fsS https://<domain>/healthz` returns `{"ok":true}`.
- For the moved group, one real action per role, for example:
  - staff sign-in;
  - open a case and download a document;
  - a customer draft save;
  - the admin settings page.
- No new 5xx in the logs: `journalctl -u los-api` on Linux, `$DC logs api` on Docker.
- After `settings`: `curl -si https://<domain>/api/v1/branding` shows an `ETag` and `Cache-Control: no-cache`. A repeat with `If-None-Match: <that etag>` returns `304`.
- The worker log shows background follow-ups completing, for example `offer_documents` after an offer is issued.

### 3.5 The next morning

- **System health → Maintenance:** shows one run for the day, with the seven steps.
- **The worker log:** shows `daily maintenance done: {...}` once.
- **On Linux:** `systemctl status los-beat` is active and `/etc/cron.d/los` is gone.

## 4. Rollback

You can roll back at any time. The database needs nothing, because Node reads the same tables and ignores the ones Django added.

**If loan buyouts have been switched on,** switch them off in Settings → Buyouts and clearance, then finish or close their open cases before going back. Node knows nothing about them. The database refuses if Node tries to approve, book or pay one out, so those cases would be stuck on Node with an error. [loan-buyouts.md](loan-buyouts.md#switching-on-and-rollback) has the query that lists them.

If a rollback can't wait for that, go ahead: nothing is lost, and those cases continue when Django is back. Moving even one group back suspends the feature within the hour.

| What | Docker | Linux |
|---|---|---|
| One group back to Node | `echo 'LOS_ROUTE_<GROUP>=node:3001' >> .env` and `$DC --profile node-fallback up -d node app` | `sudo bash backend/deploy/linux/install-django.sh rollback <group>` |
| Everything back to Node | `$DC stop api worker beat app`, then `docker compose up -d app` (the original Node app, scheduler on) | `sudo bash backend/deploy/linux/install-django.sh rollback`. Stops beat and puts the cron job back. |

Restore the backup from 3.1 only for data damage, never for a routing problem.
A restore loses everything written since the backup.

Write down what made you roll back. The same group cannot move again until the cause is fixed and rehearsed on staging.

## 5. After the cut-over

- **Keep Node installed and runnable for at least two weeks:** Docker keeps the `los-app` image, and Linux keeps `los.service` stopped but installed. Keep the rollback commands at hand.
- **Recover old offer letters:** Django never generates a missing offer letter during a GET. Cases created before the background generator existed are repaired once with `manage.py recover_offer_documents` (dry run by default; `--apply` to write).
- **Create admins with Django:** `manage.py create_admin <email> <name>` replaces `scripts/create-admin.js`.
- **Retire Node later:** removing Node is a separate change, which needs its own owner approval. See [NODE-RETIREMENT.md](NODE-RETIREMENT.md).
