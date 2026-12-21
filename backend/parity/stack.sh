#!/usr/bin/env bash
# Runs an isolated parity stack ("slot"): its own Postgres, Redis and Mailpit (compose.yaml)
# plus the Django backend, on ports offset by 10 × slot, so several can run side by side.
#
#   bash backend/parity/stack.sh up             [slot]           start the services, then Django; waits until healthy
#   bash backend/parity/stack.sh restart-django [slot]           restart only Django
#   bash backend/parity/stack.sh test           [slot] [args…]   run pytest against that slot
#   bash backend/parity/stack.sh down           [slot]           stop Django and remove the services
#
# Django listens on 127.0.0.1:53002 + 10 × slot, runs from backend/ with stack.env and the slot's
# Postgres/Redis/Mailpit, creates the schema with `manage.py migrate` (db.0001_initial runs the
# Drizzle SQL on the empty database), and runs background tasks inline
# (CELERY_TASK_ALWAYS_EAGER), as there is no Celery worker in a slot.
#
# PARITY_ZRA_UAT=1 (with up / restart-django) starts Django as a test environment (NODE_ENV=test)
# with the ZRA UAT gate open, for tests/test_zra_uat.py. Only there does Django have demo access
# (fix #19), so the tests marked `demo` run there too. Compare every other test on a stack started
# without it, where Django runs as production, as Node did when the snapshots were recorded.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
command="${1:?usage: stack.sh up|restart-django|test|down [slot]}"
slot="${2:-0}"
shift $(( $# >= 2 ? 2 : $# ))

offset=$(( slot * 10 ))
export PARITY_SLOT="$slot"
export PARITY_PG_PORT=$(( 55432 + offset ))
export PARITY_REDIS_PORT=$(( 56379 + offset ))
export PARITY_SMTP_PORT=$(( 51025 + offset ))
export PARITY_MAIL_PORT=$(( 58025 + offset ))
export PARITY_DJANGO_PORT=$(( 53002 + offset ))
export PARITY_STUB_PORT=$(( 57001 + offset ))
run="$here/.run/slot-$slot"
compose=(docker compose --env-file "$here/stack.env" -f "$here/compose.yaml" -p "los-parity-$slot")

python="$repo/backend/.venv/Scripts/python"
[ -x "$python" ] || python="$repo/backend/.venv/bin/python"

stop_django() {
  if [ -f "$run/django.pid" ]; then
    kill "$(cat "$run/django.pid")" 2> /dev/null || true
    rm -f "$run/django.pid"
  fi
  # Wait for the port to be free (a killed process can hold it for a moment).
  for _ in $(seq 1 50); do
    curl -s -m 1 "http://127.0.0.1:$PARITY_DJANGO_PORT/healthz" > /dev/null || return 0
    sleep 0.2
  done
  echo "slot $slot: Django port $PARITY_DJANGO_PORT is still occupied; refusing a false restart" >&2
  return 1
}

# stack.env plus the slot's ports, with Django's own address.
django_env() {
  # stack.env names the environment with NODE_ENV; a DJANGO_ENV left in the caller's shell would
  # contradict it, and Django refuses to start then (los/settings.py). LOS_PROBE_URL and the rest
  # of the caller's environment pass through.
  unset DJANGO_ENV
  set -a
  # shellcheck disable=SC1091
  source "$here/stack.env"
  set +a
  export PORT="$PARITY_DJANGO_PORT"
  export APP_URL="http://127.0.0.1:$PARITY_DJANGO_PORT"
  export DATABASE_URL="postgres://los:parity@127.0.0.1:$PARITY_PG_PORT/los_parity"
  export REDIS_URL="redis://127.0.0.1:$PARITY_REDIS_PORT"
  export EMAIL_PORT="$PARITY_SMTP_PORT"
  # ZRA's origin only (a path makes it "not configured"); the stub answers at its root.
  export ZRA_BASE_URL="http://127.0.0.1:$PARITY_STUB_PORT"
  export ZRA_ALLOW_HTTP_UAT=true
  export LOS_LOCAL_BLOB_DIR="$run/django/blob"
  export CELERY_TASK_ALWAYS_EAGER=true
  if [ "${PARITY_ZRA_UAT:-}" = "1" ]; then
    # Credentials match backend/parity/stubs/zra.py.
    export NODE_ENV=test ZRA_UAT_MODE=true ZRA_UAT_SMOKE_ENABLED=true
    export ZRA_API_KEY=parity-zra-api-key ZRA_USERNAME=parity-zra-user ZRA_PASSWORD=parity-zra-password
  fi
}

start_django() {
  if curl -s -m 1 "http://127.0.0.1:$PARITY_DJANGO_PORT/healthz" > /dev/null; then
    echo "slot $slot: Django port $PARITY_DJANGO_PORT is already occupied" >&2
    return 1
  fi
  mkdir -p "$run/django/blob"
  (
    django_env
    cd "$repo/backend"
    "$python" manage.py migrate --noinput > "$run/django-migrate.log" 2>&1 || {
      echo "slot $slot: Django migrations failed; see $run/django-migrate.log" >&2
      exit 1
    }
    nohup "$python" -m waitress --host=127.0.0.1 --port="$PARITY_DJANGO_PORT" --threads=8 los.wsgi:application > "$run/django.log" 2>&1 &
    echo $! > "$run/django.pid"
  )
  for _ in $(seq 1 60); do
    if curl -sf "http://127.0.0.1:$PARITY_DJANGO_PORT/healthz" > /dev/null; then
      echo "slot $slot: Django on http://127.0.0.1:$PARITY_DJANGO_PORT"
      return 0
    fi
    sleep 1
  done
  echo "slot $slot: Django did not become healthy; see $run/django.log" >&2
  return 1
}

case "$command" in
  up)
    "${compose[@]}" up -d --wait
    mkdir -p "$run"
    start_django
    ;;
  restart-django)
    stop_django
    start_django
    ;;
  test)
    cd "$here"
    exec "$python" -m pytest "$@"
    ;;
  down)
    stop_django
    "${compose[@]}" down -v
    rm -rf "$run"
    ;;
  *)
    echo "usage: stack.sh up|restart-django|test|down [slot]" >&2
    exit 2
    ;;
esac
