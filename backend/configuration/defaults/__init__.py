"""The defaults the Django port takes from Node, exported by Node's `export.mjs` in this folder
(retired with Node; the files are frozen, checked against tests/golden/fixtures/test_batch_one.json).

- `setting_defaults.json`: SETTING_DEFAULTS and SECRET_FIELDS (read by core.settings_store).
- `default_rows.json`: the rows Node inserts lazily on its first read of each (keep-or-fix #3).
  Here they are created once, by the data migration `configuration/0001_default_rows` (or
  `manage.py ensure_defaults`), so every GET is read-only and answers exactly as Node's would
  after its first call:
    * legal_documents: `terms` and `privacy` placeholder, version 1, published (api/_lib/legal.js);
    * document_templates: each built-in kind's starting wording, version 1 (api/_lib/templates.js);
    * rulesets: the default credit policy, version 1 (api/_lib/prescreen/rulesets.js);
    * workflow_versions: version 1 made from the (default) settings, legacy (api/_lib/workflowVersions.js).

Each insert happens only when no published row of its kind exists, so running it against a
database Node has already used changes nothing. `tests/test_batch_one.py`
re-runs the export with Node and fails if these files are out of date.
"""

from __future__ import annotations

import functools
import json
import logging
from pathlib import Path

from core.json import dumps

HERE = Path(__file__).resolve().parent
ROWS_FILE = HERE / "default_rows.json"
# The settings the first (legacy) workflow version is made from: with any of these saved, the
# exported definition (built from the defaults) would not be the one Node builds.
LEGACY_WORKFLOW_KEYS = ("workflow", "offers", "stages", "lms")

log = logging.getLogger(__name__)


@functools.lru_cache(maxsize=1)
def default_rows() -> dict:
    """The exported rows (immutable data shipped with the code)."""
    with open(ROWS_FILE, encoding="utf-8") as handle:
        return json.load(handle)


# Node stamps `new Date()`: milliseconds.
_NOW = "date_trunc('milliseconds', now())"


def _exists(cursor, sql, params) -> bool:
    cursor.execute(sql, params)
    return cursor.fetchone() is not None


def ensure_default_rows(connection) -> list[str]:
    """Creates whichever default rows are missing. Returns what was created, e.g.
    ``["legal:terms", "template:offer_letter", "ruleset", "workflow"]``. Idempotent."""
    rows = default_rows()
    created: list[str] = []
    with connection.cursor() as cursor:
        for doc in rows["legal"]:
            if _exists(cursor, "SELECT 1 FROM legal_documents WHERE kind = %s AND status = 'published' LIMIT 1", [doc["kind"]]):
                continue
            cursor.execute(
                f"INSERT INTO legal_documents (kind, version, status, title, body, published_at) "
                f"VALUES (%s, %s, %s, %s, %s, {_NOW}) ON CONFLICT DO NOTHING",
                [doc["kind"], doc["version"], doc["status"], doc["title"], doc["body"]],
            )
            created.append(f"legal:{doc['kind']}")

        for template in rows["templates"]:
            if _exists(cursor, "SELECT 1 FROM document_templates WHERE kind = %s AND status = 'published' LIMIT 1", [template["kind"]]):
                continue
            cursor.execute(
                f"INSERT INTO document_templates (kind, version, status, source, title, body, fields, published_at) "
                f"VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb, {_NOW}) ON CONFLICT DO NOTHING",
                [template["kind"], template["version"], template["status"], template["source"], template["title"], template["body"], dumps(template["fields"])],
            )
            created.append(f"template:{template['kind']}")

        ruleset = rows["ruleset"]
        if not _exists(cursor, "SELECT 1 FROM rulesets WHERE status = 'published' LIMIT 1", []):
            cursor.execute(
                f"INSERT INTO rulesets (version, status, rules, note, published_at) "
                f"VALUES (%s, %s, %s::jsonb, %s, {_NOW}) ON CONFLICT DO NOTHING",
                [ruleset["version"], ruleset["status"], dumps(ruleset["rules"]), ruleset["note"]],
            )
            created.append("ruleset")

        workflow = rows["workflow"]
        if not _exists(cursor, "SELECT 1 FROM workflow_versions WHERE status = 'published' LIMIT 1", []):
            customised = _exists(cursor, "SELECT 1 FROM settings WHERE key = ANY(%s) LIMIT 1", [list(LEGACY_WORKFLOW_KEYS)])
            has_cases = _exists(cursor, "SELECT 1 FROM applications LIMIT 1", [])
            if customised or has_cases:
                # Node builds version 1 from the saved settings and puts existing cases on it
                # (legacyToWorkflow + mapCasesOnto); configuration/0002_prepare_workflows and
                # ensure_defaults perform that setup next. The
                # exported definition is only right for an untouched database.
                log.info("Custom workflow setup is deferred to configuration/0002_prepare_workflows or ensure_defaults.")
            else:
                cursor.execute(
                    f"INSERT INTO workflow_versions (version, status, definition, legacy, note, published_at) "
                    f"VALUES (%s, %s, %s::jsonb, %s, %s, {_NOW}) ON CONFLICT DO NOTHING",
                    [workflow["version"], workflow["status"], dumps(workflow["definition"]), workflow["legacy"], workflow["note"]],
                )
                created.append("workflow")
    return created
