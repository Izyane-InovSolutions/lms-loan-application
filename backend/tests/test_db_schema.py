"""Proof that `db/migrations/0001_initial.py` gives the same schema as Node's Drizzle migrator.

The reference is Node's: a database migrated by Node's Drizzle runner (since retired), described
from the catalog (tables, columns, constraints, indexes, sequences, enum types, and Drizzle's
tracking rows) and recorded in `tests/golden/fixtures/test_db_schema.json`. It is a frozen case:
Node's migrator no longer exists, so the fixture is the only reference. The catalog description,
not `pg_dump` text, so it does not depend on the client's version.

Needs a Postgres server where the DATABASE_URL user may create databases; without one the tests
skip with the reason. Scratch databases are created next to DATABASE_URL's database and dropped
afterwards:
- `los_schema_fresh`: migrated by Django only (empty-database path): must equal the reference;
- `los_schema_existing`: the same, then stripped of Django's own tables, so it is what Node left
  behind; `manage.py migrate` must leave it unchanged (existing-database path).
Django's own tables (`django_migrations`, `django_content_type`) are left out of the description.
System checks are skipped in the `manage.py` runs: they test other apps, not the schema.
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest

from tests import golden

psycopg = pytest.importorskip("psycopg")

MODULE = "test_db_schema"
BACKEND = Path(__file__).resolve().parent.parent
FRESH_DB = "los_schema_fresh"
EXISTING_DB = "los_schema_existing"
DRIZZLE_MIGRATIONS = 23
SCHEMAS = ("public", "drizzle")


def database_url():
    return os.environ.get("DATABASE_URL", "postgres://los:los@127.0.0.1:5432/los")


def url_for(name):
    parts = urlsplit(database_url())
    return urlunsplit(parts._replace(path=f"/{name}"))


def admin_connection():
    try:
        return psycopg.connect(database_url(), autocommit=True, connect_timeout=3)
    except psycopg.OperationalError as error:
        pytest.skip(f"No database reachable at DATABASE_URL ({error.__class__.__name__}).")


def describe(name):
    """The schema of one database as plain data, from the catalog. Django's tables are left out."""
    queries = {
        "tables": """select table_schema, table_name from information_schema.tables
                     where table_schema = any(%(schemas)s) and table_type = 'BASE TABLE' and table_name not like 'django\\_%%'""",
        "columns": """select table_schema, table_name, column_name, ordinal_position, data_type, udt_name, is_nullable,
                             column_default, character_maximum_length, numeric_precision, numeric_scale, is_identity
                      from information_schema.columns
                      where table_schema = any(%(schemas)s) and table_name not like 'django\\_%%'""",
        "constraints": """select n.nspname, t.relname, c.conname, c.contype, pg_get_constraintdef(c.oid)
                          from pg_constraint c join pg_class t on t.oid = c.conrelid join pg_namespace n on n.oid = t.relnamespace
                          where n.nspname = any(%(schemas)s) and t.relname not like 'django\\_%%'""",
        "indexes": """select schemaname, tablename, indexname, indexdef from pg_indexes
                      where schemaname = any(%(schemas)s) and tablename not like 'django\\_%%'""",
        "sequences": """select sequence_schema, sequence_name, data_type, start_value, increment from information_schema.sequences
                        where sequence_schema = any(%(schemas)s) and sequence_name not like 'django\\_%%'""",
        "enums": """select n.nspname, t.typname, array_agg(e.enumlabel order by e.enumsortorder)
                    from pg_type t join pg_enum e on e.enumtypid = t.oid join pg_namespace n on n.oid = t.typnamespace
                    where n.nspname = any(%(schemas)s) group by n.nspname, t.typname""",
    }
    with psycopg.connect(url_for(name)) as conn:
        found = {key: sorted([list(row) for row in conn.execute(sql, {"schemas": list(SCHEMAS)}).fetchall()], key=repr)
                 for key, sql in queries.items()}
        found["drizzleRows"] = [list(row) for row in conn.execute(
            "select id, hash, created_at from drizzle.__drizzle_migrations order by id").fetchall()]
    return golden.canonical(found)


def recreate(conn, name):
    conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    conn.execute(f'CREATE DATABASE "{name}"')


def run_django_migrate(name):
    env = {**os.environ, "DATABASE_URL": url_for(name)}
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput", "--skip-checks"],
        cwd=BACKEND, env=env, check=True, capture_output=True, text=True,
    )


@pytest.fixture(scope="module")
def server():
    conn = admin_connection()
    yield conn
    for name in (FRESH_DB, EXISTING_DB):
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    conn.close()


@pytest.fixture(scope="module")
def reference():
    """Node's schema, as recorded from a database migrated by Node's Drizzle runner."""
    [(_, _, schema)] = golden.expectations(MODULE, "node-drizzle-schema", {"drizzleMigrations": DRIZZLE_MIGRATIONS}, None)
    return schema


def test_reference_is_the_full_drizzle_schema(reference):
    assert len(reference["tables"]) == 25  # 24 tables + drizzle.__drizzle_migrations
    assert len(reference["drizzleRows"]) == DRIZZLE_MIGRATIONS


def test_empty_database_gets_the_identical_schema(server, reference):
    recreate(server, FRESH_DB)
    run_django_migrate(FRESH_DB)
    # The tracking rows included: exactly what Drizzle's migrator wrote.
    assert describe(FRESH_DB) == reference


def test_existing_database_is_left_unchanged(server, reference):
    """A database Node created (Django's tables absent): migrate only records Django's state."""
    recreate(server, EXISTING_DB)
    run_django_migrate(EXISTING_DB)
    with psycopg.connect(url_for(EXISTING_DB), autocommit=True) as conn:
        conn.execute("drop table django_migrations, django_content_type")
    assert describe(EXISTING_DB) == reference
    run_django_migrate(EXISTING_DB)
    assert describe(EXISTING_DB) == reference
    with psycopg.connect(url_for(EXISTING_DB)) as conn:
        applied = conn.execute("select name from django_migrations where app = 'db' order by id").fetchall()
    assert applied == [("0001_initial",)]


def test_the_database_under_test_matches_too(reference):
    """DATABASE_URL's own database has the same schema."""
    own = urlsplit(database_url()).path.lstrip("/")
    assert describe(own) == reference


def test_partly_set_up_database_is_refused(server):
    recreate(server, FRESH_DB)
    with psycopg.connect(url_for(FRESH_DB), autocommit=True) as conn:
        conn.execute("create table users (id uuid primary key)")
    with pytest.raises(subprocess.CalledProcessError) as raised:
        run_django_migrate(FRESH_DB)
    assert "partly set up" in raised.value.stderr
    server.execute(f'DROP DATABASE IF EXISTS "{FRESH_DB}" WITH (FORCE)')


def test_makemigrations_reports_no_changes():
    result = subprocess.run(
        [sys.executable, "manage.py", "makemigrations", "--check", "--dry-run", "--skip-checks"],
        cwd=BACKEND, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"No changes detected", result.stdout)
