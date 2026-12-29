"""Which staff must use two-step sign-in: a port of ``api/_lib/auth/twoFactor.js``.

The policy is the ``security`` setting's ``requireTwoFactorRoles`` (default ``[]``). Node caches it
for 30 seconds in each process; here it is cached in Redis for the same 30 seconds under
``los:cache:two-factor-roles`` (shared by every Django worker), and the settings save must call
:func:`clear_two_factor_cache` so a change applies at once. A failure to read the setting gives
``[]``, as Node's ``.catch``; if Redis is down the setting is read directly.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from core.kv import kv as _kv

from ._js import js_truthy

__all__ = ["CACHE_KEY", "clear_two_factor_cache", "needs_two_factor_setup", "roles_requiring_two_factor"]

CACHE_KEY = "los:cache:two-factor-roles"
TTL_SECONDS = 30
log = logging.getLogger(__name__)


def _read_setting(using: str) -> Any:
    """``getSetting('security').requireTwoFactorRoles || []`` (mergeDeep: a stored value replaces the default)."""
    from django.db import connections

    try:
        with connections[using].cursor() as cursor:
            cursor.execute("SELECT value FROM settings WHERE key = %s LIMIT 1", ["security"])
            row = cursor.fetchone()
    except Exception:  # noqa: BLE001 - Node: getSetting(...).catch(() => ({ requireTwoFactorRoles: [] }))
        log.warning("security setting could not be read; no roles require two-step sign-in", exc_info=True)
        return []
    value = row[0] if row else None
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, dict) or not value:
        return []
    roles = value.get("requireTwoFactorRoles", [])
    return roles if js_truthy(roles) else []


def roles_requiring_two_factor(*, using: str = "default", store: Any = None) -> Any:
    """The configured roles (normally a list of role keys), cached 30 seconds."""
    store = store or _kv
    try:
        cached = store.get(CACHE_KEY)
    except Exception:  # noqa: BLE001 - Redis down: read the setting directly
        return _read_setting(using)
    if isinstance(cached, dict) and "roles" in cached:
        return cached["roles"]
    roles = _read_setting(using)
    try:
        store.set(CACHE_KEY, {"roles": roles}, ex=TTL_SECONDS)
    except Exception:  # noqa: BLE001
        pass
    return roles


def clear_two_factor_cache(*, store: Any = None) -> None:
    """Call after saving the security setting (Node's ``clearTwoFactorCache``)."""
    try:
        (store or _kv).delete(CACHE_KEY)
    except Exception:  # noqa: BLE001
        log.warning("two-factor policy cache could not be cleared", exc_info=True)


def _includes(roles: Any, role: Any) -> bool:
    # Array#includes for a list; String#includes (a substring test) if someone stored a string.
    if isinstance(roles, (list, tuple)):
        return role in roles
    if isinstance(roles, str):
        return isinstance(role, str) and role in roles
    return False


def needs_two_factor_setup(user: dict, *, using: str = "default", store: Any = None) -> bool:
    """True when the user's role requires two-step sign-in and they have not set it up.

    ``!user.totpEnabledAt && !user.isDemo && roles.includes(user.role)``; ``user`` is a dict of
    ``users`` columns (camelCase keys are accepted too).
    """
    enabled = user.get("totp_enabled_at", user.get("totpEnabledAt"))
    demo = user.get("is_demo", user.get("isDemo"))
    if js_truthy(enabled) or js_truthy(demo):
        return False
    return _includes(roles_requiring_two_factor(using=using, store=store), user.get("role"))
