from django.apps import AppConfig


class CoreConfig(AppConfig):
    """Shared plumbing: errors, headers, the same-origin check, sign-in, security formats, Redis."""

    name = "core"

    def ready(self):
        # Registers the session-cookie security scheme with drf-spectacular.
        from . import schema  # noqa: F401
