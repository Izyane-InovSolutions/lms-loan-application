"""URL map. Paths are identical to the Node backend's (backend/contract/openapi.node.yaml);
each module adds its routes under /api/v1 in its own urls.py."""

from django.urls import include, path

from core import api_docs, views as core_views

urlpatterns = [
    path("healthz", core_views.healthz),
    path("api/schema", api_docs.schema, name="schema"),
    path("api/docs", api_docs.swagger, name="swagger-ui"),
    path("api/redoc", api_docs.redoc, name="redoc"),
    path("api/docs/assets/<path:name>", api_docs.asset),
    path("", include("core.urls")),
]

handler404 = "core.views.not_found"
handler500 = "core.views.server_error"
