#!/usr/bin/env bash
# Pull, rebuild the site, update the backend, migrate and restart. Run as root on the server:
#
#   sudo bash /opt/los/app/backend/deploy/linux/update.sh
#
# The site is built into frontend/dist before anything restarts, and a failed migration stops
# the update with the running services left alone.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run as root." >&2; exit 1; }
APP=/opt/los/app
BACKEND=$APP/backend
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
require_environment

sudo -u los git -C "$APP" pull --ff-only
(cd "$APP/frontend" && sudo -u los npm ci && sudo -u los npm run build)
sudo -u los "$BACKEND/.venv/bin/pip" install -r "$BACKEND/requirements.txt"
# /etc/los.env exists only on the server.
# shellcheck disable=SC1091
manage() { (set -a; . /etc/los.env; set +a; cd "$BACKEND" && sudo -u los --preserve-env "$BACKEND/.venv/bin/python" manage.py "$@"); }
# Any setting the new code refuses to start with stops the update here, with the services untouched.
manage check
manage migrate --noinput

# A changed unit file takes effect with the restart.
cp "$LINUX/los-api.service" "$LINUX/los-worker.service" "$LINUX/los-beat.service" /etc/systemd/system/
systemctl daemon-reload
systemctl restart los-api los-worker los-beat
for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:8000/healthz > /dev/null 2>&1 && break; sleep 1; done
curl -fsS http://127.0.0.1:8000/healthz || { echo "Django is not answering: journalctl -u los-api" >&2; exit 1; }
echo
