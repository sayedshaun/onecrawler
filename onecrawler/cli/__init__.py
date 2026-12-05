"""The ``onecrawler`` command-line interface."""

from . import extract  # noqa: F401  (registers the extract command)
from .commands import app, main

__all__ = ["app", "main"]
