"""Sign-in sessions, the token side: a port of ``api/_lib/auth/sessions.js`` (and ``parseCookies``
from ``api/_lib/http.js``).

Sessions are shared with Node during the cut-over, so everything matches it:

* the token is 32 random bytes, base64url (43 characters); only ``sha256hex(token)`` is stored,
  as ``sessions.id``;
* the cookie is ``los_session=<token>; Path=/; HttpOnly; SameSite=Lax; Max-Age=43200[; Secure]``
  (no Domain, no Expires); logout sends ``los_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0[; Secure]``;
* ``Secure`` follows ``SESSION_COOKIE_SECURE`` (``true``/``false``; any other non-empty value is an
  error raised when a cookie is built); unset means "in production";
* lifetime 12 h from sign-in, never slid; idle limit 4 h for staff, 1 h for customers;
  ``last_seen_at`` is refreshed at most every 5 minutes; an expired or idle session, or one whose
  user is not ``active``, is deleted when presented and the request is anonymous;
* no rotation: each sign-in adds a row and leaves the others alone.

Times are compared at millisecond precision, as Node's ``Date`` sees them, and written truncated
to milliseconds. Plain SQL through ``django.db.connections[using]``, independent of the ORM models.

Public API (``request`` is a Django ``HttpRequest`` or DRF ``Request``)::

    get_session_user(request, *, using="default") -> dict | None
    create_session(request, user, *, using="default") -> NewSession(token, cookie, max_age)
    destroy_session(request, *, using="default") -> str            # the clearing Set-Cookie value
    destroy_user_sessions(user_id, *, using="default") -> int
    purge_expired_sessions(*, using="default") -> int
    session_cookie(token, max_age) -> str
    clear_cookie() -> str
    parse_cookies(header) -> dict                                   # raises UriError like Node
    session_token(request) -> str | None
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from ._js import decode_uri_component, from_epoch_ms, js_string, js_trim, now_ms, to_epoch_ms
from .client_ip import client_ip, header
from .tokens import hash_token, new_token

__all__ = [
    "SESSION_COOKIE",
    "NewSession",
    "SessionCookieConfigError",
    "clear_cookie",
    "create_session",
    "destroy_session",
    "destroy_user_sessions",
    "get_session_user",
    "is_secure_context",
    "is_staff_role",
    "limits_for",
    "parse_cookies",
    "purge_expired_sessions",
    "session_cookie",
    "session_token",
]

SESSION_COOKIE = "los_session"
HOUR_MS = 60 * 60 * 1000
LIMITS = {
    "staff": {"idle_ms": 4 * HOUR_MS, "absolute_ms": 12 * HOUR_MS},
    "customer": {"idle_ms": 1 * HOUR_MS, "absolute_ms": 12 * HOUR_MS},
}
TOUCH_INTERVAL_MS = 5 * 60 * 1000
USER_AGENT_MAX = 300
_JSON_OIDS = (114, 3802)  # json, jsonb: Django's psycopg backend hands these to raw cursors as text


class SessionCookieConfigError(RuntimeError):
    """``SESSION_COOKIE_SECURE`` is neither ``true`` nor ``false`` (Node throws the same message)."""


@dataclass(frozen=True)
class NewSession:
    """What :func:`create_session` made: send ``cookie`` as the response's ``Set-Cookie`` header."""

    token: str
    cookie: str
    max_age: int


def is_staff_role(role: Any) -> bool:
    """``src/config/roles.js`` ``isStaffRole``: any non-empty string other than ``customer``."""
    return isinstance(role, str) and len(role) > 0 and role != "customer"


def limits_for(role: Any) -> dict:
    return LIMITS["staff"] if is_staff_role(role) else LIMITS["customer"]


# ---- cookies -----------------------------------------------------------------------------------


def is_secure_context() -> bool:
    """Whether cookies get ``Secure``: ``SESSION_COOKIE_SECURE`` if set, else production."""
    from django.conf import settings

    configured = js_trim(str(getattr(settings, "SESSION_COOKIE_SECURE_SETTING", "") or "")).lower()
    if configured == "true":
        return True
    if configured == "false":
        return False
    if configured:
        raise SessionCookieConfigError('SESSION_COOKIE_SECURE must be "true" or "false".')
    return bool(getattr(settings, "IS_PRODUCTION", False))


def session_cookie(token: str, max_age: int) -> str:
    """The exact ``Set-Cookie`` value Node sends (attribute order included)."""
    parts = [f"{SESSION_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={max_age}"]
    if is_secure_context():
        parts.append("Secure")
    return "; ".join(parts)


def clear_cookie() -> str:
    """``los_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0[; Secure]``."""
    return session_cookie("", 0)


def parse_cookies(cookie_header: str | None) -> dict[str, str]:
    """Node's ``parseCookies``: split on ``;``, trim, split at the first ``=``, value
    ``decodeURIComponent``-ed; a later duplicate wins. A malformed ``%`` escape in *any*
    cookie raises :class:`core.security._js.UriError`, as Node throws (a 500 there).
    """
    result: dict[str, str] = {}
    for part in (cookie_header or "").split(";"):
        part = js_trim(part)
        if not part:
            continue
        index = part.find("=")
        if index == -1:
            result[part] = ""
        else:
            result[part[:index]] = decode_uri_component(part[index + 1 :])
    return result


def session_token(request: Any) -> str | None:
    """The ``los_session`` cookie of the request, or None (an empty value is None too)."""
    token = parse_cookies(header(request, "cookie")).get(SESSION_COOKIE)
    return token or None


# ---- rows ----------------------------------------------------------------------------------------


def _connection(using: str):
    from django.db import connections

    return connections[using]


def _attr(user: Any, name: str) -> Any:
    return user.get(name) if isinstance(user, dict) else getattr(user, name, None)


def _js_slice(text: str, limit: int) -> str:
    """``text.slice(0, limit)`` in UTF-16 units. A pair split in half leaves a lone surrogate,
    which node-postgres sends as U+FFFD; the same is stored here."""
    units = text.encode("utf-16-le", errors="surrogatepass")
    if len(units) <= limit * 2:
        return text
    cut = units[: limit * 2].decode("utf-16-le", errors="surrogatepass")
    if cut and "\ud800" <= cut[-1] <= "\udbff":
        cut = cut[:-1] + "�"
    return cut


def _row_dict(cursor, row) -> dict:
    out = {}
    for column, value in zip(cursor.description, row):
        if isinstance(value, uuid.UUID):
            value = str(value)
        elif isinstance(value, str) and getattr(column, "type_code", None) in _JSON_OIDS:
            value = json.loads(value)
        out[column.name] = value
    return out


def create_session(request: Any, user: Any, *, using: str = "default") -> NewSession:
    """Signs ``user`` in: inserts the session row and stamps ``users.last_login_at``.

    ``user`` is a dict of ``users`` columns (or an object) with at least ``id`` and ``role``.
    Returns the token and the ``Set-Cookie`` value (``Max-Age=43200``) for the response.
    """
    token = new_token()
    absolute_ms = limits_for(_attr(user, "role"))["absolute_ms"]
    user_id = js_string(_attr(user, "id"))
    user_agent = _js_slice(header(request, "user-agent"), USER_AGENT_MAX)
    with _connection(using).cursor() as cursor:
        cursor.execute(
            "INSERT INTO sessions (id, user_id, expires_at, ip, user_agent) VALUES (%s, %s, %s, %s, %s)",
            [hash_token(token), user_id, from_epoch_ms(now_ms() + absolute_ms), client_ip(request), user_agent],
        )
        cursor.execute("UPDATE users SET last_login_at = %s WHERE id = %s", [from_epoch_ms(now_ms()), user_id])
    max_age = absolute_ms // 1000
    return NewSession(token=token, cookie=session_cookie(token, max_age), max_age=max_age)


def get_session_user(request: Any, *, using: str = "default") -> dict | None:
    """The signed-in user (a dict of every ``users`` column, uuids as strings, jsonb parsed), or None.

    Expired (12 h), idle (4 h staff / 1 h customer) and non-``active``-user sessions are deleted
    as they are found. ``last_seen_at`` is refreshed when more than 5 minutes old. Role
    permissions (Node's ``withPermissions``) are not resolved here. A malformed cookie header
    raises ``UriError`` (Node answers 500).
    """
    from django.conf import settings

    token = session_token(request)
    if not token:
        return None
    session_id = hash_token(token)
    with _connection(using).cursor() as cursor:
        cursor.execute(
            "SELECT s.expires_at AS __session_expires_at, s.last_seen_at AS __session_last_seen_at, u.* "
            "FROM sessions s INNER JOIN users u ON u.id = s.user_id WHERE s.id = %s LIMIT 1",
            [session_id],
        )
        row = cursor.fetchone()
        if row is None:
            return None
        record = _row_dict(cursor, row)
        expires_at = to_epoch_ms(record.pop("__session_expires_at"))
        last_seen = to_epoch_ms(record.pop("__session_last_seen_at"))
        now = now_ms()
        idle_ms = limits_for(record.get("role"))["idle_ms"]
        expired = expires_at <= now or last_seen + idle_ms <= now
        # Fix #19: a sample user is never signed in in production, not even by a session Node made.
        demo = settings.IS_PRODUCTION and record.get("is_demo")
        if expired or demo or record.get("status") != "active":
            cursor.execute("DELETE FROM sessions WHERE id = %s", [session_id])
            return None
        if now - last_seen > TOUCH_INTERVAL_MS:
            cursor.execute("UPDATE sessions SET last_seen_at = %s WHERE id = %s", [from_epoch_ms(now), session_id])
    return record


def destroy_session(request: Any, *, using: str = "default") -> str:
    """Signs this browser out: deletes its row (if any) and returns the clearing ``Set-Cookie`` value."""
    token = session_token(request)
    if token:
        with _connection(using).cursor() as cursor:
            cursor.execute("DELETE FROM sessions WHERE id = %s", [hash_token(token)])
    return clear_cookie()


def destroy_user_sessions(user_id: Any, *, using: str = "default") -> int:
    """Signs a user out everywhere (password set, disable, role change). Returns rows deleted."""
    with _connection(using).cursor() as cursor:
        cursor.execute("DELETE FROM sessions WHERE user_id = %s", [js_string(user_id)])
        return cursor.rowcount


def purge_expired_sessions(*, using: str = "default") -> int:
    """Daily housekeeping: rows past ``expires_at`` or idle past the staff limit (4 h)."""
    now = now_ms()
    with _connection(using).cursor() as cursor:
        cursor.execute(
            "DELETE FROM sessions WHERE expires_at < %s OR last_seen_at < %s",
            [from_epoch_ms(now), from_epoch_ms(now - LIMITS["staff"]["idle_ms"])],
        )
        return cursor.rowcount
