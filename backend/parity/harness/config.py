"""Where the parity tests point. Everything can be overridden from the environment."""

import os
from pathlib import Path

PARITY_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = PARITY_DIR.parents[1]

# Each slot (stack.sh) is an isolated stack whose ports are offset by 10 × slot.
SLOT = int(os.environ.get("PARITY_SLOT", "0"))
_OFFSET = SLOT * 10
RUN_DIR = PARITY_DIR / ".run" / f"slot-{SLOT}"

# The Django backend under test. Every exchange is compared with the snapshot recorded from the
# Node backend (the reference, now retired), so snapshots are compared and never recorded.
BASE_URL = os.environ.get("PARITY_DJANGO_URL", f"http://127.0.0.1:{53002 + _OFFSET}").rstrip("/")

# Whether the backend under test has demo access. stack.env runs it as production with
# LOS_DEMO_ENABLED=true, the settings Node's snapshots were recorded with, and Django never has demo
# access in production (fix #19). A stack started with PARITY_ZRA_UAT=1 runs as a test environment,
# where it has.
DEMO_ACCESS = os.environ.get("PARITY_ZRA_UAT") == "1"

DATABASE_URL = os.environ.get("PARITY_DATABASE_URL", f"postgresql://los:parity@127.0.0.1:{55432 + _OFFSET}/los_parity")
REDIS_URL = os.environ.get("PARITY_REDIS_URL", f"redis://127.0.0.1:{56379 + _OFFSET}/0")
MAILPIT_URL = os.environ.get("PARITY_MAILPIT_URL", f"http://127.0.0.1:{58025 + _OFFSET}").rstrip("/")
# Stand-ins for outside services (harness/stubs.py). ZRA's address is fixed when the backend
# starts (stack.sh sets ZRA_BASE_URL to the stub); the others are set through Settings.
STUB_PORT = int(os.environ.get("PARITY_STUB_PORT", str(57001 + _OFFSET)))
STUB_URL = f"http://127.0.0.1:{STUB_PORT}"

# Where Django keeps uploaded files: stack.sh sets LOS_LOCAL_BLOB_DIR to .run/slot-N/django/blob.
BLOB_DIR = Path(os.environ.get("PARITY_BLOB_DIR", str(RUN_DIR / "django" / "blob")))

CONTRACT_PATH = REPO_ROOT / "backend" / "contract" / "openapi.node.yaml"
SNAPSHOT_DIR = PARITY_DIR / "snapshots"

# Every seeded staff member and customer signs in with this (12+ characters, as required).
PASSWORD = "parity-password-123"
