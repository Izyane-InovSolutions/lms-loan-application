"""Where the parity tests point. Everything can be overridden from the environment."""

import os
from pathlib import Path

PARITY_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PARITY_DIR.parents[1]

# Which backend is under test: "node" (the reference) or "django".
TARGET = os.environ.get("PARITY_TARGET", "node")
if TARGET not in ("node", "django"):
    raise SystemExit(f"PARITY_TARGET must be node or django, not {TARGET!r}")

# Each slot (stack.sh) is an isolated stack whose ports are offset by 10 × slot.
SLOT = int(os.environ.get("PARITY_SLOT", "0"))
_OFFSET = SLOT * 10
RUN_DIR = PARITY_DIR / ".run" / f"slot-{SLOT}"

NODE_URL = os.environ.get("PARITY_NODE_URL", f"http://127.0.0.1:{53001 + _OFFSET}").rstrip("/")
BASE_URL = {
    "node": NODE_URL,
    "django": os.environ.get("PARITY_DJANGO_URL", f"http://127.0.0.1:{53002 + _OFFSET}").rstrip("/"),
}[TARGET]

# Whether the backend under test has demo access. Both run as production with LOS_DEMO_ENABLED=true
# (node.env): Node then has it, Django never does (fix #19). A stack started with PARITY_ZRA_UAT=1
# runs as a test environment, where Django has it too.
DEMO_ACCESS = TARGET == "node" or os.environ.get("PARITY_ZRA_UAT") == "1"

# "compare" checks every exchange against the recorded snapshot; "record" (re)writes the
# snapshots and is only allowed against Node, the reference.
MODE = os.environ.get("PARITY_MODE", "compare")
if MODE not in ("compare", "record"):
    raise SystemExit(f"PARITY_MODE must be compare or record, not {MODE!r}")
if MODE == "record" and TARGET != "node":
    raise SystemExit("Snapshots are recorded from Node only (PARITY_TARGET=node).")

DATABASE_URL = os.environ.get("PARITY_DATABASE_URL", f"postgresql://los:parity@127.0.0.1:{55432 + _OFFSET}/los_parity")
REDIS_URL = os.environ.get("PARITY_REDIS_URL", f"redis://127.0.0.1:{56379 + _OFFSET}/0")
MAILPIT_URL = os.environ.get("PARITY_MAILPIT_URL", f"http://127.0.0.1:{58025 + _OFFSET}").rstrip("/")
# Stand-ins for outside services (harness/stubs.py). ZRA's address is fixed when the backend
# starts (stack.sh sets ZRA_BASE_URL to <stub>/zra); the others are set through Settings.
STUB_PORT = int(os.environ.get("PARITY_STUB_PORT", str(57001 + _OFFSET)))
STUB_URL = f"http://127.0.0.1:{STUB_PORT}"

# Where the backend under test keeps uploaded files: stack.sh sets LOS_LOCAL_BLOB_DIR to
# .run/slot-N/node/blob for Node and .run/slot-N/django/blob for Django, so this follows TARGET.
# (Django needs no restart hook: it keeps no settings in process memory; see RESTART_PER_FILE.)
BLOB_DIR = Path(os.environ.get("PARITY_BLOB_DIR", str(RUN_DIR / TARGET / "blob")))

# Node keeps some settings in process memory (workflow versions, roles, two-step policy), which a
# database reset doesn't clear. The former per-file restart is retained as a diagnostic
# mode; default per-test isolation also terminates late after-response work. Set
# PARITY_RESTART=0 to skip restarts for a quick local run (not isolation evidence).
RESTART_PER_FILE = TARGET == "node" and os.environ.get("PARITY_RESTART", "1") != "0"
# afterResponse jobs can outlive their HTTP test and write after a baseline reset.
# Restart before restoring each Node test, so no previous process can write into it.
# Django eager tasks finish before responding and need no restart.
RESTART_PER_TEST = RESTART_PER_FILE and os.environ.get("PARITY_RESTART_EACH_TEST", "1") != "0"

CONTRACT_PATH = REPO_ROOT / "backend" / "contract" / "openapi.node.yaml"
SNAPSHOT_DIR = PARITY_DIR / "snapshots"

# Every seeded staff member and customer signs in with this (12+ characters, as required).
PASSWORD = "parity-password-123"
