"""Sign-in through the los_session cookie.

The session itself (token hash lookup, idle/absolute limits, last_seen_at touch) is
core.security.sessions.get_session_user(request), which returns the users row as a dict
(with `permissions`, `scope`, `roleLabel` resolved, or they are resolved here) or None.
It is read at most once per request and only when something asks for it (Node reads the
session only when a handler calls requireUser/getSessionUser).
"""

from __future__ import annotations

from rest_framework.authentication import BaseAuthentication

from .roles import with_permissions

_UNSET = object()


def _raw(request):
    return getattr(request, "_request", request)


def session_user(request):
    """The signed-in user (dict) or None, memoised on the request."""
    raw = _raw(request)
    cached = getattr(raw, "_los_user", _UNSET)
    if cached is not _UNSET:
        return cached
    from .security.sessions import get_session_user

    user = get_session_user(raw)
    if user is not None:
        user = with_node_keys(user)
        if "permissions" not in user:
            user = with_permissions(user)
    raw._los_user = user
    return user


def with_node_keys(user: dict) -> dict:
    """The users row with Node's camelCase field names added beside its column names.

    Ported handlers read the signed-in user both ways: column names (`branch_id`) where the
    row is used directly, and Node's names (`branchId`, `approvalMax`) where the same helper
    also takes camelised staff rows. Both must see the same values, or a branch-scoped
    viewer reads as unscoped and approval limits read as absent. Existing keys win.
    """
    from .json import camel_key

    return {**{camel_key(key): value for key, value in user.items()}, **user}


def forget_session_user(request) -> None:
    """After sign-in or sign-out, so the next read sees the new session."""
    raw = _raw(request)
    if hasattr(raw, "_los_user"):
        del raw._los_user


class SessionCookieAuthentication(BaseAuthentication):
    """DRF authentication over `los_session`. Never raises: a missing or expired session is
    simply no user (views refuse with core.rbac.require_user, which gives Node's 401)."""

    def authenticate(self, request):
        user = session_user(request)
        return (user, None) if user else None

    def authenticate_header(self, request):
        # A 401 carries no WWW-Authenticate, as in Node.
        return None
