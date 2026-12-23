"""los/settings.py for the unit tests (pytest.ini): Django never guesses its environment, so this
names it, whatever the shell running the tests has set."""
import os

os.environ["DJANGO_ENV"] = "test"
os.environ.pop("NODE_ENV", None)

from los.settings import *  # noqa: E402,F401,F403
