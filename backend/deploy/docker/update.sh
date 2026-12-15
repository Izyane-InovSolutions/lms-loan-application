#!/usr/bin/env bash
# Updates the stack to the code in this checkout, in an order that keeps the site up if
# anything fails: back up, build, migrate, and only then replace the running services.
#
#   backend/deploy/docker/update.sh            after `git pull`
#   backend/deploy/docker/update.sh --pull     git pull first
set -euo pipefail
cd "$(dirname "$0")"

if [ "${1:-}" = "--pull" ]; then
  git -C ../../.. pull --ff-only
fi

echo "== Backing up"
docker compose run --rm backup now

echo "== Building"
# django-migrate builds los-api (api, worker and beat run it); app builds los-site.
docker compose build django-migrate app

# On its own first: if a migration fails, the services still running are left alone.
# (`up` alone would remove them before finding out.)
echo "== Migrating"
docker compose run --rm django-migrate

echo "== Starting"
docker compose up -d --remove-orphans

for _ in $(seq 1 30); do
  if [ "$(docker compose ps app --format '{{.Health}}')" = "healthy" ]; then
    echo "== Done: app is healthy"
    exit 0
  fi
  sleep 2
done
echo "!! app is not healthy after 60 s: docker compose logs app api" >&2
exit 1
