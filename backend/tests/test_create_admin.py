"""manage.py create_admin: Node's scripts/create-admin.js."""
import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from core.security.passwords import verify_password
from staff.db import fetch_one


def run(monkeypatch, password, *args):
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
    out = io.StringIO()
    call_command("create_admin", *args, "--password-stdin", stdout=out)
    return out.getvalue()


@pytest.mark.django_db(transaction=True)
def test_creates_then_reactivates_with_node_hash(monkeypatch):
    assert "Administrator boss@parity.test is ready" in run(monkeypatch, "correct horse battery", " Boss@Parity.test ", "Bo", "Ss")
    row = fetch_one("SELECT name, role, status, password_hash FROM users WHERE email='boss@parity.test'")
    assert (row["name"], row["role"], row["status"]) == ("Bo Ss", "admin", "active")
    assert verify_password("correct horse battery", row["password_hash"])
    from staff.db import execute
    execute("UPDATE users SET role='loan_officer', status='disabled' WHERE email='boss@parity.test'")
    run(monkeypatch, "another long password", "boss@parity.test")
    row = fetch_one("SELECT name, role, status, password_hash FROM users WHERE email='boss@parity.test'")
    assert (row["name"], row["role"], row["status"]) == ("Bo Ss", "admin", "active") and verify_password("another long password", row["password_hash"])


@pytest.mark.django_db(transaction=True)
def test_refuses_bad_email_and_short_password(monkeypatch):
    with pytest.raises(CommandError):
        run(monkeypatch, "correct horse battery", "not-an-email")
    with pytest.raises(CommandError, match="12"):
        run(monkeypatch, "short", "x@parity.test")
    assert fetch_one("SELECT 1 FROM users WHERE email='x@parity.test'") is None
