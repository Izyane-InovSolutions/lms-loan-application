"""The API documentation: Swagger UI (/api/docs), ReDoc (/api/redoc) and the schema (/api/schema).

Who may see it, the same for every address here (settings.py):

- LOS_API_DOCS_ENABLED off: server.js's plain 404, as if the pages didn't exist. This is the
  default everywhere but in development and test on this machine (IS_LOCAL);
- on, in production: signed-in administrators only (settings.manage);
- on, in development or test: open.

Nothing is loaded from another site. The scripts and styles are the files of the pinned
drf-spectacular-sidecar package, served under the versioned addresses SPECTACULAR_SETTINGS gives
them, and the pages' Content-Security-Policy refuses everything else, inline scripts included.
One thing is taken out of them: the logo ReDoc's footer loads from Redocly's site (its text link
stays).
"""

import functools
from pathlib import Path

import drf_spectacular_sidecar
from django.conf import settings
from django.http import HttpResponse
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerSplitView

from .rbac import require_user
from .views import plain_not_found

# Styles may be inline (both pages create them as they run); scripts may not. ReDoc searches in a
# worker it starts from a blob.
PAGE_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "font-src 'self' data:; connect-src 'self'; worker-src blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)

_FILES = Path(drf_spectacular_sidecar.__file__).parent / "static" / "drf_spectacular_sidecar"
_SWAGGER_UI = settings.SPECTACULAR_SETTINGS["SWAGGER_UI_DIST"]
_REDOC = settings.SPECTACULAR_SETTINGS["REDOC_DIST"]
_JS = "application/javascript; charset=utf-8"
# The only files served, by address.
ASSETS = {
    f"{_SWAGGER_UI}/swagger-ui.css": ("swagger-ui-dist/swagger-ui.css", "text/css; charset=utf-8"),
    f"{_SWAGGER_UI}/swagger-ui-bundle.js": ("swagger-ui-dist/swagger-ui-bundle.js", _JS),
    f"{_SWAGGER_UI}/swagger-ui-standalone-preset.js": ("swagger-ui-dist/swagger-ui-standalone-preset.js", _JS),
    f"{_SWAGGER_UI}/favicon-32x32.png": ("swagger-ui-dist/favicon-32x32.png", "image/png"),
    f"{_REDOC}/bundles/redoc.standalone.js": ("redoc/bundles/redoc.standalone.js", _JS),
}
# ReDoc's own code draws nothing (null) when this image fails to load; here it never asks for it.
REDOC_LOGO = b'e?n.createElement("img",{alt:"redocly logo",onError:()=>t(!1),src:"https://cdn.redoc.ly/redoc/logo-mini.svg"}):null'


def _documentation(view, policy=None):
    @functools.wraps(view)
    def guarded(request, *args, **kwargs):
        if not settings.LOS_API_DOCS_ENABLED:
            return plain_not_found(request)
        if settings.IS_PRODUCTION:
            require_user(request, permission="settings.manage")
        response = view(request, *args, **kwargs)
        response.setdefault("Cache-Control", "no-store")
        if policy:
            response["Content-Security-Policy"] = policy
        return response

    return guarded


def _asset(request, name):
    source, content_type = ASSETS.get(request.path, (None, None))
    if not source:
        return plain_not_found(request)
    response = HttpResponse((_FILES / source).read_bytes().replace(REDOC_LOGO, b"null"), content_type=content_type)
    # The version is in the address, so a browser may keep the file; a shared cache may not.
    response["Cache-Control"] = "private, max-age=31536000, immutable"
    return response


schema = _documentation(SpectacularAPIView.as_view())
# The "split" view sends its start-up script as a file of its own (/api/docs?script=), not inline.
swagger = _documentation(SpectacularSwaggerSplitView.as_view(url_name="schema"), PAGE_POLICY)
redoc = _documentation(SpectacularRedocView.as_view(url_name="schema", template_name="core/redoc.html"), PAGE_POLICY)
asset = _documentation(_asset)
