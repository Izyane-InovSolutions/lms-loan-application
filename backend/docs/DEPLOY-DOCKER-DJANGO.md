# Deploying with Docker

The recommended way to run the workspace on your own servers. One `docker compose` stack holds
everything: the site, the Django API, its background workers, Postgres and Redis. Every piece of
data lives in a Docker volume, so containers can be rebuilt, replaced and updated without touching it.

Everything for the stack is in [`backend/deploy/docker/`](../deploy/docker). Run the commands below
from that folder unless a step says otherwise.

If production still runs the Node backend, don't start here. Cut it over to Django first with
[DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md), following it from commit `6bf11c9` as its note says. Then
come back to [Moving from the old `deploy/docker` folder](#moving-from-the-old-deploydocker-folder).

## What runs

| Service | What it does | Data |
| --- | --- | --- |
| `app` | The edge on port 3001 (Caddy): serves the built site and sends `/api` and `/healthz` to Django | — |
| `api` | Django under gunicorn on `api:8000` | — |
| `worker` | Celery worker: background follow-ups and the maintenance queue | — |
| `beat` | Celery beat: checks every 10 minutes whether today's maintenance is due. Exactly one. | — |
| `django-migrate` | Brings the database schema up to date, then exits. `api`, `worker` and `beat` wait for it. | — |
| `postgres` | Users, applications, rules, settings, audit log | volume `postgres` |
| `redis` | Drafts, sign-in codes, locks, rate limits. Written to disk, never evicted | volume `redis` |
| `cloudflared` | Cloudflare Tunnel: the site on the internet with no open ports (profile `tunnel`, the default) | — |
| `caddy` | Instead of the tunnel: HTTPS with Let's Encrypt on ports 80/443 (profile `https`) | volumes `caddy-data`, `caddy-config` |
| `backup` | Nightly database dump and documents archive | `backend/deploy/docker/backups/` |
| `clamav` | Virus scanning of uploads (profile `clamav`, optional) | volume `clamav` |

`api`, `worker`, `beat` and `django-migrate` run one image, `los-api`. `app` runs `los-site`.
Both are built from [`Dockerfile`](../deploy/docker/Dockerfile) on the server; nothing is pulled
from a registry.

Uploaded documents (NRCs, payslips, bank statements, signed offers) are in the volume `documents`.
They are never served directly, only through the signed-in API. The edge returns 404 for
`/local-blob/*`.

Postgres and Redis are reachable only on the stack's own network. `app` listens on
`127.0.0.1:3001` (`APP_PORT`), so only this machine can reach it directly.

## Before you start

- A Linux server with Docker Engine and the Compose plugin (`docker compose version`).
  ClamAV, if you turn it on, needs about 2 GB of memory more.
- A domain on Cloudflare, for the [Cloudflare Tunnel](#cloudflare-tunnel). The server only needs
  outgoing internet access: no open ports, no public IP. (Or, with
  [Caddy instead](#caddy-instead-of-the-tunnel), a hostname pointing at the server with ports 80
  and 443 open.)
- HTTPS. Session cookies are `Secure` in production, so sign-in fails over plain HTTP. To use
  plain HTTP anyway, set `SESSION_COOKIE_SECURE=false` in `.env`. Session cookies then travel
  unencrypted, so only do this on an isolated, trusted network.
- SMTP credentials for the email codes and invitations.

## First install

```bash
git clone https://github.com/Izyane-InovSolutions/lms-loan-application.git /opt/los
cd /opt/los/backend/deploy/docker
cp .env.example .env
chmod 600 .env
```

Fill in `.env`. At least:

| Setting | Value |
| --- | --- |
| `APP_URL` | The address people will open, e.g. `https://loans.example.com`. Used in emailed links. Django refuses to start without it. |
| `TUNNEL_TOKEN` | From creating the tunnel (below) |
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | Each `openssl rand -hex 24`. Letters and digits only: they go into connection URLs. |
| `LOS_SECRETS_KEY` | `openssl rand -base64 32`. Django refuses to start without it. |
| `LOS_ADMIN_EMAIL`, `LOS_ADMIN_PASSWORD`, `LOS_ADMIN_NAME` | The first administrator |
| `EMAIL_*`, `DEFAULT_FROM_EMAIL` | Your SMTP server. Gmail needs an app password. |

Replace the sample `POSTGRES_PASSWORD` and `REDIS_PASSWORD` in `.env.example`. Generate the secrets
once and store them somewhere safe:

- A new `LOS_SECRETS_KEY` makes saved credentials unreadable.
- `POSTGRES_PASSWORD` is applied only when the database is first created. Don't change it later.

Wrap values with special characters in single quotes, e.g. `PASSWORD='a)b*c'`.

The rest of `.env.example` (credit bureau, AI checks, geocoder, ClamAV) can be filled in now or
later. Comments in the file explain each one.

### Cloudflare Tunnel

1. In the Cloudflare dashboard: **Zero Trust → Networks → Tunnels → Create a tunnel →
   Cloudflared**. Name it (e.g. `los`), then copy the token from the install command it shows
   (the long string after `--token`) into `TUNNEL_TOKEN`. Don't install anything it suggests:
   the `cloudflared` container is the connector.
2. On the tunnel's **Public Hostname** tab, add the hostname from `APP_URL` (e.g. `loans` on
   `example.com`) with service type **HTTP** and URL **`app:3001`**.
3. In the domain's settings, turn on **SSL/TLS → Edge Certificates → Always Use HTTPS**.

Keep `CLIENT_IP_HEADER=cf-connecting-ip` as it is in `.env.example`. Behind Cloudflare the
visitor's address arrives in that header. Without it, rate limits on passwords and codes could be
dodged and the audit log would record made-up addresses.

AI document checks must finish within Cloudflare's 100-second limit, so they get 85 seconds by
default (`AI_TIMEOUT_SECONDS`).

### Build and start

```bash
docker compose up -d --build
docker compose ps
```

The first build takes a few minutes. When it's done, `ps` shows `app`, `api`, `worker`, `postgres`
and `redis` as **healthy**, and `beat`, `backup` and `cloudflared` as **running**. `django-migrate`
has run and exited. On an empty database its first migration creates the whole schema.

The tunnel shows as **Healthy** in the Cloudflare dashboard within a minute.

### The first administrator

Open `APP_URL/admin` and sign in with `LOS_ADMIN_EMAIL` and `LOS_ADMIN_PASSWORD`. The first sign-in
attempt creates that account, as long as no staff account exists yet. The password needs 12 or
more characters.

Then clear `LOS_ADMIN_PASSWORD` from `.env` and run `docker compose up -d`. The account stays.
Invite everyone else from **Team**.

To create an administrator without the `.env` settings (it asks for the password):

```bash
docker compose exec api python manage.py create_admin you@example.com "Your Name"
```

The same command makes an existing account an active admin with the new password.

Finish the setup in the workspace: publish your real terms and privacy notice, set the loan
products, replace the placeholder credit rule thresholds, and turn on two-step sign-in for admins
and officers. **System health** shows whether the database, Redis, document storage, email and the
rest are working.

## Checking it

```bash
curl -fsS http://127.0.0.1:3001/healthz                        # through the edge: {"ok":true}
docker compose exec api python manage.py contract_diff | tail -1   # "The served schema matches the contract."
docker compose exec worker celery -A los inspect ping
docker compose logs beat | tail                                 # "Scheduler: Sending due task los-daily-maintenance-check"
```

`/healthz` runs a query on the database, so `{"ok":true}` means the edge, Django and Postgres all
answer. Beat sends its first check 10 minutes after it starts.

## Updating

```bash
cd /opt/los
backend/deploy/docker/update.sh --pull
```

[`update.sh`](../deploy/docker/update.sh) works in an order that keeps the site up if anything
fails:

1. `git pull --ff-only` (only with `--pull`; leave it off if you pulled already).
2. A backup (`docker compose run --rm backup now`).
3. Builds `los-api` and `los-site`.
4. Runs `django-migrate` on its own.
5. Only then replaces the running services (`docker compose up -d --remove-orphans`).
6. Waits up to 60 seconds for `app` to be healthy.

If a step fails, the script stops there and the old version keeps serving. If `app` isn't healthy
after 60 seconds, it says so and exits with an error: see `docker compose logs app api`.

Don't update with a plain `docker compose up -d --build`. It also migrates, but it removes the
running services before it finds out whether the migration worked, so a failed migration takes the
site down. Use the script.

When a service is replaced:

- `api` finishes the requests in flight, for up to 20 seconds.
- `worker` finishes the task in hand, for up to 150 seconds. The longest ordinary task takes about
  2 minutes.

Settings whose names start with `VITE_` are built into the site, so changing one needs a rebuild
(`update.sh`). Every other setting needs only `docker compose up -d`.

## Moving from the old `deploy/docker` folder

A site that was cut over from Node ran from `deploy/docker`, with Django added by
`compose.django.yaml`. That folder and the override are gone. The new stack uses the same project
name (`los`) and the same volume names, so the database, Redis, documents and certificates carry
over. Only `.env` and the backups need moving, because git doesn't track them.

Do this once, after the cut-over is finished and you no longer need to roll back to Node.

```bash
cd /opt/los
git pull --ff-only                       # deploy/docker now holds only .env and backups/
cp deploy/docker/.env backend/deploy/docker/.env
chmod 600 backend/deploy/docker/.env
mkdir -p backend/deploy/docker/backups
mv deploy/docker/backups/* backend/deploy/docker/backups/
```

In `backend/deploy/docker/.env`, delete `LOS_SCHEDULER` and any `LOS_ROUTE_…` lines, if present.
Nothing reads them any more. Compare the file with `.env.example` for anything new.

Then update as usual:

```bash
backend/deploy/docker/update.sh
```

`--remove-orphans` removes the old `migrate` and `node` containers. Check the result as in
[Checking it](#checking-it).

Check that Django can write the documents volume. A volume first created by the Node image belongs
to Node's user (uid 1000); Django runs as `los` (uid 10001).

```bash
cd backend/deploy/docker
docker compose exec api sh -c 'touch /data/blob/.write-test && rm /data/blob/.write-test && echo ok'
```

If it prints `Permission denied`, hand the folder to `los`:

```bash
docker compose run --rm --no-deps --user root --entrypoint sh api -c 'chown -R los:los /data/blob'
```

When everything works, delete the empty `deploy/docker` folder and the old Node image
(`docker image rm los-app:latest`).

## Daily maintenance

There is no cron to install. Beat checks every 10 minutes. After `LOS_MAINTENANCE_HOUR` (default 3,
in `TZ`, default Africa/Lusaka) the first check runs the day's maintenance in the worker:

1. expired and idle sessions are purged;
2. draft summaries whose drafts have expired are removed;
3. offers not accepted in time lapse, and the customer is emailed;
4. one overdue digest goes out about cases past the decision target;
5. closed applications past their retention period are deleted with their files, and old audit
   entries too;
6. LMS: interrupted hand-offs are marked `uncertain`, queued or failed ones are retried, and
   payouts are pulled;
7. the files of abandoned drafts are swept from storage.

A failing step is logged and the others still run.

How it runs once a day:

- **The day's lock:** the first check claims `los:cron:daily:<YYYY-MM-DD>` in Redis for 36 hours.
- **The run mutex:** a run also holds `los:cron:running` for at most 2 hours. Only the holder can
  release it.
- **Interrupted runs:** if the worker dies mid-run, the next check after the mutex expires takes
  the run over. That can be up to 2 h 10 min later. The replay sends no second offer-expiry email
  and no second overdue digest, and doesn't re-send an interrupted LMS hand-off by itself.

The summary is in **System health**, and in the worker log as `daily maintenance done: {...}`.
**System health → Run now** runs it at once, after any run in progress finishes.

Run exactly one `beat`. A second one is harmless, because of the lock, but it is not the design.

The edge returns 404 for `/api/cron/*`, so nobody outside can trigger the run.

To run a day again (for example after a step failed):

```bash
docker compose exec redis redis-cli del los:cron:daily:2026-12-15
docker compose exec redis redis-cli del los:cron:running     # only if no worker is running
```

Then wait for the next beat check, or press **Run now**. Steps pick their work by state, so a
failed step's work is also caught up by the next day's run.

## Backups

The `backup` service writes two files every night after `BACKUP_HOUR` (default 1, i.e. 01:00 in
`TZ`) into `backend/deploy/docker/backups/`. It deletes backups older than `BACKUP_KEEP_DAYS`
(default 14).

| File | Holds |
| --- | --- |
| `los-db-<date>_<time>.dump` | The database (`pg_dump` custom format) |
| `los-documents-<date>_<time>.tar.gz` | Every stored document |

Files are written under a temporary name and then renamed, so a backup in the folder is always
complete. A restart of the service doesn't back up again a day that already has one.

**Copy that folder off the server** (rsync, object storage, your backup system). A backup on the
same disk does not survive the disk.

Redis is not backed up. It holds only short-lived data: drafts expire after 7 days and codes after
minutes.

To back up on demand (`update.sh` does this before every update):

```bash
docker compose run --rm backup now
```

### Restoring

```bash
docker compose stop app api worker beat
# The database. --clean replaces what is there.
docker compose exec -T postgres pg_restore -U los -d los --clean --if-exists < backups/los-db-2026-10-01_0100.dump
# The documents.
docker compose run --rm --no-deps --entrypoint sh -v "$PWD/backups:/backups:ro" api \
  -c 'rm -rf /data/blob/* && tar -xzf /backups/los-documents-2026-10-01_0100.tar.gz -C /data'
docker compose start api worker beat app
```

Test a restore on a spare machine now and then. A backup you have never restored is a hope.

## Caddy instead of the tunnel

Without Cloudflare, Caddy serves HTTPS itself with a free Let's Encrypt certificate and renews it
automatically. In `.env`:

- `COMPOSE_PROFILES=https`
- `DOMAIN=` the hostname. It must point at the server, with ports 80 and 443 open.
- remove `CLIENT_IP_HEADER`. Without Cloudflare in front, a visitor could forge that header.

Then `docker compose up -d`.

[`Caddyfile`](../deploy/docker/Caddyfile) allows uploads up to 6 MB (the app caps them at 4 MB),
returns 404 for `/api/cron/*`, and adds HSTS and the other security headers. `DOMAIN=localhost`
gives a local, self-signed site for testing.

## Using your own reverse proxy

If the server already runs nginx, Traefik or a load balancer that handles TLS, remove `tunnel` and
`https` from `COMPOSE_PROFILES` in `.env`. Point the proxy at `127.0.0.1:3001` (`APP_PORT`) for
everything: the edge serves the site and sends the API to Django. The proxy must:

- pass the `Host` header unchanged. Django refuses changes whose `Origin` doesn't match it.
- set `X-Forwarded-For` to the client's address, replacing any the client sent. Django uses it
  for rate limits and the audit log. Also set `X-Forwarded-Proto`.
- allow request bodies up to 6 MB, and responses up to 130 seconds (AI checks take up to 85 s).

The edge already returns 404 for `/api/cron/*` and `/local-blob/*`.

The `location /api/` block of [`backend/deploy/linux/nginx-django.conf`](../deploy/linux/nginx-django.conf)
shows these settings for nginx. Use them in `location /` with `proxy_pass http://127.0.0.1:3001;`
and no `root`, because the edge serves the site.

## Virus scanning

In `.env`, add `clamav` to `COMPOSE_PROFILES` (e.g. `tunnel,clamav`) and set `CLAMAV_HOST=clamav`.
Then `docker compose up -d`.

ClamAV needs about 2 GB of memory. It downloads its signatures on first start, which takes a few
minutes. Until it is ready, uploads are accepted and the failure is logged. Set
`CLAMAV_REQUIRED=true` to refuse uploads instead while the scanner can't be reached.

## Notes

- **Memory:** gunicorn runs 3 workers × 4 threads, and the Celery worker runs 2 tasks at a time.
  Raise `--workers` in the Dockerfile's `CMD` on larger servers.
- **Client IP:** the edge trusts proxies on private networks, so the visitor's address stays first
  in `X-Forwarded-For` behind the https Caddy, the tunnel or a host proxy.
- **Time zone:** `TZ` sets the local day for the maintenance run and the backups.
- **API documentation:** `/api/docs`, `/api/redoc` and `/api/schema` answer 404 in production.
  `LOS_API_DOCS_ENABLED=true` in `.env` shows them to signed-in administrators only. Their files
  come from this server, not from another site.
- **Demo sign-in:** Django refuses it in production, even with `LOS_DEMO_ENABLED=true`. Sample
  users' existing sessions and passwords stop working too.
- **Environment:** the compose file runs Django as production. Don't add `NODE_ENV` or `DJANGO_ENV`
  to `.env`: a different `DJANGO_ENV` there stops Django from starting.
- **Loan buyouts:** the checks before they are switched on try every route through the edge
  (`LOS_PROBE_URL`, `http://app:3001` by default), which a container may not reach by the public
  address. See [loan-buyouts.md](loan-buyouts.md).

## Logs

| What | Command |
| --- | --- |
| Requests | `docker compose logs api` |
| Background work and maintenance | `docker compose logs worker` |
| Schedule | `docker compose logs beat` |
| The edge | `docker compose logs app` |
| Migrations | `docker compose logs django-migrate` |
| Backups | `docker compose logs backup` |

Add `-f` to follow, or `--tail 100` to see only the end.

## Troubleshooting

| Symptom | Look at |
| --- | --- |
| `docker compose` stops with "set POSTGRES_PASSWORD in backend/deploy/docker/.env" (or `REDIS_PASSWORD`) | `.env` lacks that value, or you are not in `backend/deploy/docker`. |
| `api`, `worker` or `beat` keep restarting | `docker compose logs api`. "Set APP_URL…" or "Set DJANGO_SECRET_KEY (or LOS_SECRETS_KEY)…" means `.env` lacks that value. |
| `api`, `worker` and `beat` never start | `django-migrate` failed: `docker compose logs django-migrate` |
| `app` is unhealthy, or the site shows 502 | `app`'s health check goes through to Django: `docker compose logs app api` |
| The site doesn't open; tunnel "Down" in Cloudflare | `docker compose logs cloudflared`. "Provided Tunnel token is not valid" means `TUNNEL_TOKEN` is missing or wrong. |
| Cloudflare error 502 or 1033 | The tunnel's public hostname must point at `http://app:3001` (not `localhost`). |
| Cloudflare error 524 | A request took over 100 s. Lower `AI_TIMEOUT_SECONDS` if it was an AI check. |
| Certificate errors (Caddy) | `docker compose logs caddy`. Let's Encrypt must reach port 80 on `DOMAIN`. |
| Sign-in works, then "session expired" at once | The site is being opened over plain HTTP. |
| Saving anything fails with "Cross-origin requests are not allowed" | A host proxy is changing the `Host` header. |
| Emailed links point to the wrong address | `APP_URL` in `.env` |
| Customer updates, staff notifications, LMS hand-offs or the daily run don't happen | `docker compose logs worker` and `docker compose exec worker celery -A los inspect ping` |
| A setting changed but nothing happened | `VITE_*` needs a rebuild (`update.sh`); anything else needs `docker compose up -d`. |
| Database shell | `docker compose exec postgres psql -U los` |
| Redis shell | `docker compose exec redis redis-cli` |

`docker compose down` stops and removes the containers and keeps the data.
**`docker compose down -v` deletes the volumes: the database and every document.**
