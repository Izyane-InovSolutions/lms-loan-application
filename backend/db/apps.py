from django.apps import AppConfig


class DbConfig(AppConfig):
    """Models for the existing 24 tables (created by the Node backend's Drizzle migrations)."""

    name = "db"
