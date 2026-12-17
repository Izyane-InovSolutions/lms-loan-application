"""Run the JS and Python graph rules on identical editor inputs."""
import copy
import json
import os
import re
from pathlib import Path
import subprocess

import pytest

from configuration.defaults import default_rows
from core.roles import BUILT_IN_ROLES
from workflow.definition import sanitize, validate
from tests import golden
from .node_env import offline_env

MODULE = "test_workflow_definition"


@pytest.mark.parametrize("start,message", [("constructor", "seenPhases[state.id].add is not a function"), ("safe", "(seenPhases[state.id] || []) is not iterable")])
def test_reserved_state_id_preserves_nodes_failure(start, message):
    from workflow.definition import analyze
    definition = {"start": start, "states": [{"id": "constructor", "label": "Constructor", "type": "work", "actions": []}]}
    with pytest.raises(TypeError, match=re.escape(message)):
        analyze(definition)


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_workflow_cache_is_invalidated_and_reads_do_not_write(monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from staff.db import execute
    from workflow import versions
    from core.json import dumps

    class Store:
        def __init__(self):
            self.data = {}
            self.client = self
        def get(self, key):
            return copy.deepcopy(self.data.get(key))
        def set(self, key, value, **options):
            self.data[key] = copy.deepcopy(value)
        def scan_iter(self, match, **options):
            return iter([key for key in self.data if key.startswith(versions.CACHE_PREFIX)])
        def delete(self, *keys):
            for key in keys:
                self.data.pop(key, None)

    store = Store()
    monkeypatch.setattr(versions, "kv", store)
    with CaptureQueriesContext(connection) as queries:
        first = versions.get_published_workflow()
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries)
    assert store.data
    changed = copy.deepcopy(first["definition"])
    changed["states"][0]["label"] = "New label"
    execute("UPDATE workflow_versions SET definition = %s::jsonb WHERE status = 'published'", [dumps(changed)])
    versions.invalidate()
    assert not store.data
    assert versions.get_published_workflow()["definition"]["states"][0]["label"] == "New label"
    versions.save_draft_workflow(sanitize(changed), "Review", None)
    published = versions.publish_draft_workflow(None, None)
    assert published["version"] == first["version"] + 1 and published["legacy"] is False
    assert versions.get_draft_workflow() is None
    assert [row["status"] for row in versions.list_workflow_history()] == ["published", "retired"]


def test_editor_sanitization_and_validation_match_node():
    base = default_rows()["workflow"]["definition"]
    samples = [{}, copy.deepcopy(base)]
    mutations = [
        ("submitted", "label", "x"), ("submitted", "label", "😀"), ("submitted", "disabled", True),
        ("submitted", "products", ["personal"]), ("submitted", "appraisal", True),
        ("approved", "disabled", True), ("approved", "offer", {"onAccept": "missing"}),
        ("appraisal", "roles", ["partner_staff", "not_here"]),
        ("appraisal", "documents", [{"kind": "offer_letter", "required": True}]),
        ("appraisal", "actions", [{"id": "loop", "label": "Loop", "kind": "move", "to": "submitted"}]),
        ("appraisal", "actions", []), ("appraisal", "products", ["personal", "personal"]),
        ("in_review", "work", "terms"), ("accepted", "askApplicant", True),
        ("accepted", "actions", [{"label": "Back", "kind": "return", "to": "in_review"}]),
        ("appraisal", "actions", [{"label": "Nowhere", "kind": "approve", "to": "missing"}]),
        ("appraisal", "type", "constructor"),
        ("appraisal", "actions", [{"kind": "constructor", "to": "missing"}]),
    ]
    for id, key, value in mutations:
        item = copy.deepcopy(base)
        next(state for state in item["states"] if state["id"] == id)[key] = value
        samples.append(item)
    role_list = [{"key": key, "label": role["label"], "permissions": role["permissions"]} for key, role in BUILT_IN_ROLES.items()]
    kinds = [{"key": "offer_letter", "label": "Offer letter", "retired": False}, {"key": "loan_agreement", "label": "Facility letter", "retired": False}]
    script = """
import {sanitizeWorkflow} from './api/_handlers/workflowConfig.js';
import {validateWorkflow} from './src/config/workflow.js';
let input='';for await(const c of process.stdin)input+=c;
const {samples,roles,kinds}=JSON.parse(input);
console.log(JSON.stringify(samples.map(s=>{const d=sanitizeWorkflow(s);return {definition:d,validation:validateWorkflow(d,{roles,documentKinds:kinds})}})));
"""
    payload = {"samples": samples, "roles": role_list, "kinds": kinds}

    def run_node():
        result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=60, env=offline_env())
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    found = golden.expectations(MODULE, "editor-sanitization", payload, run_node)
    actual = []
    for sample in samples:
        definition = sanitize(sample)
        actual.append({"definition": definition, "validation": validate(definition, roles=role_list, document_kinds=kinds)})
    for source, _, expected in found:
        for index in range(len(samples)):
            assert actual[index] == expected[index], f"sample {index} ({source})"
