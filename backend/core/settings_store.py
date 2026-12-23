"""Admin-editable configuration: a port of ``api/_lib/settings.js``.

    from core.settings_store import get_setting, get_public_setting, set_setting

    get_setting("security")["requireTwoFactorRoles"]     # secrets decrypted: server use only
    get_public_setting("zra")                            # secrets "" plus "<field>Set": for admins
    set_setting("branding", {"logo": None}, actor)       # returns get_public_setting(key)

Behaviour, exactly as Node:

* Every key has a default (``SETTING_DEFAULTS``, exported from Node into
  ``configuration/defaults/setting_defaults.json``; a golden test keeps it in sync). A missing row
  is never an error; a key with no default reads as the stored value, or ``{}``.
* The stored value is merged over the default by Node's ``mergeDeep``: objects merge key by
  key (recursively), arrays and scalars replace, and ``null`` replaces too.
* Secret fields (``SECRET_FIELDS``) are stored as ``enc:v1:`` (``core.security.secrets``). On
  save, ``null`` clears one, a truthy value is encrypted, and anything else (absent, ``""``)
  keeps what is stored.
* There is no versioning of settings: one row per key, overwritten (``updated_by``,
  ``updated_at``).

Caching: none in process memory. Settings are read from the database on every call (as Node
does: ``getSetting`` has no cache). The caches Node keeps *around* settings live in Redis and are
invalidated here on every save of their key (:func:`invalidate_setting_caches`), whichever view
saved it: ``security`` → the two-step policy cache, ``kyc`` → the KYC token cache, ``crb`` → the
CRB setting cache, ``removedRoles`` → the roles cache. Modules that add a Redis cache derived from
a setting register its key in ``SETTING_CACHE_KEYS``.
"""

from __future__ import annotations

import copy
import datetime as _dt
import functools
import json
import logging
from pathlib import Path
from typing import Any

from django.db import connection

from core.security._js import js_truthy, truncate_to_ms
from core.security.secrets import decrypt_secret, is_encrypted, next_secret_value

__all__ = [
    "SECRET_FIELDS",
    "SETTING_CACHE_KEYS",
    "get_public_setting",
    "get_setting",
    "invalidate_setting_caches",
    "merge_deep",
    "setting_default",
    "setting_keys",
    "set_setting",
]

log = logging.getLogger(__name__)

DEFAULTS_FILE = Path(__file__).resolve().parent.parent / "configuration" / "defaults" / "setting_defaults.json"

# Redis keys (or ``prefix*`` patterns) holding data derived from a setting, deleted when it is
# saved. The two-step policy is cleared through core.security.two_factor (its own key).
KYC_TOKEN_CACHE_PATTERN = "los:cache:kyc-token:*"
CRB_SETTING_CACHE_KEY = "los:cache:crb-setting"
ROLES_CACHE_KEY = "los:cache:roles"
SETTING_CACHE_KEYS: dict[str, list[str]] = {
    "kyc": [KYC_TOKEN_CACHE_PATTERN],
    "crb": [CRB_SETTING_CACHE_KEY, "los:cache:crb-wsdl:*"],
    "ai": ["los:cache:google-token:*"],
    "removedRoles": [ROLES_CACHE_KEY],
}


@functools.lru_cache(maxsize=1)
def _exported() -> dict:
    # Immutable data shipped with the code (not a cache of anything that changes at runtime).
    with open(DEFAULTS_FILE, encoding="utf-8") as handle:
        return json.load(handle)


def setting_keys() -> list[str]:
    """Every known key, in Node's order (``Object.keys(SETTING_DEFAULTS)``)."""
    return list(_exported()["defaults"])


def setting_default(key: str) -> Any:
    """A fresh copy of the default (``None`` for an unknown key: JS ``undefined``)."""
    defaults = _exported()["defaults"]
    return copy.deepcopy(defaults[key]) if key in defaults else None


def _secret_fields(key: str) -> list[str]:
    return list(_exported()["secretFields"].get(key, []))


class _SecretFields(dict):
    """``SECRET_FIELDS[key]``: the secret fields of a key, [] for one without any."""

    def __missing__(self, key):
        return []


SECRET_FIELDS = _SecretFields({key: list(fields) for key, fields in _exported()["secretFields"].items()})


# ---------------------------------------------------------------------------
# mergeDeep, with JS semantics
# ---------------------------------------------------------------------------

_UNDEFINED = object()


def _spread(value: Any) -> dict:
    """``{ ...value }``: an object's keys, an array's or string's indices, {} for the rest."""
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, (list, str)):
        return {str(index): item for index, item in enumerate(value)}
    return {}


def merge_deep(base: Any, override: Any = _UNDEFINED) -> Any:
    """Node's ``mergeDeep(base, override)`` (``api/_lib/settings.js``). Never mutates either.

    ``override`` missing (JS ``undefined``) gives ``base``; a non-object (``null``, an array, a
    scalar) replaces it; an object merges key by key, recursing only where ``base[key]`` is an
    object.
    """
    if override is _UNDEFINED:
        return base
    if not isinstance(override, dict):
        return override
    merged = _spread(None if base is _UNDEFINED else base)
    for key, value in override.items():
        current = base.get(key) if isinstance(base, dict) else None
        merged[key] = merge_deep(current, value) if isinstance(current, dict) else value
    return merged


# ---------------------------------------------------------------------------
# Rows
# ---------------------------------------------------------------------------


def _read_row(key: str) -> Any:
    """``row?.value || {}``; Django raw cursors return jsonb as JSON text."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT value FROM settings WHERE key = %s LIMIT 1", [key])
        found = cursor.fetchone()
    value = found[0] if found else None
    if isinstance(value, str):
        value = json.loads(value)
    return value if js_truthy(value) else {}


def _default(key: str) -> Any:
    """``SETTING_DEFAULTS[key]``, a fresh copy, or undefined."""
    return setting_default(key) if key in _exported()["defaults"] else _UNDEFINED


def _merged(key: str) -> Any:
    """``mergeDeep(SETTING_DEFAULTS[key], await readRow(key))``."""
    return merge_deep(_default(key), _read_row(key))


def _assign(value: Any, field: str, new: Any) -> None:
    """``value[field] = new``: an object takes it; a primitive throws in strict mode (Node's 500)."""
    if isinstance(value, dict):
        value[field] = new
    elif isinstance(value, list):
        pass  # a non-index property on an array: never serialised
    else:
        raise TypeError(f"Cannot create property '{field}' on {type(value).__name__}")


def get_setting(key: str) -> Any:
    """The setting with secrets decrypted, for server use only (Node's ``getSetting``)."""
    value = _merged(key)
    for field in _secret_fields(key):
        current = value.get(field) if isinstance(value, dict) else None
        _assign(value, field, decrypt_secret(current) or "")
    return value


def get_public_setting(key: str) -> Any:
    """The setting as the admin screen may see it: each secret is ``""`` plus ``<field>Set``."""
    value = _merged(key)
    for field in _secret_fields(key):
        current = value.get(field) if isinstance(value, dict) else None
        _assign(value, f"{field}Set", is_encrypted(current))
        _assign(value, field, "")
    return value


def _actor_id(actor: Any) -> Any:
    if actor is None:
        return None
    if isinstance(actor, dict):
        return actor.get("id")
    return getattr(actor, "id", None)


def set_setting(key: str, value: dict, actor: Any = None) -> Any:
    """Saves a setting (Node's ``setSetting``) and returns :func:`get_public_setting`.

    For a secret field, ``None`` clears it, a truthy value is encrypted, anything else keeps
    what is stored. Raises ``SecretsKeyMissing`` on a deployment without ``LOS_SECRETS_KEY``
    (the PUT handler turns it into ``400 cannot_save``). Invalidates the Redis caches derived
    from this key once the row is written.
    """
    from core.json import dumps

    stored = _read_row(key)
    nxt = merge_deep(merge_deep(_default(key), stored), value)
    for field in _secret_fields(key):
        if isinstance(nxt, dict):
            nxt.pop(f"{field}Set", None)
        _assign(nxt, field, next_secret_value(value, stored if isinstance(stored, dict) else {}, field))
    actor_id = _actor_id(actor)
    now = truncate_to_ms(_dt.datetime.now(_dt.timezone.utc))
    with connection.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO settings (key, value, updated_by, updated_at)
            VALUES (%s, %s::jsonb, %s, %s)
            ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_by = EXCLUDED.updated_by, updated_at = EXCLUDED.updated_at
            """,
            [key, dumps(nxt), actor_id, now],
        )
    invalidate_setting_caches(key)
    return get_public_setting(key)


# ---------------------------------------------------------------------------
# Cache invalidation (Redis)
# ---------------------------------------------------------------------------


def invalidate_setting_caches(key: str, *, store: Any = None) -> None:
    """Deletes every Redis cache derived from setting ``key``. Never raises (a cache that can't
    be cleared expires on its own TTL)."""
    if key == "security":
        from core.security.two_factor import clear_two_factor_cache

        clear_two_factor_cache(store=store)
    patterns = SETTING_CACHE_KEYS.get(key, [])
    if not patterns:
        return
    if store is None:
        from core.kv import kv as store
    try:
        for pattern in patterns:
            if pattern.endswith("*"):
                names = list(store.client.scan_iter(match=pattern, count=500))
                if names:
                    store.delete(*names)
            else:
                store.delete(pattern)
    except Exception:  # noqa: BLE001
        log.warning("caches for setting %s could not be cleared", key, exc_info=True)
