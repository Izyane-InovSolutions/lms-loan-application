#!/usr/bin/env bash
# Rehearses Django taking over a database that Node created and used, on a DISPOSABLE parity
# slot only (default 12). Everything runs against 127.0.0.1 and the throwaway los_parity
# database. See backend/docs/DEPLOY-CUTOVER.md.
#
#   bash backend/deploy/rehearsal/takeover.sh [slot]
#
# 1. Starts a throwaway Postgres/Redis/Mailpit, migrates it with Node's own Drizzle migrator
#    (0000–0022) and starts Node.
# 2. Fills it the way production is filled: Node serves the happy-path parity file (compare mode;
#    snapshots are never written), so cases, documents, events, consents and settings rows exist.
# 3. Dumps schema and data, runs `manage.py migrate --fake-initial`, dumps again and compares.
# 4. Checks `makemigrations --check`, that a second migrate does nothing, that Drizzle's tracking
#    table is untouched, and that Node still serves the same database afterwards.
# Evidence goes to backend/parity/.run/slot-N/takeover/. Leaves the slot running for celery.sh;
# `bash backend/parity/stack.sh down N` removes it.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
backend="$(cd "$here/../.." && pwd)"
repo="$(cd "$backend/.." && pwd)"
slot="${1:-12}"
case "$slot" in ''|*[!0-9]*) echo "slot must be a number" >&2; exit 2 ;; esac
[ "$slot" -ge 12 ] || { echo "Use a slot no suite uses (12 or above)." >&2; exit 2; }
offset=$(( slot * 10 ))
pg_port=$(( 55432 + offset ))
node_port=$(( 53001 + offset ))
stack="$backend/parity/stack.sh"
out="$backend/parity/.run/slot-$slot/takeover"
container="los-parity-$slot-postgres-1"
url="postgres://los:parity@127.0.0.1:$pg_port/los_parity"
python="$backend/.venv/Scripts/python"
[ -x "$python" ] || python="$backend/.venv/bin/python"

django() {
  (
    set -a
    # shellcheck disable=SC1091
    source "$backend/parity/node.env"
    set +a
    export DATABASE_URL="$url" REDIS_URL="redis://127.0.0.1:$(( 56379 + offset ))" CELERY_TASK_ALWAYS_EAGER=true
    cd "$backend"
    "$python" manage.py "$@"
  )
}

psql_at() { docker exec "$container" psql -U los -d los_parity -Atc "$1"; }
dump() { docker exec "$container" pg_dump -U los -d los_parity --no-owner --no-privileges "$@"; }
rows() { dump --data-only --exclude-schema=drizzle --exclude-table='public.django_*' --inserts --rows-per-insert=1 | grep '^INSERT' | sort; }
objects() { grep -E '^(CREATE|ALTER TABLE ONLY|    ADD CONSTRAINT)' "$1" | sed 's/ *$//' | sort; }
step() { printf '\n== %s\n' "$*"; }

mkdir -p "$out"
step "1. Throwaway services, Node migrations 0000-0022, Node"
bash "$stack" up "$slot"

step "2. Node fills the database (happy-path parity file, compare mode)"
(cd "$repo" && PARITY_TARGET=node PARITY_MODE=compare bash "$stack" test "$slot" tests/test_workflow_happy_path.py -q -p no:warnings) | tail -3
psql_at "select 'applications='||count(*) from applications union all select 'documents='||count(*) from application_documents union all select 'events='||count(*) from application_events union all select 'users='||count(*) from users union all select 'settings='||count(*) from settings" | tee "$out/populated.txt"

step "3. Before: schema and data"
dump --schema-only > "$out/before-schema.sql"
rows > "$out/before-data.sql"
psql_at "select count(*)||' '||max(created_at) from drizzle.__drizzle_migrations" > "$out/drizzle-before.txt"
echo "Drizzle migrations applied (count, last): $(cat "$out/drizzle-before.txt")"

step "4. Django: plan, then migrate --fake-initial"
django migrate --plan | tee "$out/plan.txt"
django migrate --fake-initial --noinput 2>&1 | tee "$out/migrate.txt"

step "5. After: schema and data"
dump --schema-only > "$out/after-schema.sql"
rows > "$out/after-data.sql"
objects "$out/before-schema.sql" > "$out/before-objects.txt"
objects "$out/after-schema.sql" > "$out/after-objects.txt"
comm -13 "$out/before-objects.txt" "$out/after-objects.txt" > "$out/added-objects.txt" || true
comm -23 "$out/before-objects.txt" "$out/after-objects.txt" > "$out/removed-objects.txt" || true
if [ -s "$out/removed-objects.txt" ]; then echo "FAIL: schema objects removed or changed:"; cat "$out/removed-objects.txt"; exit 1; fi
# Django adds its own bookkeeping and the loan buyout tables (db 0002, 0003) with the functions and triggers that
# guard them. A table Node made gains nothing but one trigger, on applications.
buyout_tables='application_purposes|non_performing_accounts|clearance_letters|loan_buyouts|loan_settlements|obligation_reviews|affordability_assessments|loan_policy_versions|loan_reapprovals|lms_manual_bookings|obligation_reminders'
expected="django_|auth_|^CREATE TABLE public\.($buyout_tables) |^ALTER TABLE ONLY public\.($buyout_tables)\$|^    ADD CONSTRAINT ($buyout_tables)_|^CREATE (UNIQUE )?INDEX .* ON public\.($buyout_tables) |^CREATE FUNCTION public\.los_[a-z_]+\(|^CREATE TRIGGER los_added_only .* ON public\.(obligation_reviews|affordability_assessments) |^CREATE TRIGGER los_payment_fixed .* ON public\.loan_settlements |^CREATE TRIGGER los_policy_fixed .* ON public\.loan_policy_versions |^CREATE TRIGGER los_obligations_guard .* ON public\.applications "
if grep -vE "$expected" "$out/added-objects.txt" | grep -q .; then echo "FAIL: unexpected schema added:"; grep -vE "$expected" "$out/added-objects.txt"; exit 1; fi
echo "Schema statements added: $(wc -l < "$out/added-objects.txt") (Django bookkeeping and the loan buyout tables only); removed or changed: 0"
comm -23 "$out/before-data.sql" "$out/after-data.sql" > "$out/data-only-before.sql" || true
comm -13 "$out/before-data.sql" "$out/after-data.sql" > "$out/data-only-after.sql" || true
echo "LOS rows only before (changed or removed): $(wc -l < "$out/data-only-before.sql")"
echo "LOS rows only after (changed or added):    $(wc -l < "$out/data-only-after.sql")"
cut -d' ' -f3 "$out/data-only-before.sql" | sort | uniq -c > "$out/data-changed-tables.txt" || true
cut -d' ' -f3 "$out/data-only-after.sql" | sort | uniq -c >> "$out/data-changed-tables.txt" || true

step "6. makemigrations --check, second migrate, Drizzle untouched"
django makemigrations --check --dry-run 2>&1 | tee "$out/makemigrations.txt"
django migrate --noinput 2>&1 | tee "$out/migrate-again.txt"
grep -q "No migrations to apply" "$out/migrate-again.txt" || { echo "FAIL: second migrate applied something"; exit 1; }
psql_at "select count(*)||' '||max(created_at) from drizzle.__drizzle_migrations" > "$out/drizzle-after.txt"
cmp -s "$out/drizzle-before.txt" "$out/drizzle-after.txt" || { echo "FAIL: Drizzle tracking changed"; exit 1; }
echo "Drizzle tracking unchanged: $(cat "$out/drizzle-after.txt")"

step "7. Node still serves the database after Django migrated it"
curl -sf "http://127.0.0.1:$node_port/healthz" | tee "$out/node-health.json"; echo
curl -s -o /dev/null -w 'Node GET /api/v1/branding -> %{http_code}\n' "http://127.0.0.1:$node_port/api/v1/branding" | tee "$out/node-branding.txt"

step "Takeover rehearsal passed. Evidence: $out"
