"""What background tasks may carry through the broker, and how workers rebuild the rest.

Celery serialises task arguments to JSON and sends them through Redis, where they can sit in
queues, retries and dead-letter inspection. Tasks therefore carry ids and explicit,
non-secret context only:

* ``actor_ref(user)`` -> ``{"id", "name"}``: who acted. The worker calls ``load_actor`` to
  read the label fields the audit log and events need (``id``, ``name``, ``email``) from the
  users table, never the password hash or two-step secret.
* ``request_context(request)`` -> ``{"ip", "userAgent"}``: the two request facts Node's
  ``recordAudit({ req })`` stores, so a worker's audit entries match one written in-request.
  ``RecordedRequest(context)`` gives ``record_audit``/``client_ip`` a request-like object.
* ``assert_safe(args, kwargs)`` refuses (``UnsafeTaskPayload``) any payload holding a key that
  names a secret (password hashes, TOTP secrets, OTP codes, tokens, API keys).
  ``core.after.dispatch`` and the Celery ``before_task_publish`` hook both call it.
"""

from __future__ import annotations

from typing import Any

# Keys never allowed anywhere in a task payload (compared lower-case, without _ or -).
_FORBIDDEN = {
    "passwordhash", "password", "totpsecret", "totplastcounter", "secret", "otp", "code",
    "token", "accesstoken", "refreshtoken", "sessiontoken", "tokenhash", "apikey", "apisecret",
    "clientsecret", "authorization", "cookie", "privatekey", "recoverycodes",
}


class UnsafeTaskPayload(ValueError):
    """A task argument would send a secret through the broker."""


def _norm(key: Any) -> str:
    return str(key).lower().replace("_", "").replace("-", "")


def find_unsafe(value: Any, path: str = "args") -> list[str]:
    """Dotted paths of the forbidden keys inside `value` (dicts/lists, recursively)."""
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            where = f"{path}.{key}"
            if _norm(key) in _FORBIDDEN:
                found.append(where)
            found.extend(find_unsafe(item, where))
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found.extend(find_unsafe(item, f"{path}[{index}]"))
    return found


def assert_safe(args: Any = (), kwargs: Any = None, *, task: str = "task") -> None:
    found = find_unsafe(list(args or ())) + find_unsafe(dict(kwargs or {}), "kwargs")
    if found:
        # Names the offending keys only, never their values.
        raise UnsafeTaskPayload(f"{task}: refusing to queue sensitive fields {', '.join(found)}")


def actor_ref(user: Any) -> dict | None:
    """The acting user as `{id, name}` (None for the system)."""
    if not user:
        return None
    get = user.get if isinstance(user, dict) else (lambda name, default=None: getattr(user, name, default))
    user_id = get("id")
    if not user_id:
        return None
    return {"id": str(user_id), "name": get("name")}


def load_actor(ref: Any) -> dict | None:
    """`{id, name, email}` for an `actor_ref`, read again by the worker; the reference's own
    name stands in when the user has since been deleted, so the label still names them."""
    if not ref or not isinstance(ref, dict) or not ref.get("id"):
        return None
    from staff.db import fetch_one

    row = fetch_one("SELECT id, name, email FROM users WHERE id = %s LIMIT 1", [ref["id"]])
    if row:
        return {"id": str(row["id"]), "name": row["name"], "email": row["email"]}
    return {"id": str(ref["id"]), "name": ref.get("name"), "email": None}


def request_context(request: Any) -> dict | None:
    """`{ip, userAgent}` of the request that queued the task, or None outside a request."""
    if request is None:
        return None
    from .security.client_ip import client_ip

    meta = getattr(getattr(request, "_request", request), "META", {}) or {}
    agent = meta.get("HTTP_USER_AGENT")
    return {"ip": client_ip(request), "userAgent": str(agent)[:400] if agent else None}


class RecordedRequest:
    """Request-like stand-in built from `request_context`: `client_ip` falls back to
    REMOTE_ADDR when no forwarding header is present, so the recorded address comes back."""

    def __init__(self, context: dict | None):
        context = context or {}
        self.META: dict = {}
        if context.get("ip"):
            self.META["REMOTE_ADDR"] = context["ip"]
        if context.get("userAgent"):
            self.META["HTTP_USER_AGENT"] = context["userAgent"]


def recorded_request(context: dict | None):
    return RecordedRequest(context) if context else None
