"""drf-spectacular wiring: the Node-style routes (core.routing) as documented endpoints, the
session-cookie security scheme, and the shared `Error` component (contract/openapi.base.yaml)."""

from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.generators import SchemaGenerator

from . import routing

from .openapi_components import SECURITY_SCHEMES


class RouteSchemaGenerator(SchemaGenerator):
    """Adds every core.routing route (one APIView each) to the endpoints Django's URLconf shows."""

    def _initialise_endpoints(self):
        if self.endpoints is None:
            super()._initialise_endpoints()
            self.endpoints = list(self.endpoints) + routing.all_endpoints()


class SessionCookieScheme(OpenApiAuthenticationExtension):
    target_class = "core.auth.SessionCookieAuthentication"
    name = "sessionCookie"

    def get_security_definition(self, auto_schema):
        return SECURITY_SCHEMES["sessionCookie"]
