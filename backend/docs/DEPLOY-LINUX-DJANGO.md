# Deploying to a Linux server

This guide puts the whole app on one Ubuntu server without Docker: nginx serves the built
site and sends `/api` to Django, with Postgres, Redis and the background services on the
same machine. It covers a new install and every update after it.

> **Prefer Docker** for new servers: the same app as a `docker compose` stack, with HTTPS,
> nightly backups and optional virus scanning included. See
> [DEPLOY-DOCKER-DJANGO.md](DEPLOY-DOCKER-DJANGO.md).
>
> **A server that still runs the Node backend:** don't run `install.sh` or `update.sh` on it.
> Finish the cut-over first ([DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md)), then see
> [A server that ran Node](#a-server-that-ran-node).

## What runs where

| Piece | On this server |
| --- | --- |
| Site | Built with `npm run build` in `frontend/`, served by nginx from `/opt/los/app/frontend/dist` |
| `/api/*` and `/healthz` | Django under gunicorn on `127.0.0.1:8000` (`los-api`) |
| Background work | Celery worker (`los-worker`): follow-ups after requests, and the maintenance queue |
| Daily maintenance | Celery beat (`los-beat`) |
| Database | Local Postgres: database `los_db`, user `los` |
| Redis (drafts, sign-in codes, locks, rate limits, the Celery queue) | Local Redis, with a password |
| Documents | Files in `/var/lib/los/blob` (`LOS_LOCAL_BLOB_DIR`) |
| Settings and secrets | `/etc/los.env` |
| Virus scanning (optional) | Local `clamd` on `127.0.0.1:3310` |

Node.js is installed too, but only to build the site. Nothing runs on it.

Everything for the server is in [`backend/deploy/linux/`](../deploy/linux):

| File | Installed as | What it does |
| --- | --- | --- |
| `install.sh` | — | One-time setup of a new server |
| `update.sh` | — | Every update after that |
| `los-api.service` | `/etc/systemd/system/los-api.service` | Django under gunicorn on `127.0.0.1:8000` |
| `los-worker.service` | `/etc/systemd/system/los-worker.service` | Celery worker, queues `los` and `los-maintenance` |
| `los-beat.service` | `/etc/systemd/system/los-beat.service` | Celery beat: checks every 10 minutes whether the daily maintenance is due |
| `nginx-django.conf` | `/etc/nginx/sites-available/los` | The site, `/api` and `/healthz` to Django |
| `los.env.example` | `/etc/los.env` | The environment, with the generated passwords and keys filled in |

The code lives in `/opt/los/app`, owned by the `los` system user. The services run as `los`.

## Before you start

- **A server.** Ubuntu 22.04 or 24.04, with a sudo user. 24.04 is the better choice: its
  Python (3.12) is the version CI tests. With `CLAMAV=1`, allow about 2 GB of extra memory.
- **A public HTTPS address.** Point a domain's A record at the server before you install,
  and HTTPS is set up for you. No domain? See
  [No domain: getting a public address](#no-domain-getting-a-public-address).
- **SMTP credentials** for sign-in codes and invitations.
- **Access to the repository.** For a private repository, see
  [Private repository](#private-repository).
- **Ports 80 and 443 open** in the cloud provider's firewall or security group. The script
  opens them in `ufw`, but not in the provider's firewall.

## No domain: getting a public address

Testers at home need a public HTTPS address. You don't have to buy a domain. Pick the
option that matches where the server is.

| Where the server is | Use | Address you get |
| --- | --- | --- |
| Cloud VM or VPS with a public IP (DigitalOcean, AWS, Hetzner…) | **DuckDNS** (free subdomain) | `https://yourname.duckdns.org` |
| A machine in your office or home, behind a router | **Tailscale Funnel** (free) | `https://yourmachine.your-tailnet.ts.net` |
| Either, for a quick one-off demo | **Cloudflare quick tunnel** | `https://random-words.trycloudflare.com` (changes on every restart) |

Whichever you choose, that hostname is your `DOMAIN`: use it for `DOMAIN=` when you run
`install.sh`. The script puts it in `APP_URL` in `/etc/los.env`.

### Option A: cloud server + DuckDNS

The most reliable way for outside testers. Every step in this guide works unchanged,
including HTTPS.

1. Sign in at <https://www.duckdns.org> (with Google or GitHub). Create a subdomain, for
   example `loan-origination`, and set its IP to the server's public IP. Keep the token
   shown on the page.
2. Keep the IP up to date (optional on a VPS, where it rarely changes):
   ```bash
   echo '*/5 * * * * root curl -fsS "https://www.duckdns.org/update?domains=loan-origination&token=YOUR_TOKEN" >/dev/null' | sudo tee /etc/cron.d/duckdns
   ```
3. Check it resolves: `dig +short loan-origination.duckdns.org` should print the server IP.
4. Allow ports 80 and 443 in the cloud provider's firewall. Let's Encrypt must reach port 80.
5. [Install](#install) with `DOMAIN=loan-origination.duckdns.org` and `CERTBOT_EMAIL` set.

### Option B: office or home machine + Tailscale Funnel

Nothing is opened on your router, and Tailscale provides HTTPS, so leave `CERTBOT_EMAIL`
unset and skip [HTTPS](#https).

1. Create a free account at <https://tailscale.com>, then on the server:
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up                                # open the printed link to sign in
   tailscale status --json | grep -m1 DNSName       # e.g. "yourmachine.tail1234.ts.net."
   ```
2. [Install](#install) with that name, without the trailing dot, as `DOMAIN`.
3. Publish nginx (port 80) to the internet over HTTPS:
   ```bash
   sudo tailscale funnel --bg 80
   ```
   If it prints a link to enable Funnel for your tailnet, open it and approve, then run the
   command again. `tailscale funnel status` shows the public URL.
4. Testers open `https://yourmachine.tail1234.ts.net`. The URL stays the same across
   reboots. The machine must stay on and connected.

### Option C: Cloudflare quick tunnel (short demos only)

No account is needed, but the URL changes every time the tunnel restarts. Each time, update
`APP_URL` in `/etc/los.env` and restart the services, or emailed links break.

```bash
curl -fsSL -o cloudflared.deb https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb
sudo dpkg -i cloudflared.deb
cloudflared tunnel --url http://localhost:80   # prints https://….trycloudflare.com
```

Keep that terminal open while people test. For anything longer than a demo, use A or B.

### For a test server

- **Email must work.** Testers sign in with codes sent by email, so set the `EMAIL_*`
  values (a Gmail account with an [app password](https://myaccount.google.com/apppasswords)
  is enough). On a server, codes are never written to the log.
- **Sample roles (optional).** On a server that will never hold real customer data, you can
  set `LOS_DEMO_ENABLED=true` in `/etc/los.env` so testers can try each staff role from the
  sign-in page. Remove it before any real data goes in: it lets anyone sign in as any role.
- **Tell testers:** uploads are capped at 4 MB.

## Install

On the server, as a sudo user:

```bash
git clone <your-repo-url> /tmp/los && cd /tmp/los
sudo REPO_URL=<your-repo-url> DOMAIN=loans.example.com CERTBOT_EMAIL=you@example.com \
  bash backend/deploy/linux/install.sh
```

| Variable | Required | What it does |
| --- | --- | --- |
| `REPO_URL` | yes | The repository to clone into `/opt/los/app` |
| `DOMAIN` | yes | The site's hostname. Goes into the nginx site and `APP_URL`. |
| `BRANCH` | no | The branch to deploy (default `main`) |
| `CERTBOT_EMAIL` | no | With it, HTTPS is set up when `DOMAIN` already resolves |
| `CLAMAV=1` | no | Virus scanning of uploads with a local `clamd` (about 2 GB of memory) |

The clone in `/tmp/los` is only for running the script. The script clones the repository
again into `/opt/los/app`, as the `los` user, and works from there. You can delete
`/tmp/los` afterwards.

The script ends by checking `http://127.0.0.1:8000/healthz`. If Django doesn't answer within
30 seconds, the install fails there. Then it prints the remaining steps:

1. **Edit `/etc/los.env`** (at least `EMAIL_*`; see [The environment file](#the-environment-file)),
   then:
   ```bash
   sudo systemctl restart los-api los-worker los-beat
   ```
2. **HTTPS**, if it isn't set up yet: see [HTTPS](#https).
3. **Create the first administrator.** It asks for a password of 12 to 128 characters:
   ```bash
   sudo -i
   cd /opt/los/app/backend && set -a && . /etc/los.env && set +a
   sudo -u los --preserve-env .venv/bin/python manage.py create_admin you@example.com "Your Name"
   exit
   ```
   Run it as root, because only root can read `/etc/los.env`. Run it again to reset a
   forgotten admin password: an existing account with that email becomes an active admin
   with the new password.

Then [verify](#verify) the install and set up the workspace.

### Private repository

`git clone` needs credentials twice: for `/tmp/los` with your own access, and for
`/opt/los/app` as the `los` user. For the second, either:

- use an HTTPS URL with a personal access token (`https://<token>@github.com/<org>/<repo>.git`)
  as `REPO_URL`. The token is stored in `/opt/los/app/.git/config`, so use a read-only one; or
- use a read-only deploy key. Create the `los` user first (the script uses it if it exists),
  then the key:
  ```bash
  sudo useradd --system --create-home --home-dir /opt/los --shell /usr/sbin/nologin los
  sudo -u los mkdir -p -m 700 /opt/los/.ssh
  sudo -u los ssh-keygen -t ed25519 -f /opt/los/.ssh/id_ed25519 -N ""
  sudo cat /opt/los/.ssh/id_ed25519.pub     # add under the repository's Settings → Deploy keys
  sudo -u los ssh -T git@github.com         # accept the host key once
  ```
  Then run the script with the SSH URL (`git@github.com:<org>/<repo>.git`) as `REPO_URL`.

### What install.sh does

In order:

1. **Packages:** nginx, Postgres, Redis, git, ufw, certbot, Python 3 with `venv`, and the
   build tools. Node.js 22 from NodeSource, unless Node 22 or later is already installed.
   With `CLAMAV=1`, `clamav-daemon`.
2. **The `los` user** (home `/opt/los`), the state directory `/var/lib/los/blob`, and the
   clone in `/opt/los/app` (branch `BRANCH`).
3. **Redis:** listens on localhost only, gets a generated password (`requirepass`), writes
   every change to disk (`appendonly yes`) and never evicts keys (`maxmemory-policy
   noeviction`): drafts are hours of an applicant's work.
4. **Postgres and `/etc/los.env`**, only if `/etc/los.env` doesn't exist yet: creates the
   `los` user with a generated password and the `los_db` database, then writes
   `/etc/los.env` from `los.env.example` with `DOMAIN`, the database password, the Redis
   password and a new `LOS_SECRETS_KEY` filled in (`chmod 600`).
5. **ClamAV** (with `CLAMAV=1`): `clamd` on `127.0.0.1:3310`, `freshclam` for updates, and
   `CLAMAV_HOST`/`CLAMAV_PORT` added to `/etc/los.env`.
6. **The site:** `npm ci` and `npm run build` in `frontend/`.
7. **The backend:** a virtualenv in `backend/.venv`, `pip install -r requirements.txt`,
   `manage.py migrate`, and `manage.py check --deploy` (shown for review, never fatal).
   On an empty database, `migrate` creates the whole schema and the default rows.
8. **Services and nginx:** installs and starts `los-api`, `los-worker` and `los-beat`;
   installs the nginx site with `DOMAIN` filled in, removes nginx's default site, and
   reloads nginx; allows OpenSSH and nginx in `ufw` and turns `ufw` on.
9. **Health check** on `127.0.0.1:8000/healthz`.
10. **HTTPS** with certbot, when `CERTBOT_EMAIL` is set and `DOMAIN` resolves.

It doesn't create the first admin: that needs a password from you.

### Re-running install.sh

The script is safe to re-run if it stops midway. It never overwrites `/etc/los.env`, the
database or Redis's password. Three things to know:

- **It rewrites the nginx site** from `nginx-django.conf`, then, if a certificate for the
  domain already exists, runs certbot again to put HTTPS back. Check the end of its output
  for "HTTPS (existing certificate)".
- **It doesn't restart services that are already running.** After a re-run, restart them:
  `sudo systemctl restart los-api los-worker los-beat`.
- **It doesn't pull new code.** Use `update.sh` for that.

To add virus scanning later, re-run it with `CLAMAV=1`, then restart the services.

## The environment file

`/etc/los.env` holds every setting and secret. systemd reads it for the three services, and
`install.sh`/`update.sh` read it to run migrations. It is owned by root with mode `600`;
keep it that way.

```bash
sudo nano /etc/los.env
sudo systemctl restart los-api los-worker los-beat     # every change needs a restart
```

One `NAME=value` per line. Quotes are not needed, but a value with spaces or characters
such as `<` `>` `&` `$` must be in single quotes, for example
`DEFAULT_FROM_EMAIL='Loans <loans@example.com>'`. The scripts load the file into a shell,
and an unquoted value like that breaks them.

What `install.sh` fills in, and what you set:

| Variable | Set by | Notes |
| --- | --- | --- |
| `NODE_ENV=production` | the example | Keep it. Django reads this name: it makes the backend refuse to start without `APP_URL` or a secret key, marks session cookies `Secure`, hides the demo sign-ins and the wipe and retention tools, and never logs sign-in codes. |
| `APP_URL` | `install.sh` (`https://<DOMAIN>`) | Used in emailed links. Change it if the address changes. |
| `DATABASE_URL` | `install.sh` | See [The database URL](#the-database-url). |
| `REDIS_URL` | `install.sh` | Contains Redis's password, which must match `requirepass` in `/etc/redis/redis.conf`. |
| `LOS_SECRETS_KEY` | `install.sh` | Encrypts credentials saved in Settings. Also Django's `SECRET_KEY`, unless `DJANGO_SECRET_KEY` is set. Keep it stable and back it up. |
| `LOS_LOCAL_BLOB_DIR` | the example (`/var/lib/los/blob`) | Stored documents, outside the code so updates never touch them. The services can write only under `/var/lib/los`. |
| `TZ` | the example (`Africa/Lusaka`) | The time zone for dates and the daily maintenance |
| `LOS_MAINTENANCE_HOUR` | optional (default 3) | Local hour after which the daily maintenance runs |
| `LOS_DEV_LOG_CODES=false` | the example | Keep it `false` on a server. |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_USE_SSL`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` | **you** | SMTP for sign-in codes and invitations. Gmail needs an app password. |
| `SESSION_COOKIE_SECURE=false` | optional | Only for plain HTTP on an isolated, trusted network; see [HTTPS](#https). |
| `LENDER_NAME` | optional | The lender's legal name on offer letters and loan agreements, when it differs from the brand |
| `CLAMAV_HOST`, `CLAMAV_PORT` | `install.sh` with `CLAMAV=1` | Virus scanning of uploads |
| `LOS_DATA_WIPE_ENABLED`, `LOS_RETENTION_SETTINGS_ENABLED` | optional, off | Admin tools that delete records wholesale or change how long loan records are kept. Switch one on only while it's needed, then remove it and restart. |

The optional integrations (AI providers, the credit bureau, ZRA, the LMS, the geocoder, a
trusted client-IP header) are listed with their variables in
[`backend/deploy/docker/.env.example`](../deploy/docker/.env.example) and
[`backend/.env.example`](../.env.example). The same names work in `/etc/los.env`. AI
providers and the LMS connection can also be set up in Settings.

Never set `LOS_DEMO_ENABLED=true` on a server with real customer data.

### Build-time settings (`VITE_*`)

Anything starting with `VITE_` is baked into the site when it is built. Put them in
`/opt/los/app/frontend/.env.production`, for example:

```dotenv
VITE_CRB_ENABLED=false
VITE_MAP_TILE_URL=https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png
```

Then rebuild with `sudo bash /opt/los/app/backend/deploy/linux/update.sh`. The variables are
described in [`frontend/.env.example`](../../frontend/.env.example). Never put a secret in a
`VITE_` variable: it reaches every browser.

## The database URL

Postgres runs on the same server, so the URL is:

```dotenv
DATABASE_URL=postgres://los:<PASSWORD>@127.0.0.1:5432/los_db
```

- `los` is the database user, `los_db` the database, `5432` the default port.
- `install.sh` generates the password and writes the finished URL into `/etc/los.env`. To
  read it: `sudo grep DATABASE_URL /etc/los.env`.
- To change the password, use letters and digits only (`openssl rand -hex 16`). Characters
  such as `@ : / # ?` must be percent-encoded in a URL, and a bad one shows up as a
  connection error.
- A local connection needs no SSL setting. For a managed Postgres on another host, use its
  connection string and append `?sslmode=require`.
- Test it:
  ```bash
  sudo bash -c 'set -a; . /etc/los.env; psql "$DATABASE_URL" -c "select 1"'
  ```

## HTTPS

HTTPS is strongly recommended. With `NODE_ENV=production`, session cookies are `Secure`,
so browsers only send them over HTTPS.

**Set up by the install.** When `CERTBOT_EMAIL` is set and `DOMAIN` resolves, `install.sh`
runs certbot, which adds HTTPS and a redirect from HTTP to the nginx site.

**Set up later.** Point the domain's A record at the server's public IP, wait until
`dig +short <your domain>` prints it, then:

```bash
sudo certbot --nginx -d <your domain>
sudo certbot renew --dry-run          # renewal is scheduled automatically; this checks it
```

**Plain HTTP.** Set `APP_URL=http://<your domain>` and `SESSION_COOKIE_SECURE=false` in
`/etc/los.env`, then restart the services. Session cookies then travel unencrypted, so do
this only on an isolated, trusted network.

## Verify

```bash
curl -s https://<your domain>/healthz                  # {"ok":true} once Postgres answers
systemctl status los-api los-worker los-beat --no-pager
journalctl -u los-api -f                               # live logs
```

Then in a browser:

1. Sign in at `/admin/login`. The "try a role" demo sign-in must not appear.
2. Open **System health**. All checks should be green.
3. Submit a test application: the email code arrives, a document uploads, and you can open
   it from the case page.
4. In the workspace: publish your real terms and privacy notice (Settings → Terms and
   privacy), set the loan products, replace the placeholder credit rule thresholds, and
   turn on two-step sign-in for admins and officers. Enter the LMS connection when the LMS
   team provides it.

## Updating

```bash
sudo bash /opt/los/app/backend/deploy/linux/update.sh
```

In order, it:

1. pulls the checked-out branch (`git pull --ff-only`, as `los`);
2. builds the site into `frontend/dist` (`npm ci`, `npm run build`). nginx serves the new
   site as soon as the build finishes;
3. installs the backend's requirements into `backend/.venv`;
4. applies new migrations (`manage.py migrate`);
5. copies the three unit files to `/etc/systemd/system/`, reloads systemd and restarts
   `los-api`, `los-worker` and `los-beat`;
6. checks `http://127.0.0.1:8000/healthz`.

If any step fails, the script stops there and nothing is restarted: the services keep
running the code they started with. The files on disk are already the new version, though,
so fix the cause and run `update.sh` again.

The pull fails if someone edited a tracked file in `/opt/los/app`. Untracked files, such as
`frontend/.env.production`, are fine.

What `update.sh` does not change:

- **`/etc/los.env`.** When a release adds a variable to `los.env.example`, add it yourself
  and restart the services.
- **The nginx site.** When a release changes `nginx-django.conf`, see
  [Changing the nginx site](#changing-the-nginx-site).
- **Redis, Postgres and ClamAV settings.**

To deploy a different branch:

```bash
sudo -u los git -C /opt/los/app checkout <branch>
sudo bash /opt/los/app/backend/deploy/linux/update.sh
```

### Changing the nginx site

`update.sh` never changes the nginx site. To install a new `nginx-django.conf`, re-run
`install.sh`, or run the same commands it runs, then put HTTPS back with certbot (it reuses
the certificate):

```bash
sudo sed "s#loans.example.com#<your domain>#" /opt/los/app/backend/deploy/linux/nginx-django.conf \
  | sudo tee /etc/nginx/sites-available/los > /dev/null
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d <your domain>
```

Copying the file replaces anything you changed in `/etc/nginx/sites-available/los` by hand,
such as the `Host` fix in [Troubleshooting](#troubleshooting). Make those changes again.

## Daily maintenance

Celery beat (`los-beat`) checks every 10 minutes. After `LOS_MAINTENANCE_HOUR` (default 3,
server local time), the first check claims the day and the worker runs the maintenance.
Among other things, it expires offers, applies the retention periods, retries due LMS
syncs, and deletes the files of drafts that have expired.

- **The day's lock:** `los:cron:daily:<YYYY-MM-DD>` in Redis, for 36 hours.
- **The run mutex:** `los:cron:running`, at most 2 hours. Only the holder can release it.
- **Interrupted runs:** if the worker dies mid-run, the next check after the mutex expires
  takes the run over. That can be up to 2 h 10 min later. The replay repeats nothing that
  must happen once:
  - no second offer-expiry email;
  - no second overdue digest (`los:cron:digest:<date>`);
  - no automatic re-send of an interrupted LMS hand-off, which is marked `uncertain` for an
    officer to check.

  `backend/tests/test_maintenance_recovery.py` covers this.
- **One beat per installation.** Never run a second `los-beat`.
- **No cron job.** nginx answers `/api/cron/` with 404; nothing outside needs it.
- **System health → Run now:** always runs, but waits for any run in progress.
- **Manual recovery** (for a run that died, or a step that failed):
  1. Delete the day's lock:
     ```bash
     sudo bash -c 'set -a; . /etc/los.env; redis-cli -u "$REDIS_URL" DEL los:cron:daily:2026-12-15'
     ```
  2. Only if no worker is running, also delete `los:cron:running` the same way.
  3. Wait for the next beat check, or press **Run now**.

  Steps pick their work by state, so a failed step's work is also caught up by the next
  day's run.

The summary is in System health, and in `journalctl -u los-worker` as
`daily maintenance done: {...}`.

## Backups

Back up all three; the database alone is not enough.

```bash
sudo mkdir -p /backups
sudo -u postgres pg_dump --format=custom los_db | sudo tee /backups/los_db_$(date +%F).dump > /dev/null
sudo tar czf /backups/los_files_$(date +%F).tgz /var/lib/los /etc/los.env
```

- The dump is in Postgres's custom format: restore it with `pg_restore`.
- `/var/lib/los` holds the stored documents (`blob/`).
- `/etc/los.env` holds `LOS_SECRETS_KEY`. Losing it means re-entering the LMS, SMS and AI
  credentials in Settings.
- Redis is not in these backups. Restored on a new server, applicants' unfinished drafts
  and pending sign-in codes are gone.

Copy the backups off the server.

## Environment, API documentation and demo sign-in

- **Environment:** Django starts only when `NODE_ENV` in `/etc/los.env` is exactly `production`, `test` or `development`. Use `production`, or `test` on a server that only testers use. `DJANGO_ENV` isn't needed; if it's there, it must say the same. `install.sh` and `update.sh` check this before they change anything, then run `manage.py check`. Otherwise the reason is in `journalctl -u los-api`.
- **API documentation:** `/api/docs`, `/api/redoc` and `/api/schema` answer 404 in production. `LOS_API_DOCS_ENABLED=true` in `/etc/los.env` shows them to signed-in administrators only. Their files come from this server, not from another site.
- **Demo sign-in:** Django refuses it in production, even with `LOS_DEMO_ENABLED=true`. Sample users' existing sessions and passwords stop working too.
- **On a `test` server with a real address:** both are off until `LOS_API_DOCS_ENABLED=true` or `LOS_DEMO_ENABLED=true` turns them on, and then they're open to anyone who can reach the server.

## Logs

| What | Where |
| --- | --- |
| Requests and API errors | `journalctl -u los-api` |
| Background work and maintenance | `journalctl -u los-worker` |
| Schedule | `journalctl -u los-beat` |
| Redis | `journalctl -u redis-server` |
| nginx | `/var/log/nginx/access.log`, `/var/log/nginx/error.log` |

Add `-f` to follow, or `-n 50` for the last 50 lines.

## Troubleshooting

| Symptom | Likely cause and fix |
| --- | --- |
| `curl /healthz` gives 503 | Django can't reach Postgres. `journalctl -u los-api -n 50`. Usually a wrong `DATABASE_URL` or Postgres not running (`systemctl status postgresql`). |
| 502 Bad Gateway from nginx | `los-api` is down: `systemctl status los-api`, then `journalctl -u los-api -n 50`. |
| `los-api` won't start: `ImproperlyConfigured` | `APP_URL` or `LOS_SECRETS_KEY` is missing from `/etc/los.env`. |
| `password authentication failed` | The password in `DATABASE_URL` differs from the database user's, or it has unencoded special characters. Reset: `sudo -u postgres psql -c "ALTER USER los PASSWORD 'new'"` and update `/etc/los.env`. |
| Redis errors (`NOAUTH`, `Connection refused`) | `systemctl status redis-server`. The password in `REDIS_URL` must match `requirepass` in `/etc/redis/redis.conf`. |
| Site loads but sign-in loops or fails | The site is on plain HTTP, so the browser drops the `Secure` cookie. Set up [HTTPS](#https), or set `SESSION_COOKIE_SECURE=false` and restart. |
| Every form fails with "Cross-origin requests are not allowed" | A tunnel is changing the `Host` header. In `/etc/nginx/sites-available/los`, replace `proxy_set_header Host $host;` with `proxy_set_header Host YOUR.DOMAIN;` and reload nginx. |
| No emails arrive | Check `EMAIL_*` in `/etc/los.env`, then `journalctl -u los-api -u los-worker`. Gmail needs an app password. |
| Upload fails with 413 | The file is over 4 MB, or nginx's `client_max_body_size` (6 MB) was lowered. |
| Edits to `/etc/los.env` have no effect | `sudo systemctl restart los-api los-worker los-beat` |
| `install.sh` or `update.sh` fails right after reading `/etc/los.env` | A value with spaces or shell characters isn't quoted. See [The environment file](#the-environment-file). |
| Daily maintenance hasn't run | `systemctl status los-beat los-worker`, then `journalctl -u los-worker`. See [Daily maintenance](#daily-maintenance). |
| The site still shows the old version after an update | The browser revalidates the page on every visit, so check that the build in `update.sh` succeeded. |
| certbot fails | Port 80 is blocked by the cloud firewall, or DNS doesn't point here yet (`dig +short <your domain>`). |
| HTTPS gone after re-running `install.sh` | It rewrites the nginx site. Run `sudo certbot --nginx -d <your domain>`. |

## Things to know

- **Only nginx faces the internet.** `ufw` allows SSH, 80 and 443. gunicorn (8000), Redis
  (6379) and `clamd` (3310) listen on localhost only, and Postgres (5432) stays closed.
- **Never serve `/local-blob/`.** Stored documents (NRCs, bank statements) are opened only
  through the signed-in API. The nginx site returns 404 for `/local-blob/`.
- **Uploads:** 4 MB per file; nginx allows 6 MB.
- **AI document checks** take up to 85 seconds. gunicorn and nginx both allow 130.
- **Stopping the worker** lets it finish the task in hand: allow up to 150 seconds.
- **Run one server.** Postgres, Redis and the documents folder are all local to this machine.

## A server that ran Node

This guide and its scripts are for the Django-only setup. A server that still runs the Node
backend moves over with [DEPLOY-CUTOVER.md](DEPLOY-CUTOVER.md), using the cut-over tools of
the release before Node was removed. Finish that first.

After the cut-over, the first `update.sh` to this version builds the site into
`/opt/los/app/frontend/dist`. The cut-over's nginx site still serves `/opt/los/app/dist` and
includes `/etc/nginx/los-routes.conf`, so install the new site as in
[Changing the nginx site](#changing-the-nginx-site).
