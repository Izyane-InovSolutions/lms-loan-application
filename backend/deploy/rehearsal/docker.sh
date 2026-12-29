#!/usr/bin/env bash
# Rehearses the Docker cut-over (backend/docs/DEPLOY-CUTOVER.md, Docker column) in a DISPOSABLE
# compose project, "los-rehearsal", on this machine. It never touches a real stack:
#   - refuses if deploy/docker/.env exists (a real installation's settings);
#   - writes its own throwaway .env (random passwords, no credentials, no email), and deletes it,
#     the containers and the volumes on exit;
#   - publishes the site only on 127.0.0.1:${REHEARSAL_PORT:-3091}.
# It does build and tag los-app, los-api and los-site locally (the names the stack uses).
#
#   bash backend/deploy/rehearsal/docker.sh
#
# Steps: Node stack as today -> Django override with every group on Node -> all groups on Django
# -> one group rolled back to Node -> full rollback to the original Node app. At each step it
# checks who answers, by the branding headers (Node: no-store, no ETag; Django #17: no-cache + ETag)
# and /api/schema (Django only; off by default in production, so switched on here, for
# administrators), and that a session made on one backend works on the other. The .env also has
# LOS_DEMO_ENABLED=true, the worst case: Node obeys it, and Django must still refuse sample users.
# Command output is captured before grepping: `cmd | grep -q` closes the pipe early, and with
# pipefail a docker CLI that then fails to write ("The pipe is being closed") would fail the step.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../../.." && pwd)"
port="${REHEARSAL_PORT:-3091}"
site="http://127.0.0.1:$port"
cd "$repo/deploy/docker"
[ ! -e .env ] || { echo "Refusing: deploy/docker/.env exists (a real installation). Run this on a clean checkout." >&2; exit 2; }

B=(docker compose -p los-rehearsal -f compose.yaml)
D=(docker compose -p los-rehearsal -f compose.yaml -f ../../backend/deploy/docker/compose.django.yaml)
jar="$(mktemp)"
demo_jar="$(mktemp)"
cleanup() {
  status=$?
  if [ "$status" != 0 ]; then
    echo "--- logs (last 40 lines each) ---"
    "${D[@]}" --profile node-fallback logs --tail 40 api worker beat app node migrate django-migrate 2> /dev/null || true
  fi
  "${D[@]}" --profile node-fallback down -v --remove-orphans > /dev/null 2>&1 || true
  rm -f .env "$jar" "$demo_jar"
  exit "$status"
}
trap cleanup EXIT

rand() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }
admin_password="$(rand)"
cat > .env <<EOF
APP_URL=$site
APP_PORT=$port
TZ=Africa/Lusaka
POSTGRES_PASSWORD=$(rand)
REDIS_PASSWORD=$(rand)
LOS_SECRETS_KEY=$(rand)
LOS_ADMIN_EMAIL=admin@rehearsal.invalid
LOS_ADMIN_PASSWORD=$admin_password
LOS_ADMIN_NAME=Rehearsal Admin
LOS_MAINTENANCE_HOUR=0
LOS_MAINTENANCE_CHECK_SECONDS=20
LOS_API_DOCS_ENABLED=true
LOS_DEMO_ENABLED=true
VITE_CRB_ENABLED=false
EOF

step() { printf '\n== %s\n' "$*"; }
fail() { echo "FAIL: $*"; exit 1; }
ok() { echo "ok: $*"; }
wait_for() {
  for _ in $(seq 1 90); do curl -fsS "$site/healthz" > /dev/null 2>&1 && return 0; sleep 2; done
  fail "$site/healthz did not answer"
}
# Who serves GET /api/v1/branding: "django" (ETag + no-cache, #17) or "node" (no-store, no ETag).
branding_by() {
  local headers
  headers="$(curl -fsS -D - -o /dev/null "$site/api/v1/branding" | tr -d '\r' | tr 'A-Z' 'a-z')"
  if grep -q '^etag: "[0-9a-f]\{16\}"' <<< "$headers" && grep -q '^cache-control: no-cache' <<< "$headers"; then echo django
  elif grep -q '^cache-control: no-store' <<< "$headers" && ! grep -q '^etag:' <<< "$headers"; then echo node
  else echo "unknown: $headers"; fi
}
expect_branding() { local got; got="$(branding_by)"; [ "$got" = "$1" ] || fail "branding served by $got, expected $1"; ok "settings group (branding) served by $1"; }
schema_status() { curl -s -o /dev/null -w '%{http_code}' "$site/api/schema"; }
login() {
  rm -f "$jar"
  curl -fsS -c "$jar" -H "Origin: $site" -H 'Content-Type: application/json' \
    -d "{\"email\":\"admin@rehearsal.invalid\",\"password\":\"$admin_password\"}" "$site/api/v1/auth/login" > /dev/null \
    || fail "sign-in failed"
}
signed_in_status() { curl -s -o /dev/null -w '%{http_code}' -b "${2:-$jar}" "$site$1"; }
# /auth/me answers 200 to anyone; only a session Django or Node accepts has the user in it.
signed_in_as() { grep -q "\"email\":\"$1\"" <<< "$(curl -fsS -b "${2:-$jar}" "$site/api/v1/auth/me" | tr -d ' ')"; }
demo_login() {
  curl -s -o /dev/null -w '%{http_code}' -c "$demo_jar" -H "Origin: $site" -H 'Content-Type: application/json' \
    -d '{"role":"admin"}' "$site/api/v1/auth/demo"
}
set_routes() {  # set_routes <target> <GROUP>...: rewrites the LOS_ROUTE_* lines
  local target="$1"; shift
  sed -i '/^LOS_ROUTE_/d' .env
  for group in "$@"; do echo "LOS_ROUTE_$group=$target" >> .env; done
}

step "1. Today's Node stack (compose.yaml only)"
"${B[@]}" build app > /dev/null
"${B[@]}" up -d > /dev/null 2>&1
wait_for
expect_branding node
[ "$(schema_status)" != 200 ] || fail "/api/schema answered on Node"
login
signed_in_as admin@rehearsal.invalid || fail "Node session not accepted"
ok "Node sign-in works; session saved for the next steps"
[ "$(demo_login)" = 200 ] || fail "Node did not sign in a sample administrator with LOS_DEMO_ENABLED=true"
signed_in_as demo.admin@demo.los.local "$demo_jar" || fail "Node did not accept its sample administrator's session"
ok "Node signs in a sample administrator (LOS_DEMO_ENABLED=true); session saved for step 3"
users_before="$("${B[@]}" exec -T postgres psql -U los -d los -Atc 'select count(*) from users')"
echo "waiting for Node's scheduler to claim today (first check 60 s after start, hour 0)…"
for _ in $(seq 1 40); do
  grep -q '\[scheduler\] daily maintenance done' <<< "$("${B[@]}" logs app 2>&1)" && break; sleep 5
done
grep -q '\[scheduler\] daily maintenance done' <<< "$("${B[@]}" logs app 2>&1)" || fail "Node's scheduler did not run today's maintenance"
today="$("${B[@]}" exec -T app node -e "const d=new Date();console.log([d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-'))")"
redis_cmd() { "${B[@]}" exec -T redis sh -c "redis-cli --no-auth-warning $1"; }
[ "$(redis_cmd "exists los:cron:daily:$today")" = 1 ] || fail "Node's day lock los:cron:daily:$today is missing"
ok "Node ran today's maintenance and holds los:cron:daily:$today"

step "2. Django beside Node, every route group still on Node"
set_routes node:3001 AUTH CASES WORKFLOW SETTINGS PARTNERS CRON DEFAULT
"${D[@]}" build api app > /dev/null
"${D[@]}" run --rm migrate > /dev/null 2>&1 && "${D[@]}" run --rm django-migrate 2>&1 | tail -3
"${D[@]}" --profile node-fallback up -d > /dev/null 2>&1
wait_for
expect_branding node
signed_in_as admin@rehearsal.invalid || fail "the Node session did not survive the edge swap"
ok "the session made on the old app still works through the edge"
code="find accounts core los -name '*.py' | LC_ALL=C sort | xargs cat | sha256sum | cut -c1-64"
[ "$("${D[@]}" exec -T api sh -c "$code")" = "$(cd "$repo/backend" && sh -c "$code")" ] || fail "the los-api image was not built from this checkout"
ok "Django runs this checkout's code"
for wrong in DJANGO_ENV=development DJANGO_ENV=Production "NODE_ENV= " DJANGO_DEBUG=true; do
  refusal="$("${D[@]}" run --rm --no-deps -e "$wrong" api python manage.py check 2>&1)" && fail "Django started with $wrong"
  grep -q ImproperlyConfigured <<< "$refusal" || fail "with $wrong Django stopped for another reason: $(tail -1 <<< "$refusal")"
done
ok "Django refuses to start in an unnamed, unknown or contradictory environment, or in debug mode"
"${D[@]}" exec -T api python manage.py contract_diff | tail -1
grep -q pong <<< "$("${D[@]}" exec -T worker celery -A los inspect ping --timeout 10 2>&1 || true)" || fail "worker did not answer ping"
ok "worker answers ping"

step "3. Every group on Django"
set_routes node:3001
"${D[@]}" up -d app > /dev/null 2>&1
wait_for
expect_branding django
etag="$(curl -fsS -D - -o /dev/null "$site/api/v1/branding" | tr -d '\r' | awk 'tolower($1)=="etag:"{print $2}')"
[ "$(curl -s -o /dev/null -w '%{http_code}' -H "If-None-Match: $etag" "$site/api/v1/branding")" = 304 ] || fail "no 304 for a matching If-None-Match"
ok "304 for If-None-Match $etag"
[ "$(signed_in_status /api/schema)" = 200 ] || fail "/api/schema not served (default group not on Django?)"
ok "default group on Django (/api/schema 200 for the administrator)"
for path in /api/schema /api/docs /api/redoc; do
  [ "$(curl -s -o /dev/null -w '%{http_code}' "$site$path")" = 401 ] || fail "$path is open to visitors"
done
ok "the API docs refuse visitors"
signed_in_as admin@rehearsal.invalid || fail "Django did not accept the session Node created"
[ "$(signed_in_status /api/v1/applications)" = 200 ] || fail "Django cases list refused the Node session"
ok "Django accepts the session Node created (auth and cases groups)"
[ "$(signed_in_status /api/v1/applications "$demo_jar")" = 401 ] || fail "Django accepted Node's sample administrator"
[ "$(signed_in_status /api/schema "$demo_jar")" = 401 ] || fail "Django showed the API docs to a sample administrator"
[ "$(demo_login)" = 403 ] || fail "Django signed in a sample user in production"
ok "Django refuses Node's sample administrator and signs in none itself, LOS_DEMO_ENABLED=true or not"
page="$(curl -fsS -D - -o /dev/null "$site/" | tr -d '\r' | awk 'tolower($1)=="cache-control:"{$1=""; print}')"
grep -q no-cache <<< "$page" || fail "index.html Cache-Control is '$page', expected no-cache"
asset="$(curl -fsS "$site/" | grep -o '/assets/[^"]*\.js' | head -1)"
grep -q immutable <<< "$(curl -fsS -D - -o /dev/null "$site$asset" | tr -d '\r' | tr 'A-Z' 'a-z' | grep '^cache-control:')" || fail "assets are not immutable"
ok "page no-cache, assets immutable"
sleep 45   # beat has checked at least twice since step 2 (every 20 s)
grep -q 'los-daily-maintenance-check' <<< "$("${D[@]}" logs beat 2>&1)" || fail "beat sent no maintenance check"
[ "$("${D[@]}" logs worker 2>&1 | grep -c 'daily maintenance done' || true)" = 0 ] || fail "Django ran maintenance although Node had claimed the day"
ok "beat checks, but Node's claim for today counts: no second run"
echo "simulating the next day: deleting los:cron:daily:$today…"
redis_cmd "del los:cron:daily:$today" > /dev/null
done_line=""
for _ in $(seq 1 30); do
  done_line="$(grep -m1 'daily maintenance done' <<< "$("${D[@]}" logs worker 2>&1)" || true)"
  [ -n "$done_line" ] && break; sleep 5
done
[ -n "$done_line" ] || fail "no 'daily maintenance done' in the worker log"
ok "beat ran maintenance: $(cut -c1-160 <<< "${done_line##*daily maintenance done: }")"
ttl="$(redis_cmd "ttl los:cron:daily:$today")"
[ "${ttl:-0}" -gt 100000 ] || fail "day lock los:cron:daily:$today TTL is '$ttl'"
ok "Django holds the day lock (TTL ${ttl}s)"
sleep 45
runs="$("${D[@]}" logs worker 2>&1 | grep -c 'daily maintenance done' || true)"
[ "$runs" = 1 ] || fail "maintenance ran $runs times"
ok "maintenance ran exactly once over later checks"

step "4. Roll the settings group back to Node"
set_routes node:3001 SETTINGS
"${D[@]}" --profile node-fallback up -d node app > /dev/null 2>&1
wait_for
expect_branding node
[ "$(signed_in_status /api/schema)" = 200 ] || fail "default group left Django"
ok "other groups stay on Django"

step "5. Full rollback to the original Node app"
"${D[@]}" --profile node-fallback stop api worker beat app node > /dev/null 2>&1
"${B[@]}" up -d app > /dev/null 2>&1
wait_for
expect_branding node
signed_in_as admin@rehearsal.invalid || fail "Node lost the session after rollback"
ok "the original Node app serves everything; the session survived"
users_after="$("${B[@]}" exec -T postgres psql -U los -d los -Atc 'select count(*) from users')"
[ "$users_before" = "$users_after" ] || fail "users changed from $users_before to $users_after"
echo "Drizzle rows: $("${B[@]}" exec -T postgres psql -U los -d los -Atc 'select count(*) from drizzle.__drizzle_migrations')"

step "Docker cut-over rehearsal passed"
