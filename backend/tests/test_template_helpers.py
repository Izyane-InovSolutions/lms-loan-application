"""Golden merge-field behavior, and setup/write preservation of versioned wording."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from configuration import templates
from tests import golden
from tests.node_env import offline_env

MODULE = "test_template_helpers"

def test_server_template_wording_matches_node():
    """The starting wording Node's server kept (api/_lib/templates.js, retired with Node; frozen),
    as template-vocabulary.json holds it."""
    vocabulary = templates.vocabulary()
    actual = {"placeholders": vocabulary["placeholders"], "earlierBodies": vocabulary["earlierBodies"]}
    for source, _, expected in golden.expectations(MODULE, "server-wording", {"source": "api/_lib/templates.js"}, None):
        assert actual == expected, source


def test_template_vocabulary_and_placeholder_helpers_match_node():
    repo = Path(__file__).resolve().parents[2]
    result = subprocess.run(["node", "backend/configuration/export-templates.mjs", "--check"], cwd=repo, env=offline_env(), capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    samples = [{"text": "Dear {{ Customer Name }}: {{conditions}}, {{charges}}, {{repayment_schedule}}. {{unknown}} {{unknown}} {{customer_signature}} {{no-key}}", "values": {"customer_name": "A\nB\x85C\u2028D", "conditions": "Clause 1\nClause 2", "charges": "A\nB", "repayment_schedule": "1\n2"}},
               {"text": "{{today}} {{ Amount }} {{ {{unknown_field}} }}", "values": {"amount": 5000, "today": None}},
               {"text": "{{customer_name}} {{conditions}}", "values": {"customer_name": {"name": "Object"}, "conditions": [1, 2]}},
               {"text": "{{\ufeffcustomer_name\ufeff}}", "values": {"customer_name": "Name"}}]
    kinds = [{"label": label, "requiresSignature": signed} for label in ("Welcome pack", "Café Terms") for signed in (False, True)]
    script = """
import {starterTemplate,fillPlaceholders,unknownPlaceholders,fieldKeyFor} from './frontend/src/config/templates.js';
let input='';for await(const c of process.stdin)input+=c;const {samples,kinds}=JSON.parse(input);
console.log(JSON.stringify({samples:samples.map(s=>({filled:fillPlaceholders(s.text,s.values),unknown:unknownPlaceholders(s.text)})),starters:kinds.map(starterTemplate),keys:['{{ Customer Name }}','***',null,'CAFÉ Field'].map(fieldKeyFor)}));
"""
    result = subprocess.run(["node", "--input-type=module", "-e", script], cwd=repo, env=offline_env(), input=json.dumps({"samples": samples, "kinds": kinds}),
                            capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert result.returncode == 0, result.stderr
    actual = {"samples": [{"filled": templates.fill_placeholders(s["text"], s["values"]), "unknown": templates.unknown_placeholders(s["text"])} for s in samples],
              "starters": [templates.starter_template(kind) for kind in kinds], "keys": [templates.field_key_for(key) for key in ("{{ Customer Name }}", "***", None, "CAFÉ Field")]}
    assert actual == json.loads(result.stdout)


@pytest.mark.django_db
@pytest.mark.skipif(not os.environ.get("DATABASE_URL"), reason="Set DATABASE_URL to isolated test Postgres.")
def test_template_setup_upgrades_only_starting_wording_and_gets_do_not_write():
    from django.db import connection
    from django.test.utils import CaptureQueriesContext
    from db.models import DocumentTemplate
    older = templates.vocabulary()["earlierBodies"]["loan_agreement"][0]
    original = DocumentTemplate.objects.get(kind="loan_agreement", status="published")
    DocumentTemplate.objects.filter(pk=original.pk).update(body=older)
    templates.prepare_templates()
    current = templates.published("loan_agreement")
    assert current["version"] == original.version + 1
    original.refresh_from_db()
    assert original.body == older and original.status == "retired"
    with CaptureQueriesContext(connection) as queries:
        templates.published("loan_agreement")
        templates.history("loan_agreement")
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in queries)
    own = templates.save_draft("loan_agreement", {"source": "text", "title": "Our terms", "body": "Our customized terms must never be replaced."}, None)
    saved = templates.publish_draft("loan_agreement", None)
    assert saved["id"] == own["id"] and saved["version"] == current["version"] + 1
    templates.prepare_templates()
    assert templates.published("loan_agreement")["body"] == own["body"]
