"""Everything the CLI shows a person: progress, per-result lines, the summary, logs.

All of it goes to stderr, so stdout carries only results and stays safe to pipe.
"""

import logging
import time
from collections import deque
from contextlib import contextmanager
from typing import Any, Iterator, Optional
from urllib.parse import urlparse

from rich.console import Console, Group
from rich.live import Live
from rich.logging import RichHandler
from rich.markup import escape
from rich.progress import (
    Progress,
    ProgressColumn,
    SpinnerColumn,
    Task,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text

console = Console(stderr=True, highlight=False)

# Results kept on screen under the progress bar when -v is not given.
RECENT_RESULTS = 5


def log_level(verbose: int, quiet: bool) -> str:
    """-v lists every result; the library's own logs start at -vv."""
    if quiet:
        return "ERROR"
    return {0: "WARNING", 1: "WARNING", 2: "INFO"}.get(verbose, "DEBUG")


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


# A cell fills from the bottom up, empty to full, so the bar edges forward smoothly.
_CELLS = "⣀⣄⣤⣦⣶⣷⣿"


def _clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return (
        f"{hours}:{minutes:02d}:{seconds:02d}"
        if hours
        else f"{minutes:02d}:{seconds:02d}"
    )


def _dots(fraction: float, width: int) -> Text:
    steps = len(_CELLS) - 1
    filled, partial = divmod(int(fraction * width * steps), steps)
    done = _CELLS[-1] * filled
    if partial and filled < width:
        done += _CELLS[partial]
    return Text.assemble(
        (done, "magenta"), (_CELLS[0] * (width - len(done)), "bright_black")
    )


class DotBarColumn(ProgressColumn):
    """Renders a task as ``⣿⣿⣿⣦⣀⣀⣀  9/20 [00:07, 1.40 pages/s]``.

    The time remaining (``<00:03`` after the elapsed time) shows only when
    ``exact_total`` is set. A crawl's total is the --limit, an upper bound the site may
    never reach, so a countdown to it would be wrong.
    """

    def __init__(self, unit: str, exact_total: bool, width: int = 30):
        super().__init__()
        self.unit = unit
        self.exact_total = exact_total
        self.width = width

    def render(self, task: Task) -> Text:
        total = task.total or 0
        fraction = min(task.completed / total, 1.0) if total else 0.0
        timing = _clock(task.elapsed or 0)
        if self.exact_total and task.time_remaining is not None:
            timing += f"<{_clock(task.time_remaining)}"
        rate = f"{task.speed:.2f}" if task.speed else "?"

        return Text.assemble(
            _dots(fraction, self.width),
            "  ",
            (f"{int(task.completed)}/{int(total)}", "green"),
            (f" [{timing}, {rate} {self.unit}/s]", "dim"),
        )


class _Recent:
    """The last few results, redrawn under the progress bar as new ones arrive."""

    def __init__(self):
        self.lines: deque = deque(maxlen=RECENT_RESULTS)

    def __rich__(self) -> Group:
        return Group(*self.lines)


class Display:
    """Live progress when stderr is a terminal.

    By default the bar has the last few results under it, cleared at the end, so a long
    crawl does not flood the terminal; ``every_result`` (-v) prints each one for good
    instead. Off a terminal, or with ``quiet``, it stays silent apart from the summary
    and errors, so logs captured by a scheduler or CI hold only what matters.
    """

    def __init__(self, quiet: bool, every_result: bool):
        self.live = console.is_terminal and not quiet
        self.quiet = quiet
        self.show_items = every_result and self.live
        self.started = time.monotonic()
        self._progress: Optional[Progress] = None
        self._recent = _Recent()
        self._task = None

    @contextmanager
    def track(
        self,
        description: str,
        total: Optional[int],
        unit: str = "pages",
        exact_total: bool = False,
    ) -> Iterator["Display"]:
        if not self.live:
            yield self
            return

        if total is None:
            # Nothing to count against (sitemap): a spinner says it is working.
            columns = [
                SpinnerColumn(),
                TextColumn("[bold]{task.description}"),
                TimeElapsedColumn(),
            ]
        else:
            columns = [
                TextColumn("[bold]{task.description}"),
                DotBarColumn(unit, exact_total),
            ]

        progress = Progress(*columns, console=console)
        self._task = progress.add_task(description, total=total)
        body = Group(progress, self._recent)
        with Live(body, console=console, transient=True, refresh_per_second=10):
            self._progress = progress
            try:
                yield self
            finally:
                self._progress = None

    def advance(self, line: Optional[str] = None) -> None:
        if self._progress is None:
            return
        self._progress.advance(self._task)
        if not line:
            return
        if self.show_items:
            console.print(line)
        else:
            self._recent.lines.append(line)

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
    if item.get("error") is not None:
        return f"[red]✗[/] [cyan]{escape(url)}[/]  [dim]{escape(str(item['error']))}[/]"
    title = item.get("title") or ""
    body = item.get("text") or item.get("data") or ""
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
