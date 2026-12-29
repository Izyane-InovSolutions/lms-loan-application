#!/usr/bin/env bash
# Django on the systemd/nginx server set up by deploy/setup.sh. Run as root from /opt/los/app.
# Three steps, each safe to re-run (backend/docs/DEPLOY-LINUX-DJANGO.md, DEPLOY-CUTOVER.md):
#
#   sudo bash backend/deploy/linux/install-django.sh prepare   Redis, the Python environment,
#        Django's migrations, the three services and the new nginx site with EVERY route group
#        still on Node. Node moves from its file store (LOS_LOCAL_KV_FILE) to the same Redis,
#        its saved drafts and codes copied over first (a restart of a few seconds), so Node and
#        Django share every draft, code and lock from then on. Beat stays off (Node's cron runs).
#   sudo bash backend/deploy/linux/install-django.sh switch [group...]   move groups to Django
#        (all when none named). Moving the last group also stops Node, turns beat on and the
#        old cron job off.
#   sudo bash backend/deploy/linux/install-django.sh rollback [group...]  move groups back to Node
#        (all when none named: beat off, cron job back, Node keeps serving).
#
# Requires the owner's go-ahead before `switch` on production (DEPLOY-CUTOVER.md).
set -euo pipefail
APP=/opt/los/app
BACKEND=$APP/backend
ROUTES=/etc/nginx/los-routes.conf
GROUPS_ALL="auth cases workflow settings partners cron default"
step="${1:?usage: install-django.sh prepare|switch|rollback [group...]}"; shift || true
[ "$(id -u)" = 0 ] || { echo "Run as root." >&2; exit 1; }
[ -f /etc/los.env ] || { echo "/etc/los.env is missing: run deploy/setup.sh first." >&2; exit 1; }

# Django starts only in a named environment (los/settings.py), and Node without one runs as on a
# developer's machine, demo sign-in included. Checked before anything is changed, in the file alone:
# what this shell has set doesn't reach the services.
require_environment() {
  named=$(unset NODE_ENV; . /etc/los.env; echo "${NODE_ENV:-}")
  django=$(unset DJANGO_ENV; . /etc/los.env; echo "${DJANGO_ENV:-$named}")
  if [ "$named" != production ] && [ "$named" != test ] || [ "$django" != "$named" ]; then
    echo "Set NODE_ENV=production in /etc/los.env (a server only testers use: test), and DJANGO_ENV to the same or not at all." >&2
    echo "Now: NODE_ENV=\"$named\" DJANGO_ENV=\"$django\". Nothing was changed." >&2
    exit 1
  fi
}
manage() { (set -a; . /etc/los.env; set +a; cd "$BACKEND" && sudo -u los --preserve-env "$BACKEND/.venv/bin/python" manage.py "$@"); }
# Every name is checked before any line changes: a typo must not leave the routes file edited
# but nginx not reloaded (the next reload, for any reason, would then move that group).
check_groups() {
  for group in "$@"; do
    case " $GROUPS_ALL " in *" $group "*) ;; *) echo "Unknown group $group (one of: $GROUPS_ALL)" >&2; exit 1 ;; esac
  done
}
set_group() { sed -i -E "s/^(    $1 +)los_[a-z]+;/\1$2;/" "$ROUTES"; }  # set_group <group> <los_django|los_node>
reload_nginx() { nginx -t && systemctl reload nginx; }
none_on() { ! grep -qE "^    [a-z]+ +$1;" "$ROUTES"; }  # none_on los_node: every group is on Django

case "$step" in
  prepare)
    require_environment
    apt-get update
    apt-get install -y redis-server python3 python3-venv python3-dev build-essential libpq-dev
    # Drafts are hours of an applicant's work: append to disk, never evict, local only, password.
    if ! grep -q '^REDIS_URL=' /etc/los.env; then
      REDIS_PASSWORD=$(openssl rand -hex 24)
      # Only the live bind line: the commented examples (# bind 192.168.1.100 …) stay comments.
      sed -i -E 's/^#? *appendonly .*/appendonly yes/; s/^#? *maxmemory-policy .*/maxmemory-policy noeviction/; s/^bind .*/bind 127.0.0.1 -::1/' /etc/redis/redis.conf
      grep -q '^bind ' /etc/redis/redis.conf || echo "bind 127.0.0.1 -::1" >> /etc/redis/redis.conf
      grep -q '^requirepass ' /etc/redis/redis.conf && sed -i "s/^requirepass .*/requirepass $REDIS_PASSWORD/" /etc/redis/redis.conf \
        || echo "requirepass $REDIS_PASSWORD" >> /etc/redis/redis.conf
      echo "REDIS_URL=redis://:$REDIS_PASSWORD@127.0.0.1:6379/0" >> /etc/los.env
      chmod 600 /etc/los.env
    fi
    systemctl enable --now redis-server
    systemctl restart redis-server
    [ -x "$BACKEND/.venv/bin/python" ] || sudo -u los python3 -m venv "$BACKEND/.venv"
    sudo -u los "$BACKEND/.venv/bin/pip" install --upgrade pip
    sudo -u los "$BACKEND/.venv/bin/pip" install -r "$BACKEND/requirements.txt"
    manage check   # any other setting Django refuses to start with, while Node is still serving
    # Node prefers REDIS_URL to its file store: copy the file's live drafts and codes into Redis
    # while Node is stopped, then restart it on Redis (api/_lib/kv.js). A Node already stopped by
    # the cut-over (a re-run of prepare) stays stopped.
    KV_FILE=$(set -a; . /etc/los.env; set +a; echo "${LOS_LOCAL_KV_FILE:-}")
    if [ -n "$KV_FILE" ] && [ -f "$KV_FILE" ] && [ ! -f "$KV_FILE.imported" ]; then
      node_was_active=false; systemctl is-active --quiet los && node_was_active=true
      systemctl stop los
      manage import_local_kv "$KV_FILE" --apply
      cp -p "$KV_FILE" "$KV_FILE.imported"
      if $node_was_active; then systemctl start los; fi
    else
      systemctl try-restart los
    fi
    # Node's migrator first (Drizzle is frozen at 0022; this only confirms it), then Django's,
    # which on this existing database changes no LOS table (backend/deploy/rehearsal/takeover.sh).
    (set -a; . /etc/los.env; set +a; cd "$APP" && sudo -u los --preserve-env=DATABASE_URL npm run db:migrate)
    manage migrate --noinput
    manage check --deploy --fail-level ERROR || true
    cp "$BACKEND/deploy/linux/los-api.service" "$BACKEND/deploy/linux/los-worker.service" "$BACKEND/deploy/linux/los-beat.service" /etc/systemd/system/
    systemctl daemon-reload
    systemctl enable --now los-api los-worker
    # Every group on Node until `switch`; keep an existing routes file (a re-run changes nothing).
    if [ ! -f "$ROUTES" ]; then
      sed -E 's/los_django;/los_node;/' "$BACKEND/deploy/linux/los-routes.conf" > "$ROUTES"
    fi
    # Beat runs only once every group is on Django (then /etc/cron.d/los is gone). A re-run after
    # the cut-over must not turn it off, or nothing would run the daily maintenance.
    if none_on los_node; then systemctl enable --now los-beat; else systemctl disable --now los-beat 2>/dev/null || true; fi
    DOMAIN=$(sed -n 's/^ *server_name \([^;]*\);/\1/p' /etc/nginx/sites-available/los | head -1)
    # Keep Node's site once; a re-run finds this site already installed and keeps no copy of it.
    grep -q 'los-routes.conf' /etc/nginx/sites-available/los \
      || cp /etc/nginx/sites-available/los "/etc/nginx/sites-available/los.node-$(date +%Y%m%d%H%M%S)"
    # certbot added its own lines to the old site; keep them by re-running it afterwards.
    sed "s#loans.example.com#$DOMAIN#" "$BACKEND/deploy/linux/nginx-django.conf" > /etc/nginx/sites-available/los
    reload_nginx
    if [ -d "/etc/letsencrypt/live/$DOMAIN" ]; then certbot --nginx -d "$DOMAIN" --reinstall --redirect --non-interactive; fi
    sleep 2
    curl -fsS http://127.0.0.1:8000/healthz   # set -e: a Django that does not answer fails prepare
    echo "  Django is up. Route groups:"; grep -E '^    [a-z]+ ' "$ROUTES"
    ;;
  switch)
    require_environment
    targets="${*:-$GROUPS_ALL}"
    check_groups $targets
    for group in $targets; do set_group "$group" los_django; done
    reload_nginx
    if none_on los_node; then
      # Every group on Django: the daily run moves to beat, and Node stops (kept installed).
      rm -f /etc/cron.d/los
      systemctl enable --now los-beat
      sleep 25   # nginx's old workers finish requests already sent to Node
      systemctl disable --now los
    fi
    echo "Route groups now:"; grep -E '^    [a-z]+ ' "$ROUTES"
    ;;
  rollback)
    targets="${*:-$GROUPS_ALL}"
    check_groups $targets
    if ! systemctl is-active --quiet los; then
      systemctl enable --now los
      for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:3001/healthz >/dev/null 2>&1 && break; sleep 1; done
    fi
    for group in $targets; do set_group "$group" los_node; done
    if none_on los_django; then
      systemctl disable --now los-beat
      cp "$APP/deploy/los-cron" /etc/cron.d/los && chmod 644 /etc/cron.d/los
    fi
    reload_nginx
    echo "Route groups now:"; grep -E '^    [a-z]+ ' "$ROUTES"
    ;;
  *)
    echo "usage: install-django.sh prepare|switch|rollback [group...]" >&2; exit 2 ;;
esac
