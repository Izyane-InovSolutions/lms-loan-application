"""Access checks (api/_lib/rbac.js), with Node's exact messages and codes.

    user = require_user(request)                              anyone signed in
    user = require_user(request, staff=True)                  staff only
    user = require_user(request, roles=["customer"])          one of these roles
    user = require_user(request, permission="audit.view")     a role that grants it
    user = require_user(request, any_permission=[...])        at least one of them
    user = staff_with(request, "drafts.view")                 the staff member, or None

Staff whose role must use two-step sign-in (Settings → Security) and have not set it up are
refused everything except setting it up (`allow_two_factor_setup=True`).
"""

from __future__ import annotations

from .auth import session_user
from .http import fail
from .roles import is_staff_role

FORBIDDEN = "Your role does not have access to this."


def needs_two_factor_setup(user) -> bool:
    """The two-step policy (api/_lib/auth/twoFactor.js), from the security package."""
    try:
        from .security.two_factor import needs_two_factor_setup as check
    except ImportError:
        from .security.totp import needs_two_factor_setup as check
    return bool(check(user))


def can(user, permission) -> bool:
    return bool(user and permission in (user.get("permissions") or []))


def require_permission(user, permission, message=FORBIDDEN) -> None:
    if not can(user, permission):
        fail(403, message, "forbidden")


def require_user(request, *, staff=False, roles=None, permission=None, any_permission=None, allow_two_factor_setup=False):
    user = session_user(request)
    if not user:
        fail(401, "Please sign in to continue.", "unauthenticated")
    if not allow_two_factor_setup and is_staff_role(user.get("role")) and needs_two_factor_setup(user):
        fail(403, "Set up two-step sign-in to continue.", "two_factor_setup_required")
    if staff and not is_staff_role(user.get("role")):
        fail(403, "This area is for staff.", "forbidden")
    if roles and user.get("role") not in roles:
        fail(403, FORBIDDEN, "forbidden")
    if permission:
        require_permission(user, permission)
    if any_permission and not any(can(user, key) for key in any_permission):
        fail(403, FORBIDDEN, "forbidden")
    return user


def staff_with(request, permission):
    """The signed-in staff member if they hold `permission` and are cleared to act, else None."""
    try:
        user = session_user(request)
    except Exception:  # noqa: BLE001 - Node: getSessionUser(req).catch(() => null)
        user = None
    if not user or not is_staff_role(user.get("role")) or not can(user, permission):
        return None
    if needs_two_factor_setup(user):
        return None
    return user
