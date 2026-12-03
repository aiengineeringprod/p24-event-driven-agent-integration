"""Process entry point used by the Dockerfile: builds settings from the environment and serves the app."""

from .config import Settings
from .main import create_app

app = create_app(Settings.from_env())
