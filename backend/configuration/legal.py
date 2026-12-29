"""The terms and the privacy notice: a port of ``api/_lib/legal.js``.

Versioned like Node: at most one draft (``version`` null) per kind; publishing archives the
published row and promotes the draft to ``max(version) + 1`` in one transaction.

Keep-or-fix #3: Node inserts the placeholder version 1 on the first read of a kind. Here it is
created by the data migration ``configuration/0001_default_rows``, so reads never write. Only
publishing (a write) still makes sure it exists, as Node's ``publishLegalDraft`` does.
"""

from __future__ import annotations

import datetime as _dt

from django.db import connection, transaction

from core.json import camelize, row, rows
from core.security._js import truncate_to_ms

from .defaults import default_rows

LEGAL_KINDS = ["terms", "privacy"]

# Drizzle's column order for legal_documents (select() returns the fields in this order).
_COLUMNS = "id, kind, version, status, title, body, published_by, published_at, created_at, updated_at"


class LegalDefaultsMissing(RuntimeError):
    """No published row for a kind: the database has not been migrated (manage.py migrate)."""


def _placeholders() -> dict:
    return {doc["kind"]: doc for doc in default_rows()["legal"]}


def _now() -> _dt.datetime:
    return truncate_to_ms(_dt.datetime.now(_dt.timezone.utc))


def is_placeholder(document) -> bool:
    """``document?.version === 1 && document.body === PLACEHOLDERS[document.kind]?.body``."""
    if not document or document.get("version") != 1:
        return False
    placeholder = _placeholders().get(document.get("kind"))
    return placeholder is not None and document.get("body") == placeholder["body"]


def _published_row(cursor, kind):
    cursor.execute(
        f"SELECT {_COLUMNS} FROM legal_documents WHERE kind = %s AND status = 'published' ORDER BY version DESC LIMIT 1",
        [kind],
    )
    return camelize(row(cursor))


def get_published_legal(kind: str) -> dict:
    """The published document of a kind (read-only)."""
    with connection.cursor() as cursor:
        published = _published_row(cursor, kind)
    if published is None:
        raise LegalDefaultsMissing(f"No published {kind} document: run `manage.py migrate` (or `manage.py ensure_defaults`).")
    return published


def _ensure_published(cursor, kind) -> None:
    """Node's getPublishedLegal on a write path: the placeholder version 1 if none is published."""
    if _published_row(cursor, kind) is not None:
        return
    placeholder = _placeholders()[kind]
    cursor.execute(
        "INSERT INTO legal_documents (kind, version, status, title, body, published_at) VALUES (%s, 1, 'published', %s, %s, %s) ON CONFLICT DO NOTHING",
        [kind, placeholder["title"], placeholder["body"], _now()],
    )


def get_draft_legal(kind: str):
    with connection.cursor() as cursor:
        cursor.execute(f"SELECT {_COLUMNS} FROM legal_documents WHERE kind = %s AND status = 'draft' LIMIT 1", [kind])
        return camelize(row(cursor))


def save_legal_draft(kind: str, title: str, body: str) -> dict:
    draft = get_draft_legal(kind)
    with connection.cursor() as cursor:
        if draft:
            cursor.execute(
                f"UPDATE legal_documents SET title = %s, body = %s, updated_at = %s WHERE id = %s RETURNING {_COLUMNS}",
                [title, body, _now(), draft["id"]],
            )
        else:
            cursor.execute(
                f"INSERT INTO legal_documents (kind, status, title, body) VALUES (%s, 'draft', %s, %s) RETURNING {_COLUMNS}",
                [kind, title, body],
            )
        return camelize(row(cursor))


def discard_legal_draft(kind: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM legal_documents WHERE kind = %s AND status = 'draft'", [kind])


def publish_legal_draft(kind: str, actor) -> dict | None:
    """The newly published row, or None when there is no draft."""
    with connection.cursor() as cursor:
        _ensure_published(cursor, kind)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"SELECT {_COLUMNS} FROM legal_documents WHERE kind = %s AND status = 'draft' LIMIT 1", [kind])
            draft = row(cursor)
            if not draft:
                return None
            cursor.execute("SELECT coalesce(max(version), 0)::int FROM legal_documents WHERE kind = %s", [kind])
            highest = cursor.fetchone()[0]
            now = _now()
            cursor.execute(
                "UPDATE legal_documents SET status = 'archived', updated_at = %s WHERE kind = %s AND status = 'published'",
                [now, kind],
            )
            cursor.execute(
                f"UPDATE legal_documents SET status = 'published', version = %s, published_by = %s, published_at = %s, updated_at = %s "
                f"WHERE id = %s RETURNING {_COLUMNS}",
                [highest + 1, actor.get("id") if isinstance(actor, dict) else getattr(actor, "id", None), now, now, draft["id"]],
            )
            return camelize(row(cursor))


def legal_history(kind: str) -> list:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT id, version, status, title, published_at FROM legal_documents WHERE kind = %s AND status <> 'draft' ORDER BY version DESC",
            [kind],
        )
        return [camelize(item) for item in rows(cursor)]


def current_consent_version() -> str:
    """What a data-processing consent records, e.g. ``terms-v3+privacy-v2``."""
    return f"terms-v{get_published_legal('terms')['version']}+privacy-v{get_published_legal('privacy')['version']}"
