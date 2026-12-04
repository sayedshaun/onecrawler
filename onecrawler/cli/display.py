"""Everything the CLI shows a person: progress, per-result lines, the summary, logs.

All of it goes to stderr, so stdout carries only results and stays safe to pipe.
"""

import logging
import time
from contextlib import contextmanager
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

from rich.console import Console
from rich.logging import RichHandler
from rich.markup import escape
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)

console = Console(stderr=True, highlight=False)


def log_level(verbose: int, quiet: bool) -> str:
    if quiet:
        return "ERROR"
    return {0: "WARNING", 1: "INFO"}.get(verbose, "DEBUG")


def setup_logging(level: str) -> None:
    """Routes the library's log records through Rich, above the progress bar."""
    handler = RichHandler(
        console=console, show_time=False, show_path=False, markup=False
    )
    if level in ("WARNING", "ERROR"):
        handler.addFilter(_first_line_only)
    logger = logging.getLogger("onecrawler")
    logger.handlers[:] = [handler]
    logger.setLevel(level)
    # The root logger has no handler of its own here; without this a record would
    # also reach Python's last-resort handler and print twice.
    logger.propagate = False


def _first_line_only(record: logging.LogRecord) -> bool:
    # Playwright errors carry a multi-line call log; -v shows it in full.
    record.msg = record.getMessage().split("\n", 1)[0]
    record.args = None
    return True


class Display:
    """Live progress and a line per result, when stderr is a terminal.

    Off a terminal, or with ``quiet``, it stays silent apart from the summary and
    errors, so logs captured by a scheduler or CI hold only what matters.
    """

    def __init__(self, quiet: bool, show_items: bool):
        self.live = console.is_terminal and not quiet
        self.quiet = quiet
        self.show_items = show_items and self.live
        self.started = time.monotonic()
        self._progress: Optional[Progress] = None
        self._task = None

    @contextmanager
    def track(self, description: str, total: Optional[int]) -> Iterator["Display"]:
        if not self.live:
            yield self
            return

        columns = [SpinnerColumn(), TextColumn("[bold]{task.description}")]
        if total is not None:
            columns += [BarColumn(), MofNCompleteColumn()]
        columns.append(TimeElapsedColumn())

        with Progress(*columns, console=console, transient=True) as progress:
            self._progress = progress
            self._task = progress.add_task(description, total=total)
            try:
                yield self
            finally:
                self._progress = None

    def advance(self, line: Optional[str] = None) -> None:
        if self._progress is None:
            return
        self._progress.advance(self._task)
        if line and self.show_items:
            self._progress.console.print(line)

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def success(self, message: str) -> None:
        if not self.quiet:
            console.print(f"[green]✓[/] {message} [dim]in {self.elapsed:.1f}s[/]")

    def warning(self, message: str) -> None:
        console.print(f"[yellow]![/] {message}")


def error(message: str, hint: Optional[str] = None) -> None:
    console.print(f"[bold red]Error:[/] {message}")
    if hint:
        console.print(f"  [dim]{hint}[/]")


def short_url(url: str, seed: str) -> str:
    """Shows a URL as its path when it is on the seed's host, in full otherwise."""
    parsed = urlparse(url)
    if parsed.netloc != urlparse(seed).netloc:
        return url
    path = parsed.path or "/"
    return path + (f"?{parsed.query}" if parsed.query else "")


def page_line(item: Any, seed: str) -> str:
    """Formats one extracted page as ``✓ /path  Title  1.2k chars``."""
    if not isinstance(item, dict):
        return f"[green]✓[/] {escape(str(item))}"

    url = short_url(str(item.get("url", "")), seed)
    title = item.get("title") or ""
    body = item.get("text") or item.get("result") or ""
    size = len(body) if isinstance(body, str) else len(str(body))

    parts = [f"[green]✓[/] [cyan]{escape(url)}[/]"]
    if title:
        parts.append(escape(str(title))[:60])
    parts.append(f"[dim]{_human_size(size)} chars[/]")
    return "  ".join(parts)


def url_line(url: str, seed: str) -> str:
    return f"[cyan]{escape(short_url(url, seed))}[/]"


def _human_size(n: int) -> str:
    if n < 1000:
        return str(n)
    return f"{n / 1000:.1f}k"
