"""Validates every response against backend/contract/openapi.node.yaml (openapi-core)."""

from functools import lru_cache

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
