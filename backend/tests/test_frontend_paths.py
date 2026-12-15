"""Files the backend reads from the frontend's folder: they must be where the settings point."""
from pathlib import Path

from django.conf import settings

from core import email


def test_bundled_logo_exists():
    assert email.BUNDLED_LOGO.is_file(), email.BUNDLED_LOGO


def test_swagger_ui_dir_has_bundle():
    bundle = Path(settings.ZRA_SWAGGER_UI_DIR) / "swagger-ui-bundle.js"
    assert bundle.is_file(), bundle
