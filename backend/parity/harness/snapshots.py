"""Recording Node's answers, and comparing the backend under test with them."""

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
    if config.MODE == "record":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_dump(exchanges), encoding="utf-8")
        return
    if not path.exists():
        pytest.fail(f"No snapshot at {path}. Record it from Node: PARITY_TARGET=node PARITY_MODE=record pytest …")
    expected = path.read_text(encoding="utf-8")
    fixed = node.get_closest_marker("fixed")
    if config.TARGET == "django" and fixed and fixed.kwargs.get("additive_standalone"):
        from .additive_ai import checked
        exchanges = checked(json.loads(expected), exchanges)
    actual = _dump(exchanges)
    if expected != actual:
        diff = difflib.unified_diff(expected.splitlines(), actual.splitlines(), "node (snapshot)", config.TARGET, lineterm="")
        lines = list(diff)
        more = f"\n… {len(lines) - 200} more lines" if len(lines) > 200 else ""
        pytest.fail(f"{config.TARGET} differs from the Node snapshot {path.name}:\n" + "\n".join(lines[:200]) + more, pytrace=False)
