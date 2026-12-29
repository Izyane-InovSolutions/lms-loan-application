#!/usr/bin/env bash
# Real-process Celery rehearsal on a DISPOSABLE parity slot (run takeover.sh first; default 12).
# Starts a real worker and beat against the slot's own Redis and Postgres (no eager mode) and checks:
#   * every LOS task reaches a worker and finishes, on a Node-made case;
#   * a payload carrying a secret is refused before it is published;
#   * beat runs the day's maintenance once, under los:cron:daily:<date>, and releases the run mutex;
#   * with two workers, four simultaneous checks give exactly one maintenance run;
#   * with Redis stopped, a queued follow-up still runs in the web process.
# Logs go to backend/parity/.run/slot-N/celery/. Node is stopped first: its own in-process
# scheduler would claim the day otherwise (Django correctly treats that claim as done).
#
#   bash backend/deploy/rehearsal/celery.sh [slot]
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
backend="$(cd "$here/../.." && pwd)"
slot="${1:-12}"
case "$slot" in ''|*[!0-9]*) echo "slot must be a number" >&2; exit 2 ;; esac
[ "$slot" -ge 12 ] || { echo "Use a slot no suite uses (12 or above)." >&2; exit 2; }
offset=$(( slot * 10 ))
run="$backend/parity/.run/slot-$slot"
out="$run/celery"
python="$backend/.venv/Scripts/python"
[ -x "$python" ] || python="$backend/.venv/bin/python"
redis_container="los-parity-$slot-redis-1"
pids=()

set -a
# shellcheck disable=SC1091
source "$backend/parity/node.env"
set +a
export DATABASE_URL="postgres://los:parity@127.0.0.1:$(( 55432 + offset ))/los_parity"
export REDIS_URL="redis://127.0.0.1:$(( 56379 + offset ))"
export CELERY_BROKER_URL="$REDIS_URL"
export APP_URL="http://127.0.0.1:$(( 53002 + offset ))"
export EMAIL_PORT=$(( 51025 + offset ))
export LOS_LOCAL_BLOB_DIR="$run/django/blob"
export LOS_MAINTENANCE_HOUR=0 LOS_MAINTENANCE_CHECK_SECONDS=10 PYTHONUNBUFFERED=1
unset CELERY_TASK_ALWAYS_EAGER

stop_all() {
  for pid in "${pids[@]}"; do kill "$pid" 2> /dev/null || true; done
  for pid in "${pids[@]}"; do wait "$pid" 2> /dev/null || true; done
  pids=()
}
trap 'stop_all; docker start "$redis_container" > /dev/null 2>&1 || true' EXIT

check() { (cd "$backend" && "$python" deploy/rehearsal/celery_check.py "$@"); }
step() { printf '\n== %s\n' "$*"; }
worker() {
  (cd "$backend" && exec "$python" -m celery -A los worker -P solo -Q los,los-maintenance -n "$1@rehearsal" --loglevel=INFO) > "$out/$1.log" 2>&1 &
  pids+=($!)
}

mkdir -p "$out" "$run/django/blob"
rm -f "$out"/*.log "$out/beat-schedule"*

step "Stop Node on slot $slot (its scheduler shares this Redis)"
if [ -f "$run/node.native.pid" ] && command -v cygpath > /dev/null; then
  MSYS_NO_PATHCONV=1 powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$(cygpath -w "$backend/parity/stop-node.ps1")" \
    -NativePid "$(cat "$run/node.native.pid")" -LauncherPath "$(cygpath -w "$backend/parity/start-node.mjs")" > /dev/null || true
  rm -f "$run/node.native.pid"
fi
[ -f "$run/node.pid" ] && { kill "$(cat "$run/node.pid")" 2> /dev/null || true; rm -f "$run/node.pid"; }
docker exec "$redis_container" sh -c 'redis-cli --scan --pattern "los:cron:*" | xargs -r redis-cli del' > /dev/null
echo "Cleared any earlier los:cron:* claims (Node had claimed today)."

step "Worker w1 and beat"
worker w1
(cd "$backend" && exec "$python" -m celery -A los beat --loglevel=INFO -s "$out/beat-schedule") > "$out/beat.log" 2>&1 &
pids+=($!)

step "Every task on a real worker"
check tasks "$out/w1.log"
step "Unsafe payloads"
check unsafe
step "Beat runs the day's maintenance"
check beat 240

step "Second worker: one run from four simultaneous checks"
worker w2
sleep 8
check dedupe "$out/w1.log" "$out/w2.log"

step "Broker outage"
stop_all
docker stop "$redis_container" > /dev/null
check outage
docker start "$redis_container" > /dev/null

step "Celery rehearsal passed. Logs: $out"
