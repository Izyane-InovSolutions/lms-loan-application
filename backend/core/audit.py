"""The audit trail (api/_lib/audit.js recordAudit) and the visitor's address (http.js clientIp, in core.security.client_ip)."""

from __future__ import annotations

from django.db import connection

from .json import dumps
from .security.client_ip import client_ip  # noqa: F401 - http.js clientIp, re-exported


def _meta(request):
    return getattr(getattr(request, "_request", request), "META", {})


def _get(actor, *names):
    for name in names:
        if isinstance(actor, dict) and name in actor:
            return actor[name]
        if not isinstance(actor, dict) and hasattr(actor, name):
            return getattr(actor, name)
    return None


def actor_label(actor) -> str:
    """`Name <email>`, or `System` without an actor."""
    if not actor:
        return "System"
    return f"{_get(actor, 'name')} <{_get(actor, 'email')}>"


def record_audit(*, request=None, actor=None, action, entity_type=None, entity_id=None, detail=None) -> None:
    """Appends to audit_log. `actor` is the signed-in user (dict or model) or None for the system
    and unauthenticated events. Keep `detail` free of secrets: admins see it verbatim."""
    user_agent = _meta(request).get("HTTP_USER_AGENT") if request is not None else None
    with connection.cursor() as cursor:
        cursor.execute(
            """
            insert into audit_log (actor_id, actor_label, action, entity_type, entity_id, detail, ip, user_agent)
            values (%s, %s, %s, %s, %s, %s::jsonb, %s, %s)
            """,
            [
                _get(actor, "id") if actor else None,
                actor_label(actor),
                action,
                entity_type,
                None if entity_id is None else str(entity_id),
                dumps(detail if detail is not None else {}),
                client_ip(request) if request is not None else None,
                str(user_agent)[:400] if user_agent else None,
            ],
        )
