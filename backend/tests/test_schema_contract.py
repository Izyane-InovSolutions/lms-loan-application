"""The served OpenAPI schema is valid with no warnings, and matches the reviewed contract
(contract/openapi.node.yaml) operation by operation, apart from approved-fix annotations."""
import io

from django.core.management import call_command


def test_schema_validates_without_warnings(tmp_path):
    call_command("spectacular", "--validate", "--fail-on-warn", "--file", str(tmp_path / "schema.yaml"))
    assert (tmp_path / "schema.yaml").read_text(encoding="utf-8").startswith("openapi: 3")


def test_served_schema_matches_the_contract():
    out = io.StringIO()
    call_command("contract_diff", stdout=out)
    text = out.getvalue()
    assert "Operations: contract 169, Django 169, matched 169" in text
    assert "The served schema matches the contract." in text


def test_generating_the_schema_twice_gives_the_same_schema():
    import json

    from core.schema import RouteSchemaGenerator
    first = json.dumps(RouteSchemaGenerator().get_schema(request=None, public=True), sort_keys=True, default=str)
    second = json.dumps(RouteSchemaGenerator().get_schema(request=None, public=True), sort_keys=True, default=str)
    assert first == second
