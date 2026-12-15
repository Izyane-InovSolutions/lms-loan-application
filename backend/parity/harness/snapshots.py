"""Comparing Django's answers with the snapshots recorded from the Node backend (the reference,
now retired). The snapshots are evidence: they are compared, never rewritten."""

import difflib
import hashlib
import json
import re
from pathlib import Path

import pytest

from . import config


# Windows (and git on Windows) refuse paths over 260 characters, and parametrised test names can
# be very long, so long names are cut and made unique with a hash of the full name.
MAX_NAME = 100


def file_name(test_name: str) -> str:
    name = re.sub(r"[^\w.-]+", "_", test_name)
    if len(name) > MAX_NAME:
        name = f"{name[:80]}_{hashlib.sha1(name.encode()).hexdigest()[:10]}"
    return f"{name}.json"


def path_for(node) -> Path:
    return config.SNAPSHOT_DIR / Path(node.fspath).stem / file_name(node.name)


def _dump(exchanges) -> str:
    return json.dumps(exchanges, indent=2, ensure_ascii=False) + "\n"


def check(node, exchanges) -> None:
    path = path_for(node)
    if not path.exists():
        pytest.fail(f"No snapshot at {path}. Snapshots came from the retired Node backend; a test without one "
                    "must assert its answers itself (see backend/parity/README.md).")
    expected = path.read_text(encoding="utf-8")
    fixed = node.get_closest_marker("fixed")
    if fixed and fixed.kwargs.get("additive_standalone"):
        from .additive_ai import checked
        exchanges = checked(json.loads(expected), exchanges)
    actual = _dump(exchanges)
    if expected != actual:
        diff = difflib.unified_diff(expected.splitlines(), actual.splitlines(), "node (snapshot)", "django", lineterm="")
        lines = list(diff)
        more = f"\n… {len(lines) - 200} more lines" if len(lines) > 200 else ""
        pytest.fail(f"django differs from the Node snapshot {path.name}:\n" + "\n".join(lines[:200]) + more, pytrace=False)
