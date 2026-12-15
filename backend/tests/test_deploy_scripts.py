"""The deployment scripts' health checks must stop the run when they fail.

Under ``set -e`` a failing command on the left of ``&&`` does not stop a bash script:
``curl -fsS …/healthz && echo`` carries on, and the install reports success with Django down.
"""
import re
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
CHECK = re.compile(r"^\s*(curl\s+-f\S*|nginx\s+-t)\b[^#|;]*&&")


def test_a_failing_check_is_never_on_the_left_of_and():
    scripts = sorted(DEPLOY.glob("*/*.sh"))
    assert scripts
    found = [f"{path.relative_to(DEPLOY)}:{number}: {line.strip()}"
             for path in scripts for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
             if CHECK.search(line)]
    assert found == []
