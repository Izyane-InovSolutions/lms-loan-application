# Running the Django backend on a Linux server

This guide is for whoever runs the systemd and nginx installation described in `DEPLOY-LINUX.md` (repository root).
It adds the Django backend beside the running Node service. Moving a production site over is a separate, owner-approved step: see [DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md).

## What gets installed

`backend/deploy/linux/` holds everything below. `install-django.sh` installs it all.

| File | Installed as | What it does |
|---|---|---|
| `los-api.service` | `/etc/systemd/system/los-api.service` | Django under gunicorn on `127.0.0.1:8000` |
| `los-worker.service` | `/etc/systemd/system/los-worker.service` | Celery worker: background follow-ups and maintenance |
| `los-beat.service` | `/etc/systemd/system/los-beat.service` | Celery beat: the daily maintenance check. It replaces `/etc/cron.d/los`. |
| `nginx-django.conf` | `/etc/nginx/sites-available/los` | The site, plus API route groups. The previous file is kept as `los.node-<timestamp>`. |
| `los-routes.conf` | `/etc/nginx/los-routes.conf` | Which backend serves each route group |
| — | Redis (`redis-server`) | Required by Django and Celery: append-only, no eviction, local only, with a password |

Django reads the same `/etc/los.env` as Node. `prepare` adds `REDIS_URL` to it.

## Step 1: prepare (no visible change)

```bash
cd /opt/los/app && sudo -u los git pull --ff-only
sudo bash backend/deploy/linux/install-django.sh prepare
```

What `prepare` does:

- Installs Redis and points Node at it too.
  - Node prefers `REDIS_URL` over its file store, so the file's live drafts and codes are copied into Redis first, with `import_local_kv`.
  - Node then restarts, a few seconds of downtime.
  - From then on, Node and Django share every draft, code and lock.
- Creates `backend/.venv` and runs Node's migrator, then Django's (no LOS table changes).
- Starts `los-api` and `los-worker`, and installs the new nginx site with every route group still on Node.
- Re-runs certbot when a certificate exists.

Beat stays off, so Node's cron job still does the daily run.

Check it:

```bash
curl -fsS http://127.0.0.1:8000/healthz         # Django: {"ok":true}
curl -fsS https://<your domain>/healthz           # still Node, through nginx
systemctl status los-api los-worker
```

## Step 2: move route groups

```bash
sudo bash backend/deploy/linux/install-django.sh switch auth        # one group
sudo bash backend/deploy/linux/install-django.sh switch             # all the rest
```

Groups: `auth`, `cases`, `workflow`, `settings`, `partners`, `cron`, `default`. They match the Docker edge exactly (DEPLOY-DOCKER-DJANGO.md).
A switch is an nginx reload, so no request is dropped.

When the last group moves:

- beat starts;
- `/etc/cron.d/los` is removed;
- Node stops, but stays installed.

## Rollback

```bash
sudo bash backend/deploy/linux/install-django.sh rollback cases     # one group back to Node
sudo bash backend/deploy/linux/install-django.sh rollback           # everything back to Node
```

A rollback starts Node again if it was stopped. A full rollback also stops beat and reinstalls the cron job.
The Django services can stay running: nothing reaches them.
The old nginx site is kept as `/etc/nginx/sites-available/los.node-<timestamp>`.

## Updating

```bash
cd /opt/los/app && sudo -u los git pull --ff-only
sudo -u los npm ci && sudo -u los npm run build                      # the site
sudo -u los backend/.venv/bin/pip install -r backend/requirements.txt
set -a; . /etc/los.env; set +a
(cd backend && sudo -u los --preserve-env .venv/bin/python manage.py migrate --noinput)
sudo systemctl restart los-api los-worker los-beat
curl -fsS http://127.0.0.1:8000/healthz
```

## Daily maintenance

Beat checks every 10 minutes. After `LOS_MAINTENANCE_HOUR` (default 3, server local time), the first check claims the day:

- **The day's lock:** `los:cron:daily:<YYYY-MM-DD>` in Redis, for 36 hours.
- **The run mutex:** `los:cron:running`, at most 2 hours. Only the holder can release it.
- **Interrupted runs:** if the worker dies mid-run, the next check after the mutex expires takes the run over. That can be up to 2 h 10 min later. The replay repeats nothing that must happen once:
  - no second offer-expiry email;
  - no second overdue digest (`los:cron:digest:<date>`);
  - no automatic re-send of an interrupted LMS hand-off, which is marked `uncertain` for an officer to check.

  `tests/test_maintenance_recovery.py` covers this.
- **One owner:** until the last switch, Node's cron job (or `LOS_SCHEDULER=true`) runs the day and `los-beat` stays stopped. After it, only beat runs the day. Django never takes over a day that Node claimed.
- **Manual recovery** (for a Node run that died, or a step that failed):
  1. Delete `los:cron:daily:<date>`.
  2. Only if no worker is running, also delete `los:cron:running`.
  3. Wait for the next beat check, or press Run now.

  Steps pick their work by state, so a failed step's work is also caught up by the next day's run.
- **The cron endpoint:** a call to `/api/cron/purge-expired-drafts` (Bearer `CRON_SECRET`) returns the day's stored summary when beat has already run.
- **System health → Run now:** always runs, but waits for any run in progress.

The summary is in System health, and in `journalctl -u los-worker` as `daily maintenance done: {...}`.

## Environment, API documentation and demo sign-in

- **Environment:** Django starts only when `NODE_ENV` in `/etc/los.env` is exactly `production`, `test` or `development`. Use `production`, or `test` on a server that only testers use. `DJANGO_ENV` isn't needed; if it's there, it must say the same. `install-django.sh` checks this before it changes anything. Otherwise the reason is in `journalctl -u los-api`.
- **API documentation:** `/api/docs`, `/api/redoc` and `/api/schema` answer 404 in production. `LOS_API_DOCS_ENABLED=true` in `/etc/los.env` shows them to signed-in administrators only. Their files come from this server, not from another site.
- **Demo sign-in:** Django refuses it in production, even with `LOS_DEMO_ENABLED=true`. Sample users' existing sessions and passwords stop working too.
- **On a `test` server with a real address:** both are off until `LOS_API_DOCS_ENABLED=true` or `LOS_DEMO_ENABLED=true` turns them on, and then they're open to anyone who can reach the server.

## Logs

| What | Where |
|---|---|
| Requests | `journalctl -u los-api` |
| Background work and maintenance | `journalctl -u los-worker` |
| Schedule | `journalctl -u los-beat` |
| Node, while still installed | `journalctl -u los` |
