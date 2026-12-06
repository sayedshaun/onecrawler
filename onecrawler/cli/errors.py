"""Runs a command's coroutine and turns the failures people hit into clear exits."""

import asyncio
import os
import sys
from typing import Awaitable

import typer
from playwright.async_api import Error as PlaywrightError

from ..crawler.navigator.goal import GoalError
from ..crawler.scraper.genai.calls import LLMConfigurationError
from .display import error

EXIT_FAILURE = 1
EXIT_INTERRUPTED = 130


class CommandFailed(Exception):
    """A failure the command has already explained; exit without a traceback."""


def run(coroutine: Awaitable[None]) -> None:
    """Runs ``coroutine`` to completion, exiting with a status that says how it went.

    Raises:
        typer.Exit: With 1 on a reported failure and 130 on Ctrl-C.
    """
    try:
        asyncio.run(coroutine)
    except CommandFailed:
        raise typer.Exit(EXIT_FAILURE)
    except (GoalError, LLMConfigurationError) as e:
        error(str(e))
        raise typer.Exit(EXIT_FAILURE)
    except KeyboardInterrupt:
        error("Interrupted.")
        raise typer.Exit(EXIT_INTERRUPTED)
    except BrokenPipeError:
        # The reader (head, say) has gone; point stdout at devnull so the
        # interpreter's final flush does not raise a second time.
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        raise typer.Exit(EXIT_FAILURE)
    except PlaywrightError as e:
        # Playwright has no exception type for a missing browser; the message is
        # the only signal. It is the usual first-run mistake, so say what to run.
        if "Executable doesn't exist" not in str(e):
            raise
        error(
            "Chromium is not installed.",
            hint="Run: python -m playwright install chromium",
        )
        raise typer.Exit(EXIT_FAILURE)
