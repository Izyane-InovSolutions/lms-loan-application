"""Offline Node golden tests inherit OS essentials, never deployment credentials."""
import os


def offline_env():
    environment = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP") if key in os.environ}
    environment.update({"NODE_ENV": "test", "DATABASE_URL": "", "LOS_PGLITE_DIR": "memory://"})
    return environment
