"""Node's file key-value store copied into Redis at a Linux cut-over (import_local_kv)."""
import io
import json
import time

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core.kv import kv

PREFIX = "kvimport-test"


@pytest.fixture
def clean():
    yield
    for key in kv.client.scan_iter(f"{PREFIX}*"):
        kv.client.delete(key)


def run(*args):
    out = io.StringIO()
    call_command("import_local_kv", *args, stdout=out)
    return out.getvalue()


def test_dry_run_then_copy_keeps_encoding_ttl_and_existing_keys(tmp_path, clean):
    now = int(time.time() * 1000)
    store = {
        f"{PREFIX}:draft:a@b.co": {"value": {"email": "a@b.co", "step": 3}, "expiresAt": now + 3_600_000},
        f"{PREFIX}:count": {"value": 2, "expiresAt": None},
        f"{PREFIX}:text": {"value": "1", "expiresAt": None},
        f"{PREFIX}:gone": {"value": "x", "expiresAt": now - 1},
        f"{PREFIX}:kept": {"value": "from file", "expiresAt": None},
        f"{PREFIX}:bad": "not an entry",
    }
    path = tmp_path / "kv.json"
    path.write_text(json.dumps(store), encoding="utf-8")
    kv.set(f"{PREFIX}:kept", "already in redis")
    report = run(str(path))
    assert "4 live entries (1 expired, 1 unreadable)" in report and "Dry run" in report
    assert kv.get(f"{PREFIX}:draft:a@b.co") is None
    report = run(str(path), "--apply")
    assert "Copied 3; 1 already in Redis and left alone." in report
    assert kv.get(f"{PREFIX}:draft:a@b.co") == {"email": "a@b.co", "step": 3}
    assert kv.client.get(f"{PREFIX}:text") == b'"1"' and kv.get(f"{PREFIX}:count") == 2
    assert 3_500 < kv.client.ttl(f"{PREFIX}:draft:a@b.co") <= 3_600 and kv.client.ttl(f"{PREFIX}:count") == -1
    assert kv.get(f"{PREFIX}:kept") == "already in redis" and kv.get(f"{PREFIX}:gone") is None
    assert "Copied 0; 4 already in Redis" in run(str(path), "--apply")


def test_missing_or_bad_file(tmp_path):
    with pytest.raises(CommandError):
        run(str(tmp_path / "none.json"))
    (tmp_path / "bad.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(CommandError):
        run(str(tmp_path / "bad.json"))
