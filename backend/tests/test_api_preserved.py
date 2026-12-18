"""Nothing that existed before the integration framework was removed, renamed or changed.

contract/baseline-2026-12-17.json was made from the schema the server gave at commit 693c580, before the first line
of that work: every operation with a fingerprint of everything its schema says, references followed. This compares it
with the schema served now. To accept a deliberate change, the owner approves it and the entry is replaced."""
import hashlib
import json
from pathlib import Path

import pytest

BASELINE = Path(__file__).resolve().parent.parent / "contract" / "baseline-2026-12-17.json"
METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")


def followed(value, components, inside=()):
    """`value` with each reference replaced by what it names (a name again, where it contains itself)."""
    if isinstance(value, dict):
        ref = value.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/"):
            section, name = ref.split("/")[2:4]
            return {"recursive": name} if ref in inside else {"ref": name, "is": followed(components[section][name], components, (*inside, ref))}
        return {key: followed(entry, components, inside) for key, entry in value.items()}
    return [followed(entry, components, inside) for entry in value] if isinstance(value, list) else value


def fingerprints(schema):
    """{"GET /path": {operationId, fingerprint}} for every operation of a schema."""
    found = {}
    for path, item in schema["paths"].items():
        for method in METHODS:
            if method in item:
                written = json.dumps(followed(item[method], schema["components"]), sort_keys=True, ensure_ascii=False, default=str)
                found[f"{method.upper()} {path}"] = {"operationId": item[method]["operationId"], "fingerprint": hashlib.sha256(written.encode()).hexdigest()}
    return dict(sorted(found.items()))


@pytest.fixture(scope="module")
def schema():
    from core.schema import RouteSchemaGenerator
    return json.loads(json.dumps(RouteSchemaGenerator().get_schema(request=None, public=True), default=str))


@pytest.fixture(scope="module")
def served(schema):
    return fingerprints(schema)


@pytest.fixture(scope="module")
def before():
    return json.loads(BASELINE.read_text(encoding="utf-8"))["operations"]


def test_every_operation_there_was_is_still_there(before, served):
    assert len(before) == 207  # 169 of Node's and 38 only Django had
    assert not set(before) - set(served)


def test_no_operation_there_was_has_changed(before, served):
    assert [name for name, entry in before.items() if served.get(name) != entry] == []


def test_only_what_the_owner_approved_has_a_new_fingerprint(before):
    """Each entry replaced since commit 693c580 says when, why and what it was (docs/integrations/API-PRESERVATION.md)."""
    approved = json.loads(BASELINE.read_text(encoding="utf-8"))["approved"]
    assert set(approved) == {"PUT /api/v1/settings/{key}"}
    assert all(entry["was"] != before[name]["fingerprint"] and entry["on"] and entry["why"] for name, entry in approved.items())


def test_what_was_added_is_only_what_was_reviewed(before, served):
    import yaml

    from core.contract import INTEGRATIONS_PATH
    reviewed = yaml.safe_load(INTEGRATIONS_PATH.read_text(encoding="utf-8"))
    assert set(served) - set(before) == {f"{method.upper()} {path}" for path, item in reviewed["paths"].items() for method in item}


def test_a_change_would_be_noticed(before, schema):
    changed = json.loads(json.dumps(schema))
    changed["components"]["schemas"]["Error"]["required"] = ["message"]  # something most operations only refer to
    assert sum(entry != before[name] for name, entry in fingerprints(changed).items() if name in before) > 150
