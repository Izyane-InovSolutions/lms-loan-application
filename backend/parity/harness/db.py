"""Seeding and resetting the shared database and Redis.

Both backends keep some state in process memory and create default rows lazily on first
read, so emptying the database between tests would leave a running server out of step
with it. Instead, a baseline is taken once per session (after seeding and a warm-up) and
every test starts from exactly that baseline.
"""

import hashlib
import secrets
import time
from dataclasses import dataclass, field

import psycopg
import redis as redis_lib

from . import config


def scrypt_hash(password: str) -> str:
    """Node's format (api/_lib/auth/password.js): `salt:hash` in hex, where the salt passed
    to scrypt is the 32-character hex string itself, not its bytes. Seeding users with a
    hash made here also proves the format is portable."""
    salt = secrets.token_hex(16)
    derived = hashlib.scrypt(password.encode(), salt=salt.encode(), n=16384, r=8, p=1, dklen=64, maxmem=64 * 1024 * 1024)
    return f"{salt}:{derived.hex()}"


def connect() -> psycopg.Connection:
    return psycopg.connect(config.DATABASE_URL, autocommit=True)


def redis_client() -> redis_lib.Redis:
    return redis_lib.Redis.from_url(config.REDIS_URL)


def create_user(conn, *, email, name, role, password=config.PASSWORD, status="active", **columns) -> str:
    """Inserts a user and returns its id. Extra columns use their SQL names (branch_id, …)."""
    names = ["email", "name", "role", "status", "password_hash", *columns.keys()]
    values = [email, name, role, status, scrypt_hash(password) if password else None, *columns.values()]
    placeholders = ", ".join(["%s"] * len(values))
    row = conn.execute(
        f"INSERT INTO users ({', '.join(names)}) VALUES ({placeholders}) RETURNING id",
        values,
    ).fetchone()
    return str(row[0])


@dataclass
class Baseline:
    tables: dict = field(default_factory=dict)  # table -> COPY text
    sequences: list = field(default_factory=list)  # (qualified name, last_value, is_called)
    redis: dict = field(default_factory=dict)  # key -> (dump, pttl)
    blobs: dict = field(default_factory=dict)  # path relative to config.BLOB_DIR -> bytes


def _capture_blobs() -> dict:
    root = config.BLOB_DIR
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _restore_blobs(blobs: dict) -> None:
    """Stored files go back to the baseline too, so files a test uploaded can't be seen
    (or counted, e.g. by the draft-file sweep) in the next one."""
    root = config.BLOB_DIR
    if root.exists():
        for p in sorted(root.rglob("*"), reverse=True):
            if p.is_file() and str(p.relative_to(root)) not in blobs:
                p.unlink()
            elif p.is_dir() and not any(p.iterdir()):
                p.rmdir()
    for rel, data in blobs.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)


def _public_tables(conn) -> list:
    rows = conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename").fetchall()
    return [row[0] for row in rows]


def capture(conn, r) -> Baseline:
    baseline = Baseline()
    with conn.cursor() as cur:
        for table in _public_tables(conn):
            chunks = []
            with cur.copy(f'COPY "{table}" TO STDOUT') as copy:
                for chunk in copy:
                    chunks.append(bytes(chunk))
            baseline.tables[table] = b"".join(chunks)
    for schema, name, last_value in conn.execute(
        "SELECT schemaname, sequencename, last_value FROM pg_sequences WHERE schemaname = 'public'"
    ).fetchall():
        baseline.sequences.append((f'"{schema}"."{name}"', last_value or 1, last_value is not None))
    for key in r.scan_iter(count=500):
        baseline.redis[key] = (r.dump(key), r.pttl(key))
    baseline.blobs = _capture_blobs()
    return baseline


def _restore_database(conn, baseline: Baseline) -> None:
    tables = list(baseline.tables)
    with conn.transaction():
        # Foreign keys are not checked while reloading (the baseline is consistent as a whole).
        conn.execute("SET LOCAL session_replication_role = replica")
        conn.execute("TRUNCATE " + ", ".join(f'"{t}"' for t in tables) + " RESTART IDENTITY CASCADE")
        with conn.cursor() as cur:
            for table, data in baseline.tables.items():
                if data:
                    with cur.copy(f'COPY "{table}" FROM STDIN') as copy:
                        copy.write(data)
        for name, last_value, is_called in baseline.sequences:
            conn.execute("SELECT setval(%s, %s, %s)", (name, last_value, is_called))


def restore(conn, r, baseline: Baseline) -> None:
    # Node's after-response transaction may still hold row locks when the next test
    # takes the reset's exclusive locks. A deadlock rolls back the complete reset;
    # retry it only after that rollback. Other database failures remain immediate.
    for attempt in range(3):
        try:
            _restore_database(conn, baseline)
            break
        except psycopg.errors.DeadlockDetected:
            if attempt == 2:
                raise
            time.sleep(0.1 * (attempt + 1))
    r.flushdb()
    for key, (dump, pttl) in baseline.redis.items():
        if dump is not None:
            r.restore(key, pttl if pttl and pttl > 0 else 0, dump, replace=True)
    _restore_blobs(baseline.blobs)
