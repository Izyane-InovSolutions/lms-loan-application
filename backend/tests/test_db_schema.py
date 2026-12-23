"""Proof that `db/migrations/0001_initial.py` gives the same schema as Node's Drizzle migrator, and that
what later migrations add for Django alone (DJANGO_TABLES) changes nothing of it and can be taken out.

Needs a Postgres server where the DATABASE_URL user may create databases (the parity stack:
`bash backend/parity/stack.sh up 2`, then DATABASE_URL=postgres://los:parity@127.0.0.1:55452/los_parity),
and `pg_dump`: either on PATH, or inside the Docker container that publishes the database port
(found automatically; set LOS_PG_CONTAINER to name it). The Node-migrator steps also need `node`
and the repo's node_modules. Anything missing skips the test with the reason.

Three scratch databases are created next to DATABASE_URL's database and dropped afterwards:
- `los_schema_node`: migrated by Node's Drizzle runner (`parity/migrate-node.mjs`), the reference;
- the same database after `manage.py migrate`: must be unchanged (existing-database path);
- `los_schema_fresh`: migrated by Django only (empty-database path): must equal the reference,
  and Node's migrator run on it afterwards must find nothing to apply.
Django's own tables (`django_migrations`, `django_content_type`) and DJANGO_TABLES are ignored in the comparison.
System checks are skipped in the `manage.py` runs: they test other apps, not the schema.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import pytest
from .node_env import offline_env

psycopg = pytest.importorskip("psycopg")

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
NODE_DB = "los_schema_node"
FRESH_DB = "los_schema_fresh"
DRIZZLE_MIGRATIONS = 23
# 0002_loan_buyouts and 0003_buyout_controls (docs/loan-buyouts.md). Node knows nothing of them.
DJANGO_TABLES = ("application_purposes", "non_performing_accounts", "clearance_letters", "loan_buyouts", "loan_settlements", "obligation_reviews", "affordability_assessments",
    "loan_policy_versions", "loan_reapprovals", "lms_manual_bookings", "obligation_reminders",
    # integrations.0001_initial (docs/integrations/)
    "integration_connections", "integration_mappings", "configuration_sources", "configuration_records", "configuration_record_versions", "configuration_overrides", "configuration_conflicts", "integration_sync_states",
    "integration_sync_runs", "integration_sync_items", "integration_changes", "integration_governance", "configuration_snapshots", "application_configurations")
# What they bring besides tables. Only the guard is on a table of Node's.
TRIGGERS = {"los_added_only ON application_configurations", "los_configuration_fixed ON configuration_record_versions", "los_configuration_fixed ON configuration_snapshots", "los_configuration_fixed ON integration_changes",
    "los_configuration_fixed ON integration_mappings", "los_added_only ON affordability_assessments", "los_added_only ON obligation_reviews", "los_obligations_guard ON applications", "los_payment_fixed ON loan_settlements", "los_policy_fixed ON loan_policy_versions"}
MIGRATIONS = [("0001_initial",), ("0002_loan_buyouts",), ("0003_buyout_controls",)]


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


def find_container():
    if os.environ.get("LOS_PG_CONTAINER"):
        return os.environ["LOS_PG_CONTAINER"]
    if not shutil.which("docker"):
        return None
    port = urlsplit(database_url()).port or 5432
    result = subprocess.run(
        ["docker", "ps", "--filter", f"publish={port}", "--format", "{{.Names}}"],
        capture_output=True, text=True, check=False,
    )
    names = result.stdout.split()
    return names[0] if names else None


def pg_dump(name):
    """`pg_dump --schema-only` of one database on the same server, as text."""
    parts = urlsplit(database_url())
    container = find_container()
    if container:
        command = ["docker", "exec", container, "pg_dump", "-U", parts.username, "-s", name]
    elif shutil.which("pg_dump"):
        command = ["pg_dump", "-s", "-d", url_for(name)]
    else:
        pytest.skip("pg_dump is not available (not on PATH, and no Docker container for the database).")
    result = subprocess.run(command, capture_output=True, text=True, check=True, encoding="utf-8")
    return result.stdout


LOS_FUNCTION = re.compile(r"CREATE FUNCTION public\.los_.*?\$\$;\n", re.DOTALL)


def schema_statements(dump, django_tables=False):
    """The DDL statements of a dump, without comments, session settings, pg_dump's random
    `\\restrict` key, or anything belonging to Django's own tables. `django_tables` gives those of DJANGO_TABLES instead."""
    lines = [
        line for line in dump.splitlines()
        if line.strip() and not line.startswith(("--", "\\restrict", "\\unrestrict"))
    ]
    text = "\n".join(lines)
    functions = re.findall(LOS_FUNCTION, text)
    statements = [s.strip() for s in re.sub(LOS_FUNCTION, "", text).split(";\n") if s.strip()]
    return (functions if django_tables else []) + [
        s for s in statements
        if not s.startswith(("SET ", "SELECT pg_catalog.set_config")) and "django_" not in s
        and django_tables == bool(re.search(rf" (public\.)?({'|'.join(DJANGO_TABLES)})\b|^(CREATE TRIGGER|ALTER FUNCTION public\.)\s*los_", s))
    ]


def recreate(conn, name):
    conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    conn.execute(f'CREATE DATABASE "{name}"')


def run_django_migrate(name, *target):
    env = {**os.environ, "DATABASE_URL": url_for(name)}
    subprocess.run(
        [sys.executable, "manage.py", "migrate", *target, "--noinput", "--skip-checks"],
        cwd=BACKEND, env=env, check=True, capture_output=True, text=True,
    )


def run_node_migrator(name):
    if not shutil.which("node") or not (REPO / "node_modules" / "drizzle-orm").exists():
        pytest.skip("node or the repo's node_modules is missing; cannot run Node's migrator.")
    env = {**offline_env(), "DATABASE_URL": url_for(name)}
    result = subprocess.run(
        ["node", "backend/parity/migrate-node.mjs"],
        cwd=REPO, env=env, check=True, capture_output=True, text=True,
    )
    return result.stdout


def drizzle_rows(name):
    with psycopg.connect(url_for(name)) as conn:
        return conn.execute(
            "select id, hash, created_at from drizzle.__drizzle_migrations order by id"
        ).fetchall()


@pytest.fixture(scope="module")
def server():
    conn = admin_connection()
    yield conn
    for name in (NODE_DB, FRESH_DB):
        conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    conn.close()


@pytest.fixture(scope="module")
def node_reference(server):
    """A database migrated by Node only, and its schema."""
    recreate(server, NODE_DB)
    run_node_migrator(NODE_DB)
    return schema_statements(pg_dump(NODE_DB))


def test_reference_is_the_full_drizzle_schema(node_reference):
    tables = [s for s in node_reference if s.startswith("CREATE TABLE")]
    assert len(tables) == 25  # 24 tables + drizzle.__drizzle_migrations
    assert len(drizzle_rows(NODE_DB)) == DRIZZLE_MIGRATIONS


def test_existing_database_is_left_unchanged(node_reference):
    rows_before = drizzle_rows(NODE_DB)
    run_django_migrate(NODE_DB)
    assert schema_statements(pg_dump(NODE_DB)) == node_reference
    assert drizzle_rows(NODE_DB) == rows_before
    # Django only recorded its own state.
    with psycopg.connect(url_for(NODE_DB)) as conn:
        applied = conn.execute(
            "select name from django_migrations where app = 'db' order by id"
        ).fetchall()
    assert applied == MIGRATIONS


def test_empty_database_gets_the_identical_schema(server, node_reference):
    recreate(server, FRESH_DB)
    run_django_migrate(FRESH_DB)
    assert schema_statements(pg_dump(FRESH_DB)) == node_reference
    # The tracking rows are exactly what Drizzle's migrator wrote on the reference database.
    assert drizzle_rows(FRESH_DB) == drizzle_rows(NODE_DB)


def test_the_django_tables_are_the_same_on_both_paths_and_can_be_taken_out(server, node_reference):
    recreate(server, FRESH_DB)
    run_django_migrate(FRESH_DB)
    run_django_migrate(NODE_DB)
    added = schema_statements(pg_dump(FRESH_DB), django_tables=True)
    assert added == schema_statements(pg_dump(NODE_DB), django_tables=True)
    assert {s.split("public.")[1].split(" ")[0] for s in added if s.startswith("CREATE TABLE")} == set(DJANGO_TABLES)
    assert sum("FOREIGN KEY" in s for s in added) == 36  # 20 before the integrations (docs/integrations/), which add 16
    assert {" ON ".join(re.match(r"CREATE TRIGGER (\w+) .* ON public\.(\w+) ", s).groups()) for s in added if s.startswith("CREATE TRIGGER")} == TRIGGERS
    run_django_migrate(FRESH_DB, "db", "0001")
    assert schema_statements(pg_dump(FRESH_DB), django_tables=True) == [] and schema_statements(pg_dump(FRESH_DB)) == node_reference
    run_django_migrate(FRESH_DB)
    assert schema_statements(pg_dump(FRESH_DB), django_tables=True) == added


def test_node_migrator_finds_nothing_to_apply_on_the_fresh_database(server, node_reference):
    if not _database_exists(server, FRESH_DB):
        recreate(server, FRESH_DB)
        run_django_migrate(FRESH_DB)
    rows_before = drizzle_rows(FRESH_DB)
    dump_before = schema_statements(pg_dump(FRESH_DB))
    run_node_migrator(FRESH_DB)
    assert drizzle_rows(FRESH_DB) == rows_before
    assert schema_statements(pg_dump(FRESH_DB)) == dump_before == node_reference


def test_the_database_under_test_matches_too(node_reference):
    """DATABASE_URL's own database (Node-migrated by the parity stack) has the same schema."""
    own = urlsplit(database_url()).path.lstrip("/")
    assert schema_statements(pg_dump(own)) == node_reference


def test_partly_set_up_database_is_refused(server):
    recreate(server, FRESH_DB)
    with psycopg.connect(url_for(FRESH_DB), autocommit=True) as conn:
        conn.execute("create table users (id uuid primary key)")
    with pytest.raises(subprocess.CalledProcessError) as raised:
        run_django_migrate(FRESH_DB)
    assert "partly set up" in raised.value.stderr
    server.execute(f'DROP DATABASE IF EXISTS "{FRESH_DB}" WITH (FORCE)')


def _database_exists(conn, name):
    return conn.execute("select 1 from pg_database where datname = %s", [name]).fetchone() is not None


def test_sql_copies_match_the_node_folder():
    """db/sql must stay a byte-for-byte copy of Drizzle's folder while that folder exists."""
    node_dir = REPO / "api" / "_lib" / "db" / "migrations"
    if not node_dir.exists():
        pytest.skip("The Node migrations folder has been removed.")
    copies = BACKEND / "db" / "sql"
    for source in sorted(node_dir.glob("*.sql")):
        assert (copies / source.name).read_bytes() == source.read_bytes(), source.name
    assert (copies / "_journal.json").read_bytes() == (node_dir / "meta" / "_journal.json").read_bytes()
    assert len(list(copies.glob("*.sql"))) == len(list(node_dir.glob("*.sql")))


def test_makemigrations_reports_no_changes():
    result = subprocess.run(
        [sys.executable, "manage.py", "makemigrations", "--check", "--dry-run", "--skip-checks"],
        cwd=BACKEND, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r"No changes detected", result.stdout)
