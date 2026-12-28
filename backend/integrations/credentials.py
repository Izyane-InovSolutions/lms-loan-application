"""Connection credentials, read under ``LOS_SECRETS_KEY`` and under the keys it had before.

A new key leaves every stored credential unreadable until it is entered again. To change the key without that,
the old one goes in ``LOS_SECRETS_PREVIOUS_KEYS`` for as long as ``manage.py reencrypt_integration_secrets``
takes to write the credentials again under the new one (SECURITY.md §8). Previous keys only read: nothing is
ever written under one. Settings' own secrets keep one key, because Node reads them too.
"""

from django.conf import settings

from core.security.secrets import decrypt_secret, decrypt_with_key, encrypt_secret


def previous_keys():
    return [key for key in (str(key).strip() for key in getattr(settings, "LOS_SECRETS_PREVIOUS_KEYS", None) or ()) if key]


def reveal(stored):
    """The plain value under the current key or else a previous one. None if no key opens it. Never raises."""
    value = decrypt_secret(stored)
    if value is not None:
        return value
    for key in previous_keys():
        value = decrypt_with_key(stored, key)
        if value is not None:
            return value
    return None


def stored_values(secrets):
    """``(name, stored)`` for each credential a connection keeps, the extra headers each by its own name."""
    for name, stored in (secrets or {}).items():
        if name == "headers" and isinstance(stored, dict):
            yield from ((f"headers.{header}", value) for header, value in stored.items() if value)
        elif stored:
            yield name, stored


def unreadable(secrets):
    """How many of them no key of this deployment opens."""
    return sum(1 for _, stored in stored_values(secrets) if reveal(stored) is None)


def rewritten(secrets):
    """The same credentials, each under the current key, and what was done: ``current`` (already were),
    ``rewritten`` (were under a previous key) and ``unreadable`` (no key opens them: kept as they are, to be
    entered again). Raises ``SecretsKeyMissing`` on a deployment without ``LOS_SECRETS_KEY``."""
    counts = {"current": 0, "rewritten": 0, "unreadable": 0}

    def again(stored):
        if decrypt_secret(stored) is not None:
            counts["current"] += 1
            return stored
        value = reveal(stored)
        if value is None:
            counts["unreadable"] += 1
            return stored
        counts["rewritten"] += 1
        return encrypt_secret(value)

    result = {}
    for name, stored in (secrets or {}).items():
        if name == "headers" and isinstance(stored, dict):
            result[name] = {header: again(value) if value else value for header, value in stored.items()}
        else:
            result[name] = again(stored) if stored else stored
    return result, counts
