"""Every /api/v1 and standalone /api route.

Routes are not listed here: modules declare them Node-style (core/routing.py) and register
them in settings.LOS_V1_ROUTES / LOS_STANDALONE_ROUTES, in Node's order. Two catch-alls hand
the requests to core.routing, which matches, 404s and 405s exactly as api/_lib/http.js does.
"""

from django.urls import re_path

from . import routing, views

urlpatterns = [
    re_path(r"^api/v1/", routing.v1_view),
    re_path(r"^api/(?!v1/)", routing.standalone_view),
    # Anything else: server.js's plain-text 404 (the built site is served by nginx/Caddy).
    re_path(r"", views.plain_not_found),
]
