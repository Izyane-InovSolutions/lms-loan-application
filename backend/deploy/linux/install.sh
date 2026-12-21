#!/usr/bin/env bash
# One-time server setup for Ubuntu 22.04/24.04: the Django backend (gunicorn, Celery worker and
# beat under systemd) and the site (built once, served by nginx). Run as root from a clone of
# the repository:
#
#   sudo REPO_URL=<git url> DOMAIN=loans.example.com bash backend/deploy/linux/install.sh
#
# Optional: BRANCH (default main); CERTBOT_EMAIL (with it, HTTPS is set up when DOMAIN already
# resolves); CLAMAV=1 (virus scanning of uploads with a local clamd, about 2 GB of memory).
# Safe to re-run if it stops midway: nothing that exists is overwritten (/etc/los.env, the
# database, Redis's password). It stops before the first admin, which needs a password from you.
set -euo pipefail
: "${REPO_URL:?set REPO_URL}" "${DOMAIN:?set DOMAIN}"
[ "$(id -u)" = 0 ] || { echo "Run as root." >&2; exit 1; }
APP=/opt/los/app
BACKEND=$APP/backend
FRONTEND=$APP/frontend
LINUX=$BACKEND/deploy/linux
# Django starts only in a named environment (los/settings.py reads DJANGO_ENV, or NODE_ENV, and the
# two must agree when both are set). Checked in the file alone, since what this shell has set doesn't
# reach the services, and before anything changes. A server is production, or test if only testers use it.
# shellcheck disable=SC1091
require_environment() {
  local node django named
  node=$(unset NODE_ENV; . /etc/los.env; echo "${NODE_ENV:-}")
  django=$(unset DJANGO_ENV; . /etc/los.env; echo "${DJANGO_ENV:-}")
  named="${django:-$node}"
  if { [ "$named" != production ] && [ "$named" != test ]; } || { [ -n "$node" ] && [ "$node" != "$named" ]; }; then
    echo "Set NODE_ENV=production in /etc/los.env (test on a server only testers use), and DJANGO_ENV to the same or not at all." >&2
    echo "Now: NODE_ENV=\"$node\" DJANGO_ENV=\"$django\". Nothing was changed." >&2
    exit 1
  fi
}
[ ! -f /etc/los.env ] || require_environment   # a re-run: before anything changes

echo "== Packages"
apt-get update
apt-get install -y nginx postgresql redis-server git ufw certbot python3-certbot-nginx curl openssl \
  python3 python3-venv python3-dev build-essential libpq-dev
# Node only builds the site (Vite 7 needs 20.19+ or 22.12+); nothing runs on it.
if ! command -v node > /dev/null || [ "$(node -v | cut -d. -f1 | tr -d v)" -lt 22 ]; then
  curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
  apt-get install -y nodejs
fi
if [ "${CLAMAV:-}" = "1" ]; then
  apt-get install -y clamav-daemon
fi

echo "== The los user and the code"
id los > /dev/null 2>&1 || useradd --system --create-home --home-dir /opt/los --shell /usr/sbin/nologin los
mkdir -p /var/lib/los/blob && chown -R los:los /var/lib/los
chmod o+rx /opt/los
[ -d "$APP/.git" ] || sudo -u los git clone -b "${BRANCH:-main}" "$REPO_URL" "$APP"

echo "== Redis: local only, a password, appended to disk, never evicting (drafts are hours of work)"
sed -i -E 's/^#? *appendonly .*/appendonly yes/; s/^#? *maxmemory-policy .*/maxmemory-policy noeviction/; s/^bind .*/bind 127.0.0.1 -::1/' /etc/redis/redis.conf
grep -q '^bind ' /etc/redis/redis.conf || echo "bind 127.0.0.1 -::1" >> /etc/redis/redis.conf
if grep -q '^requirepass ' /etc/redis/redis.conf; then
  REDIS_PASSWORD=$(sed -n 's/^requirepass //p' /etc/redis/redis.conf | head -1)
else
  REDIS_PASSWORD=$(openssl rand -hex 24)
  echo "requirepass $REDIS_PASSWORD" >> /etc/redis/redis.conf
fi
systemctl enable redis-server
systemctl restart redis-server

echo "== Postgres and /etc/los.env"
if [ ! -f /etc/los.env ]; then
  # Safe to re-run after a failed attempt: an existing role just gets the new password.
  DB_PASSWORD=$(openssl rand -hex 16)
  if [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_roles WHERE rolname='los'")" = 1 ]; then
    sudo -u postgres psql -c "ALTER USER los WITH PASSWORD '$DB_PASSWORD'"
  else
    sudo -u postgres psql -c "CREATE USER los WITH PASSWORD '$DB_PASSWORD'"
  fi
  [ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname='los_db'")" = 1 ] \
    || sudo -u postgres psql -c "CREATE DATABASE los_db OWNER los"
  sed -e "s#loans.example.com#$DOMAIN#" \
      -e "s#CHANGE_ME_REDIS#$REDIS_PASSWORD#" \
      -e "s#CHANGE_ME#$DB_PASSWORD#" \
      -e "s#^LOS_SECRETS_KEY=.*#LOS_SECRETS_KEY=$(openssl rand -base64 32)#" \
      "$LINUX/los.env.example" > /etc/los.env
  chmod 600 /etc/los.env
  echo "Wrote /etc/los.env - edit the EMAIL_* settings before going live."
fi
require_environment
if [ "${CLAMAV:-}" = "1" ]; then
  # clamd listens on a local TCP port, which the backend's scanner connects to.
  grep -q '^TCPSocket ' /etc/clamav/clamd.conf || printf 'TCPSocket 3310\nTCPAddr 127.0.0.1\n' >> /etc/clamav/clamd.conf
  systemctl enable clamav-freshclam clamav-daemon
  systemctl restart clamav-daemon
  grep -q '^CLAMAV_HOST=' /etc/los.env || printf 'CLAMAV_HOST=127.0.0.1\nCLAMAV_PORT=3310\n' >> /etc/los.env
fi

echo "== The site"
(cd "$FRONTEND" && sudo -u los npm ci && sudo -u los npm run build)

echo "== The backend"
[ -x "$BACKEND/.venv/bin/python" ] || sudo -u los python3 -m venv "$BACKEND/.venv"
sudo -u los "$BACKEND/.venv/bin/pip" install --upgrade pip
sudo -u los "$BACKEND/.venv/bin/pip" install -r "$BACKEND/requirements.txt"
# /etc/los.env exists only on the server.
# shellcheck disable=SC1091
manage() { (set -a; . /etc/los.env; set +a; cd "$BACKEND" && sudo -u los --preserve-env "$BACKEND/.venv/bin/python" manage.py "$@"); }
manage check   # any setting Django refuses to start with, before the schema or the services change
manage migrate --noinput
manage check --deploy --fail-level ERROR || true   # shown for review; as before, not fatal

echo "== Services and nginx"
cp "$LINUX/los-api.service" "$LINUX/los-worker.service" "$LINUX/los-beat.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now los-api los-worker los-beat
sed "s#loans.example.com#$DOMAIN#" "$LINUX/nginx-django.conf" > /etc/nginx/sites-available/los
ln -sf /etc/nginx/sites-available/los /etc/nginx/sites-enabled/los
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx
ufw allow OpenSSH && ufw allow 'Nginx Full' && ufw --force enable

for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:8000/healthz > /dev/null 2>&1 && break; sleep 1; done
# set -e: a Django that does not answer fails the install.
curl -fsS http://127.0.0.1:8000/healthz || { echo "Django is not answering: journalctl -u los-api" >&2; exit 1; }
echo

if [ -d "/etc/letsencrypt/live/$DOMAIN" ]; then
  # A re-run: the nginx site above replaced the one certbot had changed; put its certificate back.
  echo "== HTTPS (existing certificate)"
  certbot --nginx -d "$DOMAIN" --reinstall --redirect --non-interactive \
    || echo "certbot failed. Run it again: certbot --nginx -d $DOMAIN --reinstall --redirect"
elif [ -n "${CERTBOT_EMAIL:-}" ] && getent ahosts "$DOMAIN" > /dev/null; then
  echo "== HTTPS"
  certbot --nginx -d "$DOMAIN" --redirect --agree-tos --non-interactive -m "$CERTBOT_EMAIL" \
    || echo "certbot failed (is DNS for $DOMAIN pointing here?). Run it again later: certbot --nginx -d $DOMAIN"
fi

cat <<MSG

Done. Next:
  1. Edit /etc/los.env (EMAIL_*), then: systemctl restart los-api los-worker los-beat
  2. If HTTPS isn't set up yet: point DNS for $DOMAIN at this server, then: certbot --nginx -d $DOMAIN
  3. Create the first admin (asks for the password):
     cd $BACKEND && set -a && . /etc/los.env && set +a && sudo -u los --preserve-env .venv/bin/python manage.py create_admin you@$DOMAIN "Your Name"
  Updates after that: sudo bash $LINUX/update.sh
MSG
