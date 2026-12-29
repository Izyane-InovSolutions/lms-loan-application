#!/usr/bin/env bash
# Runs an isolated parity stack ("slot"): its own Postgres, Redis and Mailpit (compose.yaml)
# plus the Node backend, on ports offset by 10 × slot, so several can run side by side.
#
#   bash backend/parity/stack.sh up           [slot]           start (and migrate); waits until healthy
#   bash backend/parity/stack.sh restart-node [slot]           restart only Node (fresh process memory)
#   bash backend/parity/stack.sh test         [slot] [args…]   run pytest against that slot
#   bash backend/parity/stack.sh down         [slot]           stop Node (and Django) and remove the services
#   bash backend/parity/stack.sh up-django      [slot]         start Django on the slot's services (after up)
#   bash backend/parity/stack.sh restart-django [slot]         restart only Django
#
# Django listens on 127.0.0.1:53002 + 10 × slot (PARITY_TARGET=django), runs from backend/ with
# the same node.env and the slot's Postgres/Redis/Mailpit, applies its migrations first, and runs
# background tasks inline (CELERY_TASK_ALWAYS_EAGER), as there is no Celery worker in a slot.
#
# PARITY_ZRA_UAT=1 (with up / restart-node and up-django / restart-django) starts the backends as a
# test environment (NODE_ENV=test) with the ZRA UAT gate open, for tests/test_zra_uat.py. Only there
# does Django have demo access (fix #19), so on Django the tests marked `demo` run there too. Record
# and compare every other test on a stack started without it, where both run as production.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
command="${1:?usage: stack.sh up|restart-node|up-django|restart-django|test|down [slot]}"
slot="${2:-0}"
shift $(( $# >= 2 ? 2 : $# ))

offset=$(( slot * 10 ))
export PARITY_SLOT="$slot"
export PARITY_PG_PORT=$(( 55432 + offset ))
export PARITY_REDIS_PORT=$(( 56379 + offset ))
export PARITY_SMTP_PORT=$(( 51025 + offset ))
export PARITY_MAIL_PORT=$(( 58025 + offset ))
export PARITY_NODE_PORT=$(( 53001 + offset ))
export PARITY_DJANGO_PORT=$(( 53002 + offset ))
export PARITY_STUB_PORT=$(( 57001 + offset ))
run="$here/.run/slot-$slot"
compose=(docker compose --env-file "$here/node.env" -f "$here/compose.yaml" -p "los-parity-$slot")

stop_node() {
  if [ -f "$run/node.native.pid" ]; then
    if command -v cygpath > /dev/null; then
      MSYS_NO_PATHCONV=1 powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass \
        -File "$(cygpath -w "$here/stop-node.ps1")" -NativePid "$(cat "$run/node.native.pid")" \
        -LauncherPath "$(cygpath -w "$here/start-node.mjs")" > /dev/null
    else
      kill "$(cat "$run/node.native.pid")" 2> /dev/null || true
    fi
    rm -f "$run/node.native.pid"
  fi
  if [ -f "$run/node.pid" ]; then
    kill "$(cat "$run/node.pid")" 2> /dev/null || true
    rm -f "$run/node.pid"
  fi
  # Wait for the port to be free (a killed process can hold it for a moment).
  for _ in $(seq 1 50); do
    curl -s -m 1 "http://127.0.0.1:$PARITY_NODE_PORT/healthz" > /dev/null || return 0
    sleep 0.2
  done
  echo "slot $slot: Node port $PARITY_NODE_PORT is still occupied; refusing a false restart" >&2
  return 1
}

start_node() {
  if curl -s -m 1 "http://127.0.0.1:$PARITY_NODE_PORT/healthz" > /dev/null; then
    echo "slot $slot: Node port $PARITY_NODE_PORT is already occupied" >&2
    return 1
  fi
  mkdir -p "$run/node/blob"
  (
    set -a
    # shellcheck disable=SC1091
    source "$here/node.env"
    set +a
    export PORT="$PARITY_NODE_PORT"
    export APP_URL="http://127.0.0.1:$PARITY_NODE_PORT"
    export DATABASE_URL="postgres://los:parity@127.0.0.1:$PARITY_PG_PORT/los_parity"
    export REDIS_URL="redis://127.0.0.1:$PARITY_REDIS_PORT"
    export EMAIL_PORT="$PARITY_SMTP_PORT"
    # Node takes ZRA's origin only (a path makes it "not configured"); the stub answers at its root.
    export ZRA_BASE_URL="http://127.0.0.1:$PARITY_STUB_PORT"
    export ZRA_ALLOW_HTTP_UAT=true
    export LOS_LOCAL_BLOB_DIR="$run/node/blob"
    if [ "${PARITY_ZRA_UAT:-}" = "1" ]; then
      # Credentials match backend/parity/stubs/zra.py.
      export NODE_ENV=test ZRA_UAT_MODE=true ZRA_UAT_SMOKE_ENABLED=true
      export ZRA_API_KEY=parity-zra-api-key ZRA_USERNAME=parity-zra-user ZRA_PASSWORD=parity-zra-password
    fi
    # The server runs from an empty folder, so no .env file is ever loaded.
    cd "$run/node"
    nohup node "$here/start-node.mjs" "$repo/server.js" > "$run/node.log" 2>&1 &
    echo $! > "$run/node.pid"
  )
  for _ in $(seq 1 60); do
    if curl -sf "http://127.0.0.1:$PARITY_NODE_PORT/healthz" > /dev/null; then
      echo "slot $slot: Node on http://127.0.0.1:$PARITY_NODE_PORT"
      return 0
    fi
    sleep 1
  done
  echo "slot $slot: Node did not become healthy; see $run/node.log" >&2
  return 1
}

stop_django() {
  if [ -f "$run/django.pid" ]; then
    kill "$(cat "$run/django.pid")" 2> /dev/null || true
    rm -f "$run/django.pid"
  fi
  for _ in $(seq 1 50); do
    curl -s -m 1 "http://127.0.0.1:$PARITY_DJANGO_PORT/healthz" > /dev/null || return 0
    sleep 0.2
  done
  echo "slot $slot: Django port $PARITY_DJANGO_PORT is still occupied; refusing a false restart" >&2
  return 1
}

django_python() {
  local python="$repo/backend/.venv/Scripts/python"
  [ -x "$python" ] || python="$repo/backend/.venv/bin/python"
  echo "$python"
}

# The same environment as Node (node.env plus the slot's ports), with Django's own address.
django_env() {
  set -a
  # shellcheck disable=SC1091
  source "$here/node.env"
  set +a
  export PORT="$PARITY_DJANGO_PORT"
  export APP_URL="http://127.0.0.1:$PARITY_DJANGO_PORT"
  export DATABASE_URL="postgres://los:parity@127.0.0.1:$PARITY_PG_PORT/los_parity"
  export REDIS_URL="redis://127.0.0.1:$PARITY_REDIS_PORT"
  export EMAIL_PORT="$PARITY_SMTP_PORT"
  export ZRA_BASE_URL="http://127.0.0.1:$PARITY_STUB_PORT"
  export ZRA_ALLOW_HTTP_UAT=true
  export LOS_LOCAL_BLOB_DIR="$run/django/blob"
  export CELERY_TASK_ALWAYS_EAGER=true
  if [ "${PARITY_ZRA_UAT:-}" = "1" ]; then
    export NODE_ENV=test ZRA_UAT_MODE=true ZRA_UAT_SMOKE_ENABLED=true
    export ZRA_API_KEY=parity-zra-api-key ZRA_USERNAME=parity-zra-user ZRA_PASSWORD=parity-zra-password
  fi
}

start_django() {
  mkdir -p "$run/django/blob"
  local python
  python="$(django_python)"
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
    # Use the same Drizzle SQL runner without the npm script's deployment-env loader.
    (DATABASE_URL="postgres://los:parity@127.0.0.1:$PARITY_PG_PORT/los_parity" node "$here/migrate-node.mjs") > "$run/migrate.log" 2>&1
    start_node
    ;;
  restart-node)
    stop_node
    start_node
    ;;
  up-django)
    mkdir -p "$run"
    stop_django
    start_django
    ;;
  restart-django)
    stop_django
    start_django
    ;;
  test)
    cd "$here"
    # The harness restarts Node through this script; tell it which bash to use (on Windows a bare
    # "bash" from Python can be WSL's, not Git Bash).
    if command -v cygpath > /dev/null; then export PARITY_BASH="$(cygpath -w "$BASH")"; else export PARITY_BASH="$BASH"; fi
    python="$repo/backend/.venv/Scripts/python"
    [ -x "$python" ] || python="$repo/backend/.venv/bin/python"
    exec "$python" -m pytest "$@"
    ;;
  down)
    stop_node
    stop_django
    "${compose[@]}" down -v
    rm -rf "$run"
    ;;
  *)
    echo "usage: stack.sh up|restart-node|up-django|restart-django|test|down [slot]" >&2
    exit 2
    ;;
esac
