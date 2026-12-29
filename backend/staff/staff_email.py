"""api/_lib/staffEmail.js: staff can't apply as customers under their work email."""

from __future__ import annotations

from core.http import fail
from core.roles import is_staff_role
from core.security._js import js_string, js_trim

from .db import fetch_one


def refuse_staff_email(email) -> None:
    """Refuses an applicant's email that belongs to a staff account (any status), case-insensitively."""
    if not email:
        return
    user = fetch_one("SELECT role FROM users WHERE lower(email) = %s LIMIT 1", [js_trim(js_string(email)).lower()])
    if user and is_staff_role(user["role"]):
        fail(403, "This email belongs to a staff account. Use a personal email to apply for a loan.", "staff_account")
