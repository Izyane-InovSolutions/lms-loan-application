"""Recorded Node golden fixtures, so the cross-runtime tests keep working once Node is retired.

A golden test hands each Node comparison to :func:`expectations`::

    for source, _, expected in golden.expectations(MODULE, "case-id", payload, lambda: node(script, payload)):
        assert django_result == expected, source

and gets back what Django must equal:

* ``fixture``: Node's output as recorded in ``fixtures/<module>.json`` (always, unless recording).
  The test's current input must still equal the recorded input, so the fixture is never applied
  to different cases.
* ``live node``: Node's output now, whenever Node is available and ``LOS_GOLDEN_OFFLINE`` is not
  ``1``. Live output must also equal the fixture (``drift``), so a stale fixture is caught.

Only ``record.py`` sets ``LOS_GOLDEN_RECORD=1``. Then ``run_node`` is called, its result (Node's
output, never Django's) is captured for the fixture, and it is the only expectation returned. A
frozen case (``run_node=None``) captures only a marker, so the recorder carries its committed case
forward unchanged, and is still checked against its fixture.
"""
from __future__ import annotations

import functools
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, NamedTuple

import pytest

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
ROOT = HERE.parents[2]

OFFLINE_FLAG = "LOS_GOLDEN_OFFLINE"
RECORD_FLAG = "LOS_GOLDEN_RECORD"
CAPTURE_DIR = "LOS_GOLDEN_CAPTURE_DIR"
FORMAT = 1


class Expectation(NamedTuple):
    source: str
    input: Any
    expected: Any


def recording() -> bool:
    return os.environ.get(RECORD_FLAG) == "1"


def offline() -> bool:
    return os.environ.get(OFFLINE_FLAG) == "1"


def node_executable() -> str | None:
    """The Node binary for live comparisons, or None in offline mode or when it is absent."""
    if offline():
        if recording():
            raise RuntimeError(f"{RECORD_FLAG}=1 with {OFFLINE_FLAG}=1: fixtures can only be recorded from Node")
        return None
    executable = shutil.which("node")
    if recording() and not executable:
        raise RuntimeError("Recording golden fixtures needs Node on PATH")
    return executable


def live() -> bool:
    return node_executable() is not None


def require_node(reason: str) -> str:
    """For checks that only exist while Node does (no fixture can stand in for them)."""
    executable = node_executable()
    if not executable:
        pytest.skip(f"{reason} (Node unavailable or {OFFLINE_FLAG}=1)")
    return executable


def canonical(value: Any) -> Any:
    """The JSON form of a value: what Node received on stdin or printed on stdout."""
    return json.loads(json.dumps(value))


def digest(value: Any) -> dict:
    text = json.dumps(canonical(value), sort_keys=True, separators=(",", ":"))
    return {"sha256": hashlib.sha256(text.encode()).hexdigest(), "length": len(text)}


def _substitute(value: Any, replacements: dict[str, str]) -> Any:
    if not replacements:
        return value
    text = json.dumps(value)
    for old, new in replacements.items():
        text = text.replace(json.dumps(old)[1:-1], json.dumps(new)[1:-1])
    return json.loads(text)


@functools.lru_cache(maxsize=None)
def _fixture(module: str) -> dict:
    path = FIXTURES / f"{module}.json"
    if not path.exists():
        pytest.fail(f"No golden fixture {path.relative_to(ROOT)}: record it from Node (backend/tests/golden/README.md)")
    data = json.loads(path.read_text(encoding="utf-8"))
    provenance = data.get("provenance") or {}
    assert data.get("format") == FORMAT and data.get("module") == module, f"{path.name}: unexpected fixture format"
    assert provenance.get("source") == "node" and provenance.get("nodeReferenceCommit") and provenance.get("nodeVersion"), \
        f"{path.name}: fixture has no Node provenance; fixtures may only be recorded from Node"
    cases = {}
    for case in data["cases"]:
        frozen_from = case.get("frozenFrom")
        assert frozen_from is None or (frozen_from.get("source") == "node" and frozen_from.get("nodeReferenceCommit")), \
            f"{path.name}: case {case['id']} has no Node provenance"
        assert case["id"] not in cases, f"{path.name}: duplicate case {case['id']}"
        cases[case["id"]] = case
    return cases


def _capture(module: str, line: dict) -> None:
    directory = os.environ.get(CAPTURE_DIR)
    if not directory:
        raise RuntimeError(f"{RECORD_FLAG}=1 needs {CAPTURE_DIR}; run backend/tests/golden/record.py")
    with open(Path(directory) / f"{module}.jsonl", "a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def expectations(module: str, case: str, payload: Any, run_node: Callable[[], Any] | None, *, drift: bool | Callable[[Any], Any] = True,
                 input_digest: bool = False, generated: bool = False, substitutions: dict[str, str] | None = None,
                 stored: Callable[[Any], Any] | None = None) -> list[Expectation]:
    """What Django's result for this case must equal: the recorded fixture, then live Node.

    payload       the exact input given to Node (recorded, and checked against the fixture).
    run_node      runs the Node code path and returns its JSON output; only called with live Node.
                  None: the case is frozen (its Node code was retired), so only the fixture counts.
    drift         True: live Node must equal the fixture exactly; a function: equal after it (for
                  outputs Node itself varies, such as PDF timestamps); False: no direct check.
    input_digest  record a SHA-256 of the input instead of the input (bulky inputs the test
                  rebuilds from repository files).
    generated     the input is generated afresh on every run (random bytes): the fixture half
                  uses the recorded input, returned as ``Expectation.input``.
    substitutions {value that varies per run: placeholder} applied to input and output (ports).
    stored        how Node's output is kept in the fixture when parts of it are too bulky to keep
                  whole (digests via :func:`digest`); the test must compare those parts the same way.
    """
    substitutions = substitutions or {}
    current = canonical(payload)
    stored_input = digest(current) if input_digest else current
    if recording() and run_node is None:
        # Frozen: Node was retired, so nothing is captured. The marker tells record.py to carry the
        # committed case forward unchanged, and the fixture half below still checks Django.
        _capture(module, {"id": case, "frozen": True})
    elif recording():
        output = canonical(run_node())
        reverse = {value: token for token, value in substitutions.items()}
        extra = {"inputDigest": True} if input_digest else {"generatedInput": True} if generated else {}
        if stored:
            extra["outputDigests"] = True
        kept = canonical(stored(output)) if stored else output
        _capture(module, {"id": case, "input": _substitute(stored_input, reverse), "output": _substitute(kept, reverse), **extra})
        return [Expectation("node (recording)", current, output)]
    recorded = _fixture(module).get(case)
    if recorded is None:
        pytest.fail(f"Case {case!r} is not in fixtures/{module}.json: re-record from Node (backend/tests/golden/README.md)")
    recorded_input = _substitute(recorded["input"], substitutions)
    recorded_output = _substitute(recorded["output"], substitutions)
    if generated:
        fixture_input = recorded_input
    else:
        assert recorded_input == stored_input, f"{module}:{case}: the test input differs from the recorded one; re-record from Node"
        fixture_input = current
    found = [Expectation(f"fixture {module}:{case}", fixture_input, recorded_output)]
    if run_node is not None and live():
        output = canonical(run_node())
        kept = canonical(stored(output)) if stored else output
        if drift is True:
            assert kept == recorded_output, f"{module}:{case}: live Node differs from the recorded fixture; re-record from Node"
        elif callable(drift):
            assert drift(kept) == drift(recorded_output), f"{module}:{case}: live Node differs from the recorded fixture; re-record from Node"
        found.append(Expectation("live node", current, output))
    return found


def exporter_outputs(script: str, timeout: int = 120) -> dict[str, str]:
    """Runs a backend exporter (``node <script>`` without ``--check``) with its writes captured.

    Returns ``{path from the repository root: text}``: the files the exporter would write. Nothing
    on disk changes.
    """
    executable = node_executable()
    with tempfile.TemporaryDirectory() as directory:
        target = Path(directory) / "writes.json"
        from tests.node_env import offline_env
        result = subprocess.run([executable, "--import", "./backend/tests/golden/capture-writes.mjs", script], cwd=ROOT,
                                env={**offline_env(), "GOLDEN_WRITES": str(target)}, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        assert result.returncode == 0, result.stdout + result.stderr
        captured = json.loads(target.read_text(encoding="utf-8"))
    assert captured, f"{script} wrote nothing"
    return {name: text.replace("\r\n", "\n") for name, text in sorted(captured.items())}


def committed(relative: str) -> str:
    """A checked-in generated file as the exporters' ``--check`` reads it (CRLF folded to LF)."""
    return (ROOT / relative).read_text(encoding="utf-8").replace("\r\n", "\n")


def check_exporter(module: str, case: str, script: str, timeout: int = 120, *, frozen: bool = False) -> None:
    """The checked-in files an exporter generates equal what Node's exporter writes.

    Fixture half: the files equal the recorded exporter output. Live half (Node available): the
    exporter's own ``--check`` still passes. ``frozen``: the exporter was retired with Node, so
    only the fixture half runs.
    """
    run_node = None if frozen else lambda: exporter_outputs(script, timeout)
    for source, _, files in expectations(module, case, {"script": script}, run_node):
        for name, text in files.items():
            hint = "the exporter was retired with Node" if frozen else f"regenerate it with node {script}"
            assert committed(name) == text, f"{name} differs from {source}; {hint}"
    executable = None if frozen else node_executable()
    if executable:
        from tests.node_env import offline_env
        result = subprocess.run([executable, script, "--check"], cwd=ROOT, env=offline_env(), capture_output=True, text=True, timeout=timeout)
        assert result.returncode == 0, result.stdout + result.stderr
