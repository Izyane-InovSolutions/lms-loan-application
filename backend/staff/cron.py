"""The scheduled-maintenance endpoint, /api/cron/purge-expired-drafts (api/cron/purge-expired-drafts.js).

Outside the /api/v1 router, as in Node: any method, no `Cache-Control: no-store`, and error
bodies `{message}` without a `code` (keep-or-fix #4 covers the otp/draft/ai endpoints only).
Authorised by exactly `Authorization: Bearer <CRON_SECRET>`, compared in constant time. A
deployment without CRON_SECRET refuses with 503 rather than letting anyone run the
deletions; only local development may skip the secret. nginx/Caddy also block the path
from outside. The work is the same run as Celery beat's (staff/scheduler.py), which also
stops the two from repeating one day's work.
"""
from django.conf import settings

from core.contract import documented
from core.json import json_response
from core.security._js import timing_safe_equal
from staff.links import app_origin

from .scheduler import requested_run


def authorised(request) -> bool:
    expected = f"Bearer {settings.CRON_SECRET}".encode("utf-8")
    given = str(request.META.get("HTTP_AUTHORIZATION") or "").encode("utf-8")
    return timing_safe_equal(given, expected)


def run(request):
    if not settings.CRON_SECRET:
        if settings.IS_PRODUCTION:
            return json_response({"message": "Set CRON_SECRET to enable the scheduled maintenance."}, status=503)
    elif not authorised(request):
        return json_response({"message": "Unauthorized"}, status=401)
    return json_response(requested_run(app_origin(request), source="cron"))


@documented("GET", "/api/cron/purge-expired-drafts")
def run_documented(request):
    return run(request)


def run_other_method(request):
    return run(request)


# Node's handler does not look at the method; the contract documents GET (Vercel and
# deploy/los-cron use it). The other methods are served but not documented.
run_other_method.los_undocumented = True

CRON_PATH = "/api/cron/purge-expired-drafts"
ROUTES = [("GET", CRON_PATH, run_documented), *[(method, CRON_PATH, run_other_method) for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")]]
