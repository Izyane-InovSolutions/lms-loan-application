"""drf-spectacular documentation taken from the contract itself
(backend/contract/fragments/auth-users.openapi.yaml), so the Django schema says exactly what
the contract says: operation id, summary, description, tags, parameters, request body,
every response with its description and schema, and the x-permission / x-source /
x-side-effects extensions.

    @contract("usersList")
    def list_users(request): ...

Component schemas are inlined (the shared `Error` and `Ok` stay references: settings appends
them from contract/openapi.base.yaml).
"""

from __future__ import annotations

import copy
import functools
from pathlib import Path

import yaml
from drf_spectacular.utils import OpenApiParameter, OpenApiRequest, OpenApiResponse, extend_schema

CONTRACT_DIR = Path(__file__).resolve().parent.parent / "contract"
FRAGMENT = CONTRACT_DIR / "fragments" / "auth-users.openapi.yaml"
SHARED_SCHEMAS = {"Error", "Ok"}
METHODS = ("get", "post", "put", "patch", "delete")


@functools.lru_cache(maxsize=1)
def _documents():
    with open(FRAGMENT, encoding="utf-8") as handle:
        fragment = yaml.safe_load(handle)
    with open(CONTRACT_DIR / "openapi.base.yaml", encoding="utf-8") as handle:
        base = yaml.safe_load(handle)
    return fragment, base


def _component(ref: str):
    fragment, base = _documents()
    _, _, kind, name = ref.split("/", 3)
    for document in (fragment, base):
        found = (document.get("components") or {}).get(kind, {}).get(name)
        if found is not None:
            return found
    raise KeyError(f"{ref} is not in the contract")


def _inline(node):
    """The node with every component reference replaced by its definition, except the shared ones."""
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/"):
            name = ref.rsplit("/", 1)[1]
            if ref.startswith("#/components/schemas/") and name in SHARED_SCHEMAS:
                return dict(node)
            return _inline(copy.deepcopy(_component(ref)))
        return {key: _inline(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_inline(item) for item in node]
    return node


@functools.lru_cache(maxsize=None)
def _operation(operation_id: str):
    fragment, _ = _documents()
    for path_item in fragment["paths"].values():
        for method in METHODS:
            operation = path_item.get(method)
            if operation and operation.get("operationId") == operation_id:
                return path_item.get("parameters") or [], operation
    raise KeyError(f"operationId {operation_id} is not in {FRAGMENT.name}")


def _json_schema(content):
    media = (content or {}).get("application/json")
    return _inline(media["schema"]) if media and "schema" in media else None


def schema_kwargs(operation_id: str) -> dict:
    shared_parameters, operation = _operation(operation_id)
    parameters = []
    for parameter in [*shared_parameters, *(operation.get("parameters") or [])]:
        parameter = _inline(parameter)
        location = {"query": OpenApiParameter.QUERY, "path": OpenApiParameter.PATH, "header": OpenApiParameter.HEADER}[parameter["in"]]
        parameters.append(
            OpenApiParameter(
                name=parameter["name"],
                type=parameter.get("schema") or {"type": "string"},
                location=location,
                required=bool(parameter.get("required", location == OpenApiParameter.PATH)),
                description=parameter.get("description", ""),
            )
        )
    request = None
    body = operation.get("requestBody")
    if body:
        request = OpenApiRequest(_json_schema(body.get("content")))
    responses = {}
    for status, response in (operation.get("responses") or {}).items():
        response = _inline(response)
        responses[int(status)] = OpenApiResponse(response=_json_schema(response.get("content")), description=response.get("description", ""))
    extensions = {key: value for key, value in operation.items() if key.startswith("x-")}
    kwargs = {
        "operation_id": operation_id,
        "summary": operation.get("summary"),
        "description": operation.get("description", ""),
        "tags": operation.get("tags"),
        "parameters": parameters,
        "responses": responses,
        "extensions": extensions or None,
    }
    if request is not None:
        kwargs["request"] = request
    else:
        kwargs["request"] = None
    return kwargs


def contract(operation_id: str):
    """Decorator: the view's drf-spectacular schema, from the contract."""
    return extend_schema(**schema_kwargs(operation_id))
