"""The served OpenAPI schema is valid with no warnings, and matches the reviewed contract
(contract/openapi.node.yaml) operation by operation, apart from approved-fix annotations and the
operations only Django has (contract/openapi.django.yaml)."""
import copy
import io

import pytest
from django.core.management import CommandError, call_command

from core.contract import additions, contract

READ_REPORT = "/api/v1/applications/{id}/crb"


def test_schema_validates_without_warnings(tmp_path):
    call_command("spectacular", "--validate", "--fail-on-warn", "--file", str(tmp_path / "schema.yaml"))
    assert (tmp_path / "schema.yaml").read_text(encoding="utf-8").startswith("openapi: 3")


def test_served_schema_matches_the_contract():
    out = io.StringIO()
    call_command("contract_diff", stdout=out)
    text = out.getvalue()
    assert "Operations: contract 169, Django 169, matched 169" in text
    listed = next(line for line in text.splitlines() if line.startswith("Django only (contract/openapi.django.yaml): "))
    assert f"GET {READ_REPORT}" in listed and listed.count("/api/v1/") == 83  # 38 before the integrations, which add 45
    assert "The served schema matches the contract." in text


def without_the_operation(document):
    del document["paths"][READ_REPORT]


def with_another_operation(document):
    document["paths"]["/api/v1/unserved"] = document["paths"][READ_REPORT]


def with_another_permission_error(document):
    document["paths"][READ_REPORT]["get"]["responses"]["403"] = {"description": "Something else."}


def with_another_schema(document):
    document["components"]["schemas"]["CreditReportScore"]["properties"]["score"]["type"] = "string"


@pytest.mark.parametrize("change, finding", [
    (without_the_operation, f"extra: GET {READ_REPORT}"), (with_another_operation, "missing: GET /api/v1/unserved"),
    (with_another_permission_error, f"different: {{'operation': 'GET {READ_REPORT}', 'field': 'responses'}}"), (with_another_schema, "components: schemas/CreditReportScore: differs")])
def test_an_operation_only_django_has_must_be_the_reviewed_one(monkeypatch, change, finding):
    reviewed = copy.deepcopy(additions())
    change(reviewed)
    monkeypatch.setattr("configuration.management.commands.contract_diff.additions", lambda: reviewed)
    out = io.StringIO()
    with pytest.raises(CommandError, match="differs from the contract"):
        call_command("contract_diff", stdout=out)
    assert finding in out.getvalue()


def test_the_django_only_contract_repeats_nothing_of_nodes():
    node, django = contract(), additions()
    assert not {(path, method) for path, item in django["paths"].items() for method in item} & {(path, method) for path, item in node["paths"].items() for method in item}
    assert not set(django["components"]["schemas"]) & set(node["components"]["schemas"]) and set(django["components"]) == {"schemas"}


def test_generating_the_schema_twice_gives_the_same_schema():
    import json

    from core.schema import RouteSchemaGenerator
    first = json.dumps(RouteSchemaGenerator().get_schema(request=None, public=True), sort_keys=True, default=str)
    second = json.dumps(RouteSchemaGenerator().get_schema(request=None, public=True), sort_keys=True, default=str)
    assert first == second
