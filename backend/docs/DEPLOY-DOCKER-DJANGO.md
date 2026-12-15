# Running the Django backend on the Docker stack

This guide is for whoever runs the Docker installation described in `DEPLOY-DOCKER.md` (repository root).
It adds the Django backend to that same stack. The database, Redis, documents, backups and HTTPS stay as they are.

Switching a production site over is a separate, owner-approved step. Follow [DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md) for that.
Everything below can first be done on a test copy.

## What changes

`backend/deploy/docker/compose.django.yaml` is an override of `deploy/docker/compose.yaml`.
It uses the same project name (`los`), volumes and `.env`.

| Service | Before (Node) | With the override |
|---|---|---|
| `app` | Node: site and API on `:3001` | Caddy edge on `:3001`. It serves the built site and routes each API group to Django or Node (`Caddyfile.edge`). |
| `api` | — | Django under gunicorn on `api:8000` |
| `worker` | — | Celery worker: the 13 background follow-ups and the maintenance queue |
| `beat` | — | Celery beat: checks every 10 minutes whether today's maintenance is due |
| `migrate` | Node's migrator | Unchanged. Drizzle stays at `0022`. |
| `django-migrate` | — | Django's migrations, after `migrate`. They change no LOS table on an existing database. |
| `node` | — | Node without its scheduler, for rolling a route group back (profile `node-fallback`) |
| `postgres`, `redis`, `backup`, `caddy`, `cloudflared`, `clamav` | unchanged | unchanged |

The edge keeps the name `app` and port `3001`. The https Caddy, a host reverse proxy and the Cloudflare tunnel all still point at `app:3001`, so they need no change.

## Commands

Run every command from `deploy/docker`. Define this shorthand first:

```bash
DC="docker compose -f compose.yaml -f ../../backend/deploy/docker/compose.django.yaml"
```

Build and start:

```bash
$DC build api app            # builds los-api and los-site
$DC up -d                    # migrate, django-migrate, api, worker, beat, app
$DC ps
```

Check it:

```bash
curl -fsS http://127.0.0.1:3001/healthz          # through the edge: {"ok":true}
$DC exec api python manage.py contract_diff | tail -1
$DC exec worker celery -A los inspect ping
$DC logs beat | tail                              # "Scheduler: Sending due task los-daily-maintenance-check"
```

Update to a new version:

```bash
git pull --ff-only
$DC build api app
$DC run --rm migrate && $DC run --rm django-migrate   # a failed migration leaves the running stack alone
$DC up -d
```

## Route groups and rollback

Each API route group has a switch in `deploy/docker/.env`. Leaving a switch out sends that group to Django.

| Switch | Routes |
|---|---|
| `LOS_ROUTE_AUTH` | sign-in, sessions, `/me`, users, roles, audit, notifications, verification, KYC, `/api/otp` |
| `LOS_ROUTE_CASES` | applications (and their workflow actions), drafts, `/api/draft`, AI, dashboard, overview, reports |
| `LOS_ROUTE_WORKFLOW` | workflow and credit-rule configuration |
| `LOS_ROUTE_SETTINGS` | settings, branding, legal, templates, demo, data wipe |
| `LOS_ROUTE_PARTNERS` | partners, partner requests, privacy requests, ZRA |
| `LOS_ROUTE_CRON` | `/api/cron/*`, which the https Caddy hides from outside |
| `LOS_ROUTE_DEFAULT` | anything else under `/api`, and `/healthz` |

To send one group back to Node:

```bash
echo 'LOS_ROUTE_CASES=node:3001' >> .env
$DC --profile node-fallback up -d node app
```

The `node` service runs the `los-app` image that the stack used before. The override never rebuilds that image.
Node and Django share the database, Redis and documents, so a group can move either way at any time.
Remove the line and run `$DC up -d app` to move the group back to Django.

To go back to Node entirely, without the override:

```bash
$DC stop api worker beat app
docker compose up -d app        # the original Node app, scheduler on (LOS_SCHEDULER=true)
```

## Daily maintenance

Beat replaces Node's in-process scheduler (`LOS_SCHEDULER=true`).

- **When it runs:** after `LOS_MAINTENANCE_HOUR` (default 3, in the stack's `TZ`), once a day.
- **The day's lock:** the first check claims `los:cron:daily:<YYYY-MM-DD>` in Redis for 36 hours.
- **The run mutex:** a run also holds `los:cron:running` for at most 2 hours. Only the holder can release it.
- **Interrupted runs:** if a worker dies mid-run, the next check after the mutex expires takes the run over.
- **During the switch:** Node's own claim for the day counts as done, so two schedulers never both run it.

The summary is in System health, and in the worker log as `daily maintenance done: {...}`.
Run exactly one `beat`. A second one is harmless, because of the lock, but it is not the design.

## Notes

- **Disk:** the old `los-app` image stays on the server, for rollback.
- **Memory:** gunicorn runs 3 workers × 4 threads. Raise `--workers` in the Dockerfile's `CMD` on larger servers.
- **Virus scanning, AI, LMS, CRB, ZRA and email:** these read the same `.env` keys as Node. No change is needed.
- **Client IP:** the edge trusts private-range proxies, so the visitor's address stays first in `X-Forwarded-For`. Behind Cloudflare, keep `CLIENT_IP_HEADER=CF-Connecting-IP` as before.
- **API documentation:** `/api/docs`, `/api/redoc` and `/api/schema` answer 404 in production. `LOS_API_DOCS_ENABLED=true` in `deploy/docker/.env` shows them to signed-in administrators only. Their files come from this server, not from another site.
- **Demo sign-in:** Django refuses it in production, even with `LOS_DEMO_ENABLED=true`. Sample users' existing sessions and passwords stop working too.
- **Environment:** the compose file runs Django as production. Don't add `NODE_ENV` or `DJANGO_ENV` to `deploy/docker/.env`. A different `DJANGO_ENV` there stops Django from starting. A different or empty `NODE_ENV` there reaches Node, which then runs as on a developer's machine, demo sign-in included.
