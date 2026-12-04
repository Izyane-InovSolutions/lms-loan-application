"""Site-level views: the health check and the 404/500 answers server.js and the router give."""

import logging

from django.db import connection
from django.http import HttpResponse

from .http import SERVER_ERROR_MESSAGE, error_response
from .middleware import is_v1

log = logging.getLogger("los.server")


def healthz(request):
    """server.js /healthz (any method): `select 1`, then {"ok":true} or 503 {"ok":false}."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("select 1")
        return HttpResponse(b'{"ok":true}', content_type="application/json")
    except Exception as error:  # noqa: BLE001 - any database failure means unhealthy
        log.error("[healthz] %s", error)
        return HttpResponse(b'{"ok":false}', status=503, content_type="application/json")


healthz.los_routed = True


def plain_not_found(request, exception=None):
    """server.js for any path it has no handler for: 404, the text `Not found`, no Content-Type."""
    response = HttpResponse(b"Not found", status=404)
    del response["Content-Type"]
    return response


plain_not_found.los_routed = True


def not_found(request, exception=None):
    """handler404: the router's JSON 404 under /api/v1/, server.js's plain one elsewhere."""
    if is_v1(request.path):
        return error_response(404, "Not found.", "not_found")
    return plain_not_found(request)


def server_error(request):
    """handler500 (an error that escaped everything else)."""
    if is_v1(request.path):
        return error_response(500, SERVER_ERROR_MESSAGE, "server_error")
    return HttpResponse(b'{"message":"Something went wrong on our side."}', status=500, content_type="application/json")
