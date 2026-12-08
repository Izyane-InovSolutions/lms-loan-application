"""Approved Django differences must be documented without changing the Node contract."""
import copy

import pytest

from core.contract_overrides import apply_parser_errors


def test_parser_overlay_preserves_business_errors_and_read_operations():
    source = {"components": {"responses": {"BadInput": {
        "description": "A business refusal.",
        "content": {"application/json": {"schema": {"type": "object", "required": ["errors"]}}},
    }}}}
    original = copy.deepcopy(source)
    schema = {"paths": {"/api/v1/example": {
        "get": {"responses": {"200": {"description": "Read"}}},
        "post": {"responses": {"400": {"$ref": "#/components/responses/BadInput"}}},
    }}}
    read = copy.deepcopy(schema["paths"]["/api/v1/example"]["get"])
    apply_parser_errors(schema, source)
    assert source == original
    operation = schema["paths"]["/api/v1/example"]
    assert operation["get"] == read
    errors = operation["post"]["responses"]
    assert errors["400"]["content"]["application/json"]["schema"]["anyOf"] == [
        {"type": "object", "required": ["errors"]}, {"$ref": "#/components/schemas/Error"},
    ]
    for status in ("400", "413"):
        assert errors[status]["headers"]["Cache-Control"]["schema"]["enum"] == ["no-store"]


@pytest.mark.parametrize("status,code", [(400, "invalid_json"), (413, "too_large")])
def test_parity_validates_approved_django_parser_errors(monkeypatch, status, code):
    from pathlib import Path
    import httpx

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "parity"))
    from harness import contract

    response = httpx.Response(status, request=httpx.Request("PUT", contract.config.BASE_URL + "/api/v1/settings/prescreen"),
                              json={"code": code, "message": "Rejected."}, headers={"Cache-Control": "no-store"})
    try:
        monkeypatch.setattr(contract.config, "TARGET", "django")
        contract._openapi.cache_clear()
        contract.validate(response)
    finally:
        contract._openapi.cache_clear()
