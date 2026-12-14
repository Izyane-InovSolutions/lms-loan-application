"""Validates every response against backend/contract/openapi.node.yaml (openapi-core)."""

from functools import lru_cache
import importlib.util

import httpx
import yaml
from openapi_core import OpenAPI
from openapi_core.datatypes import RequestParameters
from werkzeug.datastructures import Headers, ImmutableMultiDict

from . import config


@lru_cache(maxsize=1)
def _openapi() -> OpenAPI:
    spec = yaml.safe_load(config.CONTRACT_PATH.read_text(encoding="utf-8"))
    # The contract says "/" (relative); point it at the backend under test.
    spec["servers"] = [{"url": config.BASE_URL}]
    if config.TARGET == "django":
        module_spec = importlib.util.spec_from_file_location("los_contract_overrides", config.REPO_ROOT / "backend/core/contract_overrides.py")
        overrides = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(overrides)
        overrides.apply_parser_errors(spec)
        overrides.branding_version_operation(spec["paths"]["/api/v1/branding"]["get"])  # approved #17
        # Approved keep-or-fix #4 adds a refusal Node cannot produce. Keep the reference
        # contract unchanged, but validate that refusal against the shared error schema.
        for path, item in spec["paths"].items():
            if path.startswith(("/api/otp/", "/api/draft", "/api/ai/")):
                for method, operation in item.items():
                    if method in ("post", "put", "patch", "delete"):
                        operation["responses"]["403"] = {
                            "description": "Approved same-origin refusal (keep-or-fix #4).",
                            "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}},
                        }
    return OpenAPI.from_dict(spec)


class _Request:
    def __init__(self, request: httpx.Request):
        self.host_url = f"{request.url.scheme}://{request.url.netloc.decode()}"
        self.path = request.url.path
        self.full_url_pattern = self.host_url + self.path
        self.method = request.method.lower()
        cookie_header = request.headers.get("cookie", "")
        cookies = [tuple(part.strip().split("=", 1)) for part in cookie_header.split(";") if "=" in part]
        self.parameters = RequestParameters(
            query=ImmutableMultiDict(list(request.url.params.multi_items())),
            header=Headers(list(request.headers.items())),
            cookie=ImmutableMultiDict(cookies),
        )
        self.content_type = request.headers.get("content-type", "")
        self.body = request.content or None


class _Response:
    def __init__(self, response: httpx.Response):
        self.data = response.content
        self.status_code = response.status_code
        self.content_type = response.headers.get("content-type", "").split(";")[0]
        self.headers = Headers(list(response.headers.items()))


def validate(response: httpx.Response) -> None:
    """Raises if the response doesn't match what the contract documents for its operation."""
    _openapi().validate_response(_Request(response.request), _Response(response))
