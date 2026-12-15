"""Record the golden fixtures from the real Node reference. Node only: never from Django.

Run from the repository root (Node on PATH, no .env files involved)::

    backend/.venv/bin/python backend/tests/golden/record.py test_policy_rules    # some modules

Live cases run Node code that still exists (``frontend/src/config``, ``frontend/src/utils``) and are
recorded afresh. Frozen cases (their Node code was retired) are carried forward unchanged from the
committed fixture, with their original provenance. A module that would lose a recorded case is not written.

It runs the golden test modules under pytest with ``LOS_GOLDEN_RECORD=1``. In that mode every
``golden.expectations`` call runs the test's own Node code path with the test's own input and
appends Node's output (the subprocess's stdout, or what the stand-in server saw Node send) to a
capture file. Nothing Django returns is written. The captures become
``backend/tests/golden/fixtures/<module>.json`` with their provenance.

Tests that need a database are deselected (``-m "not django_db"``): none of them asks Node.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
ROOT = HERE.parents[2]
FIXTURES = HERE / "fixtures"
FORMAT = 1
REFERENCE_PATHS = ["frontend/src/config", "frontend/src/utils"]

MODULES = [
    "test_ai_cloud_ocr", "test_ai_content", "test_ai_providers", "test_application_helpers",
    "test_batch_one", "test_blob_storage", "test_case_visibility", "test_catalogue_validators",
    "test_connection_validators", "test_crb_compat", "test_crb_soap", "test_db_schema", "test_demo_wipe",
    "test_draft_helpers", "test_fact_context", "test_generated_documents", "test_legacy_workflow", "test_lms_payload",
    "test_lms_read_transport", "test_pdf_compat", "test_policy_rules", "test_privacy_partners",
    "test_report_periods", "test_security_compat", "test_submission_services", "test_template_helpers",
    "test_workflow_definition", "test_zra_client",
]

# Adjustments the tests already make to Node's output, which the fixture keeps unadjusted.
# Ledger numbers: backend/docs/coverage/README.md ("Keep or fix" and the 4 December decisions).
PARITY_EXCEPTIONS = {
    "test_security_compat": [
        {"ledger": "#10", "test": "test_password_verify_edge_cases",
         "applies": "A malformed stored password hash never verifies in Django; Node decodes it leniently and may accept it. "
                    "Applied to tests/vectors/vectors.json, not to the cases of this fixture."},
    ],
    "test_batch_one": [
        {"ledger": "#11", "test": "test_json_upload_is_rejected_without_waiting_for_multipart",
         "applies": "Django-only assertion (fixed marker); no recorded case is adjusted."},
        {"ledger": "#13", "test": "test_branding_trims_colour_before_saving",
         "applies": "Django-only assertion (fixed marker); no recorded case is adjusted."},
    ],
    "test_privacy_partners": [
        {"ledger": None, "test": "test_js_date_matches_node",
         "applies": "Not a ledger item: a test adjustment. For '2020-01-01T10:00:00z' and '-000000-01-01' Django refuses (None) "
                    "where V8's legacy parser guesses; Node results outside years 1-9999 are skipped and the clamp checked instead."},
    ],
    "test_pdf_compat": [
        {"ledger": None, "test": "test_form_field_styles_and_limits_match_node[combed]",
         "applies": "Not a ledger item: a test adjustment. Combed cells are grouped into text objects differently, so only "
                    "their baselines and font sizes are compared, not the grouping."},
    ],
}


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()


def provenance(node: str, argv: list[str]) -> dict:
    return {
        "source": "node",
        "nodeReferenceCommit": git("log", "-1", "--format=%H", "--", *REFERENCE_PATHS),
        "nodeReferencePaths": REFERENCE_PATHS,
        "nodeReferenceUncommittedChanges": bool(git("status", "--porcelain", "--", *REFERENCE_PATHS)),
        "nodeVersion": subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout.strip(),
        "recordedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "recorder": " ".join(["python", "backend/tests/golden/record.py", *argv]),
    }


def write_fixture(module: str, cases: list[dict], meta: dict) -> None:
    head = {"format": FORMAT, "module": module, "provenance": meta, "parityExceptions": PARITY_EXCEPTIONS.get(module, []),
            "caseCount": len(cases)}
    text = json.dumps(head, indent=2)[:-2] + ',\n  "cases": [\n' + ",\n".join("    " + json.dumps(case, separators=(",", ":")) for case in cases) + "\n  ]\n}\n"
    json.loads(text)
    (FIXTURES / f"{module}.json").write_text(text, encoding="utf-8", newline="\n")


def dropped_cases(module: str, cases: list[dict]) -> list[str]:
    """Ids in the committed fixture that this recording did not capture or carry forward: cases
    removed from the tests."""
    path = FIXTURES / f"{module}.json"
    if not path.exists():
        return []
    captured = {case["id"] for case in cases}
    return [case["id"] for case in json.loads(path.read_text(encoding="utf-8"))["cases"] if case["id"] not in captured]


def carry_frozen(module: str, captured: list[dict]) -> list[dict]:
    """The recording's cases, with each frozen case's marker replaced by the committed case,
    unchanged. A frozen case keeps the provenance it was recorded with (``frozenFrom``), since the
    fixture's own provenance describes the new recording."""
    path = FIXTURES / f"{module}.json"
    committed = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"cases": [], "provenance": {}}
    by_id = {case["id"]: case for case in committed["cases"]}
    cases = []
    for case in captured:
        if not case.get("frozen"):
            cases.append(case)
            continue
        if case["id"] not in by_id:
            raise ValueError(f"frozen case {case['id']!r} is not in fixtures/{module}.json: it can only come from a Node recording")
        kept = dict(by_id[case["id"]])
        kept.setdefault("frozenFrom", committed["provenance"])
        cases.append(kept)
    return cases


def main(argv: list[str]) -> int:
    if os.environ.get("LOS_GOLDEN_OFFLINE") == "1":
        print("LOS_GOLDEN_OFFLINE=1: fixtures can only be recorded from Node", file=sys.stderr)
        return 2
    node = shutil.which("node")
    if not node:
        print("Node is not on PATH: fixtures can only be recorded from Node", file=sys.stderr)
        return 2
    modules = argv or MODULES
    unknown = sorted(set(modules) - set(MODULES))
    if unknown:
        print(f"Unknown golden modules: {', '.join(unknown)}", file=sys.stderr)
        return 2
    meta = provenance(node, argv)
    with tempfile.TemporaryDirectory() as capture:
        environment = {**os.environ, "LOS_GOLDEN_RECORD": "1", "LOS_GOLDEN_CAPTURE_DIR": capture}
        environment.pop("LOS_GOLDEN_OFFLINE", None)
        command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-m", "not django_db", *[f"tests/{name}.py" for name in modules]]
        print("recording:", " ".join(command[1:]), flush=True)
        status = subprocess.run(command, cwd=BACKEND, env=environment).returncode
        written = {}
        for module in modules:
            path = Path(capture) / f"{module}.jsonl"
            if not path.exists():
                print(f"{module}: no Node case was captured", file=sys.stderr)
                status = status or 1
                continue
            cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
            try:
                cases = carry_frozen(module, cases)
            except ValueError as error:
                print(f"{module}: {error}; nothing written", file=sys.stderr)
                status = status or 1
                continue
            ids = [case["id"] for case in cases]
            duplicates = sorted({case for case in ids if ids.count(case) > 1})
            if duplicates:
                print(f"{module}: duplicate case ids {duplicates}; nothing written", file=sys.stderr)
                status = status or 1
                continue
            dropped = dropped_cases(module, cases)
            if dropped:
                print(f"{module}: would drop recorded cases {dropped} (removed from the tests?); nothing written", file=sys.stderr)
                status = status or 1
                continue
            write_fixture(module, cases, meta)
            written[module] = len(cases)
    for module, count in written.items():
        print(f"wrote fixtures/{module}.json: {count} cases")
    print(f"Node reference {meta['nodeReferenceCommit']} ({meta['nodeVersion']})")
    if status:
        print("Some golden tests failed or captured nothing while recording; review before keeping these fixtures.", file=sys.stderr)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
