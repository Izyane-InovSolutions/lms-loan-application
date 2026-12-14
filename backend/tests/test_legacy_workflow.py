"""Legacy conversion and stage-name upgrades are checked against Node's own functions."""
import copy
import itertools
import json
import os
from pathlib import Path
import subprocess

import pytest

from workflow.legacy import legacy_to_workflow, legacy_state_of, with_current_stage_names
from tests import golden
from tests.node_env import offline_env

MODULE = "test_legacy_workflow"


def run_node(script, payload):
    result = subprocess.run([golden.node_executable(), "--input-type=module", "-e", script], cwd=Path(__file__).resolve().parents[2], input=json.dumps(payload),
                            capture_output=True, text=True, encoding="utf-8", timeout=30, env=offline_env())
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_legacy_graph_mapping_and_stage_upgrades_match_node():
    configurations = [{"workflow": {"requireSecondApproval": four}, "offers": {"requireAcceptance": acceptance}, "lms": {"syncOn": sync},
                       "stages": {"labels": {"in_review": " Custom review "}, "checklist": [{"key": "identity", "requiredToApprove": True}],
                                  **({phase: [{"id": phase + "_step", "label": "First step", "products": ["personal"], "differentPerson": False}] for phase in ("review", "approval", "closing")} if custom else {})}}
                      for four, acceptance, sync, custom in itertools.product((False, True), (False, True), ("submit", "approval"), (False, True))]
    configurations.insert(0, {})
    cases = [{"status": status, "loanType": form, "stageProgress": progress}
             for status, form, progress in itertools.product(("submitted", "in_review", "pending_approval", "approved", "accepted", "info_requested", "disbursed", "declined", "withdrawn", "expired", "unknown"),
                                                           ("personal", "business"), ({}, {"review_step": {"done": True}}))]
    upgrades = [legacy_to_workflow(), {"start": "submitted", "states": [
        {"id": "submitted", "label": "New", "actions": [{"kind": "move", "label": "Start review", "to": "in_review"}]},
        {"id": "in_review", "label": "Appraisal", "actions": [{"label": "Recommend Underwriting"}]},
        {"id": "pending_approval", "label": "Underwriting", "actions": []},
        {"id": "approved", "label": "Offer made", "actions": []},
        {"id": "accepted", "label": "Offer accepted: confirm", "actions": []},
    ]}]
    upgrades.append({"start": "custom", "states": [{"id": "custom", "label": "Our name", "actions": []}]})
    script = """
import {legacyToWorkflow,legacyStateOf} from './src/config/workflow.js';
import {withCurrentStageNames} from './api/_lib/workflowVersions.js';
let input='';for await(const c of process.stdin)input+=c;
const {configurations,cases,upgrades}=JSON.parse(input);
console.log(JSON.stringify({graphs:configurations.map(s=>{const d=legacyToWorkflow(s);return {definition:d,states:cases.map(c=>legacyStateOf(d,c)),waiting:cases.map(c=>legacyStateOf(d,c,{fromStatus:'pending_approval'}))}}),upgrades:upgrades.map(withCurrentStageNames)}));
"""
    samples = {"configurations": configurations, "cases": cases, "upgrades": upgrades}
    found = golden.expectations(MODULE, "legacy-graphs", samples, lambda: run_node(script, samples))
    graphs = [{"definition": (definition := legacy_to_workflow(config)), "states": [legacy_state_of(definition, case) for case in cases],
               "waiting": [legacy_state_of(definition, case, "pending_approval") for case in cases]} for config in configurations]
    upgraded = [with_current_stage_names(definition) for definition in upgrades]
    for source, _, expected in found:
        assert graphs == expected["graphs"], source
        assert upgraded == expected["upgrades"], source


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_setup_uses_saved_settings_and_preserves_cases_then_regenerates_only_legacy_open_cases(monkeypatch):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from db.models import Application, Setting, WorkflowVersion
    from core.security._js import truncate_to_ms
    from workflow import versions

    monkeypatch.setattr(versions, "invalidate", lambda: None)
    WorkflowVersion.objects.all().delete()
    Setting.objects.update_or_create(key="stages", defaults={"value": {"review": [{"id": "branch", "label": "Branch review", "products": ["personal"]}]}})
    fields = {"loan_type": "personal", "applicant_email": "test@offline.test", "applicant_name": "Test", "amount": 5000, "tenure": 6,
              "total_repayable": 6500, "monthly_instalment": 1083.33, "data": {"keep": "unchanged"}}
    opened = Application.objects.create(reference="TEST-OPEN", submission_key="test-open", status="in_review", **fields)
    closed = Application.objects.create(reference="TEST-CLOSED", submission_key="test-closed", status="disbursed", **fields)
    current = versions.prepare_workflows(clear_cache=False)
    opened.refresh_from_db()
    closed.refresh_from_db()
    assert (opened.state, closed.state, opened.workflow_version) == ("branch", "paid_out", 1)
    assert opened.state_entered_at == truncate_to_ms(opened.updated_at)
    assert opened.data == fields["data"]
    assert current["definition"]["states"][2]["id"] == "branch"
    assert versions.prepare_workflows(clear_cache=False)["version"] == 1
    assert WorkflowVersion.objects.count() == 1

    Setting.objects.update_or_create(key="stages", defaults={"value": {"review": [{"id": "branch", "label": "Renamed branch review", "products": ["personal"]}]}})
    latest = versions.regenerate_legacy_workflow(clear_cache=False)
    opened.refresh_from_db()
    closed.refresh_from_db()
    assert (latest["version"], opened.workflow_version, closed.workflow_version) == (2, 2, 1)
    assert opened.state == "branch" and opened.data == fields["data"]
    assert WorkflowVersion.objects.get(version=1).status == "retired"
    with CaptureQueriesContext(connection) as queries:
        versions.get_published_workflow()
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries)

    WorkflowVersion.objects.filter(version=2).update(legacy=False)
    Setting.objects.filter(key="offers").update(value={"requireAcceptance": False})
    assert versions.regenerate_legacy_workflow(clear_cache=False)["version"] == 2
    assert WorkflowVersion.objects.count() == 2


def test_legacy_stage_validation_matches_node(monkeypatch):
    from configuration import stages
    from core.roles import BUILT_IN_ROLES
    monkeypatch.setattr(stages, "list_roles", lambda: [{"key": key} for key in BUILT_IN_ROLES])
    cases = [{}, {"checklist": [{"label": "x"}]}, {"review": [{"label": "Café"}, {"label": "Cafe"}]},
             {"checklist": [{"key": "Identity", "label": "Identity"}, {"key": "Identity", "label": "Identity again"}],
              "approval": [{"id": "credit", "label": "Credit review", "checks": ["identity", "none"], "roles": ["admin", "admin", "none"], "products": ["personal", "personal"]}]},
             {"closing": [{"label": "Next", "differentPerson": True}]}, {"review": [{"label": str(i)} for i in range(12)]}]
    script = """
import fs from 'node:fs';import {text} from './api/_lib/http.js';
import {PHASE_KEYS,RENAMABLE_STATUSES} from './src/config/stages.js';
let input='';for await(const c of process.stdin)input+=c;const {cases,keys}=JSON.parse(input);
const source=fs.readFileSync('api/_lib/stages.js','utf8').slice(fs.readFileSync('api/_lib/stages.js','utf8').indexOf('const MAX_STAGES_PER_PHASE')).replace('export const validateStagesConfig','const validateStagesConfig');
const validate=new Function('text','PHASE_KEYS','RENAMABLE_STATUSES','listRoles',source+';return validateStagesConfig;')(text,PHASE_KEYS,RENAMABLE_STATUSES,async()=>keys.map(key=>({key})));
console.log(JSON.stringify(await Promise.all(cases.map(async value=>{try{return {value:await validate(value)}}catch(e){return {error:e.message}}}))));
"""
    payload = {"cases": cases, "keys": list(BUILT_IN_ROLES)}
    found = golden.expectations(MODULE, "stage-validation", payload, lambda: run_node(script, payload))
    actual = []
    for case in cases:
        try:
            actual.append({"value": stages.validate(case)})
        except Exception as error:
            actual.append({"error": str(error)})
    for source, _, expected in found:
        assert actual == expected, source
