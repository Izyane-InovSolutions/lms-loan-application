#!/usr/bin/env bash
# Runs an isolated parity stack ("slot"): its own Postgres, Redis and Mailpit (compose.yaml)
# plus the Node backend, on ports offset by 10 × slot, so several can run side by side.
#
#   bash backend/parity/stack.sh up           [slot]           start (and migrate); waits until healthy
#   bash backend/parity/stack.sh restart-node [slot]           restart only Node (fresh process memory)
#   bash backend/parity/stack.sh test         [slot] [args…]   run pytest against that slot
#   bash backend/parity/stack.sh down         [slot]           stop Node and remove the services
#
# PARITY_ZRA_UAT=1 (with up / restart-node) opens Node's ZRA UAT gate, for tests/test_zra_uat.py.
# It changes NODE_ENV, so record and compare the other tests on a stack started without it.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
command="${1:?usage: stack.sh up|restart-node|test|down [slot]}"
slot="${2:-0}"
shift $(( $# >= 2 ? 2 : $# ))

offset=$(( slot * 10 ))
export PARITY_SLOT="$slot"
export PARITY_PG_PORT=$(( 55432 + offset ))
export PARITY_REDIS_PORT=$(( 56379 + offset ))
export PARITY_SMTP_PORT=$(( 51025 + offset ))
export PARITY_MAIL_PORT=$(( 58025 + offset ))
export PARITY_NODE_PORT=$(( 53001 + offset ))
export PARITY_STUB_PORT=$(( 57001 + offset ))
run="$here/.run/slot-$slot"
compose=(docker compose -f "$here/compose.yaml" -p "los-parity-$slot")

stop_node() {
  if [ -f "$run/node.pid" ]; then
    kill "$(cat "$run/node.pid")" 2> /dev/null || true
    rm -f "$run/node.pid"
  fi
  # Wait for the port to be free (a killed process can hold it for a moment).
  for _ in $(seq 1 50); do
    curl -s -m 1 "http://127.0.0.1:$PARITY_NODE_PORT/healthz" > /dev/null || return 0
    sleep 0.2
  done
}

start_node() {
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
    nohup node "$repo/server.js" > "$run/node.log" 2>&1 &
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

case "$command" in
  up)
    "${compose[@]}" up -d --wait
    mkdir -p "$run"
    # The migrator reads its folder relative to the working folder; it only uses DATABASE_URL.
    (cd "$repo" && DATABASE_URL="postgres://los:parity@127.0.0.1:$PARITY_PG_PORT/los_parity" node scripts/db-migrate.js) > "$run/migrate.log" 2>&1
    start_node
    ;;
  restart-node)
    stop_node
    start_node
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
    "${compose[@]}" down -v
    rm -rf "$run"
    ;;
  *)
    echo "usage: stack.sh up|restart-node|test|down [slot]" >&2
    exit 2
    ;;
esac
