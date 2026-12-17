#!/usr/bin/env bash
# Rehearses the Django takeover on a RESTORED, SANITIZED COPY of the production database.
# It never touches production: it refuses unless the database name contains "rehearsal".
# See backend/docs/DEPLOY-CUTOVER.md, step 2.
#
#   createdb los_rehearsal && pg_restore --no-owner -d los_rehearsal los-YYYYMMDD.dump
#   psql -v ON_ERROR_STOP=1 -d los_rehearsal -f backend/deploy/rehearsal/sanitize.sql
#   set -a; . ./rehearsal.env; set +a        # NODE_ENV=production, own APP_URL and secrets key; no real credentials
#   bash backend/deploy/rehearsal/production_copy.sh postgres://los:...@127.0.0.1:5432/los_rehearsal
#
# Optional:
#   PG_PREFIX  runs psql/pg_dump through a wrapper, e.g. "docker exec -i <postgres container>".
#   PG_URL     the URL psql/pg_dump use inside that wrapper (default: the URL given).
#   MANAGE     how to run Django (default: backend/.venv python manage.py).
#
# Checks: `migrate --plan`, `migrate --fake-initial`, only Django bookkeeping and the loan buyout
# tables (db 0002, 0003) added to the schema,
# no LOS row changed outside Django's one-time setup tables (those are listed for review),
# `makemigrations --check`, a second migrate does nothing, Drizzle untouched.
# Evidence goes to backend/deploy/rehearsal/.run/<timestamp>/ (contains no personal data, the copy
# was sanitized, but delete it once the cut-over sign-off is recorded).
set -euo pipefail

url="${1:-}"
[ -n "$url" ] || { echo "usage: production_copy.sh <database-url of the rehearsal copy>" >&2; exit 2; }
name="${url##*/}"; name="${name%%\?*}"
case "$name" in
  *rehearsal*) ;;
  *) echo "Refusing: the database name ($name) must contain \"rehearsal\"." >&2; exit 2 ;;
esac

here="$(cd "$(dirname "$0")" && pwd)"
backend="$(cd "$here/../.." && pwd)"
pg_url="${PG_URL:-$url}"
read -r -a prefix <<< "${PG_PREFIX:-}"
python="$backend/.venv/bin/python"
[ -x "$python" ] || python="$backend/.venv/Scripts/python"
out="$here/.run/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"

django() {
  if [ -n "${MANAGE:-}" ]; then
    # shellcheck disable=SC2086
    DATABASE_URL="$url" $MANAGE "$@"
  else
    (cd "$backend" && DATABASE_URL="$url" "$python" manage.py "$@")
  fi
}
psql_at() { "${prefix[@]}" psql "$pg_url" -v ON_ERROR_STOP=1 -Atc "$1"; }
dump() { "${prefix[@]}" pg_dump "$pg_url" --no-owner --no-privileges "$@"; }
rows() { dump --data-only --exclude-schema=drizzle --exclude-table='public.django_*' --inserts --rows-per-insert=1 | grep '^INSERT' | sort; }
objects() { grep -E '^(CREATE|ALTER TABLE ONLY|    ADD CONSTRAINT)' "$1" | sed 's/ *$//' | sort; }
step() { printf '\n== %s\n' "$*"; }

step "0. The copy is sanitized"
left="$(psql_at "select count(*) from users where email not like '%@sanitized.invalid'")"
[ "$left" = "0" ] || { echo "FAIL: $left users still have real addresses. Run sanitize.sql first."; exit 1; }
psql_at "select 'applications='||count(*) from applications union all select 'users='||count(*) from users union all select 'settings='||count(*) from settings" | tee "$out/volumes.txt"

step "1. Before: schema, data, Drizzle"
dump --schema-only > "$out/before-schema.sql"
rows > "$out/before-data.sql"
psql_at "select count(*)||' '||max(created_at) from drizzle.__drizzle_migrations" > "$out/drizzle-before.txt"
echo "Drizzle migrations applied (count, last): $(cat "$out/drizzle-before.txt")"
[ "$(cut -d' ' -f1 "$out/drizzle-before.txt")" = "23" ] || { echo "FAIL: expected Drizzle 0000-0022 (23 rows). Bring Node's migrations up to date first."; exit 1; }

step "2. Django: plan, then migrate --fake-initial"
django migrate --plan | tee "$out/plan.txt"
django migrate --fake-initial --noinput 2>&1 | tee "$out/migrate.txt"

step "3. After: compare"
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
comm -23 "$out/before-data.sql" "$out/after-data.sql" > "$out/rows-before-only.sql" || true
comm -13 "$out/before-data.sql" "$out/after-data.sql" > "$out/rows-after-only.sql" || true
# Django's setup migrations (configuration 0001-0004) do, once, what Node does on its first reads:
# create missing default rows and apply the workflow, template and ruleset upgrades. On a database
# Node has been serving they find nothing to do. Anything they did is listed for review; a row
# changed anywhere else fails the rehearsal.
setup_tables=' public.settings public.legal_documents public.document_templates public.rulesets public.workflow_versions public.applications '
table_counts() { cut -d' ' -f3 "$1" | sort | uniq -c | awk '{print $2, $1}'; }
{ table_counts "$out/rows-before-only.sql" | sed 's/^/before-only /'; table_counts "$out/rows-after-only.sql" | sed 's/^/after-only /'; } > "$out/rows-by-table.txt"
if [ ! -s "$out/rows-by-table.txt" ]; then
  echo "LOS rows changed: 0"
else
  bad=0
  while read -r side table count; do
    case "$setup_tables" in
      *" $table "*) echo "REVIEW: $table: $count rows $side (first-read setup Node would also apply)" ;;
      *) echo "FAIL: $table: $count rows $side"; bad=1 ;;
    esac
  done < "$out/rows-by-table.txt"
  [ "$bad" = 0 ] || exit 1
  if grep -q ' public.applications ' "$out/rows-by-table.txt"; then
    echo "REVIEW: cases were moved onto the current workflow version; check rows-before-only.sql / rows-after-only.sql before sign-off."
  fi
fi

step "4. makemigrations --check, second migrate, Drizzle untouched"
django makemigrations --check --dry-run 2>&1 | tee "$out/makemigrations.txt"
django migrate --noinput 2>&1 | tee "$out/migrate-again.txt"
grep -q "No migrations to apply" "$out/migrate-again.txt" || { echo "FAIL: second migrate applied something"; exit 1; }
psql_at "select count(*)||' '||max(created_at) from drizzle.__drizzle_migrations" > "$out/drizzle-after.txt"
cmp -s "$out/drizzle-before.txt" "$out/drizzle-after.txt" || { echo "FAIL: Drizzle tracking changed"; exit 1; }
echo "Drizzle tracking unchanged: $(cat "$out/drizzle-after.txt")"

step "Production-copy rehearsal passed. Evidence: $out"
