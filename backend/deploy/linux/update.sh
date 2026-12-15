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

sudo -u los git -C "$APP" pull --ff-only
(cd "$APP/frontend" && sudo -u los npm ci && sudo -u los npm run build)
sudo -u los "$BACKEND/.venv/bin/pip" install -r "$BACKEND/requirements.txt"
# /etc/los.env exists only on the server.
# shellcheck disable=SC1091
(set -a; . /etc/los.env; set +a; cd "$BACKEND" && sudo -u los --preserve-env "$BACKEND/.venv/bin/python" manage.py migrate --noinput)

# A changed unit file takes effect with the restart.
cp "$LINUX/los-api.service" "$LINUX/los-worker.service" "$LINUX/los-beat.service" /etc/systemd/system/
systemctl daemon-reload
systemctl restart los-api los-worker los-beat
for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:8000/healthz > /dev/null 2>&1 && break; sleep 1; done
curl -fsS http://127.0.0.1:8000/healthz || { echo "Django is not answering: journalctl -u los-api" >&2; exit 1; }
echo
