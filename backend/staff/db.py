"""Raw SQL helpers: rows as dicts (uuids as strings, json/jsonb parsed), as Drizzle returns them."""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid

from django.db import connection

from core.security._js import truncate_to_ms

# json, jsonb: Django's psycopg backend hands these to raw cursors as text.
_JSON_OIDS = (114, 3802)


def _value(column, value):
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str) and getattr(column, "type_code", None) in _JSON_OIDS:
        return json.loads(value)
    return value


def _dicts(cursor):
    if cursor.description is None:
        return []
    columns = cursor.description
    return [{column.name: _value(column, value) for column, value in zip(columns, found)} for found in cursor.fetchall()]


def fetch_all(sql: str, params=(), *, db=None) -> list[dict]:
    with (db if db is not None else connection).cursor() as cursor:
        cursor.execute(sql, list(params))
        return _dicts(cursor)


def fetch_one(sql: str, params=(), *, db=None) -> dict | None:
    found = fetch_all(sql, params, db=db)
    return found[0] if found else None


def execute(sql: str, params=(), *, db=None) -> int:
    """Runs a statement; returns the affected row count."""
    with (db if db is not None else connection).cursor() as cursor:
        cursor.execute(sql, list(params))
        return cursor.rowcount


def now() -> dt.datetime:
    """`new Date()`: the current instant at millisecond precision, in UTC."""
    return truncate_to_ms(dt.datetime.now(dt.timezone.utc))


# What Postgres' uuid input accepts: 32 hex digits, optionally hyphenated after any group of
# four, optionally in braces.
_PG_UUID = re.compile(r"(\{[0-9a-f]{4}(-?[0-9a-f]{4}){7}\}|[0-9a-f]{4}(-?[0-9a-f]{4}){7})\Z", re.I)


def is_uuid(value) -> bool:
    """Whether a path id is a uuid Postgres would accept (keep-or-fix #1: otherwise a 404, where
    Node's query fails with a 500)."""
    return isinstance(value, str) and bool(_PG_UUID.match(value))
