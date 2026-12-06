"""Crawl and scrape settings.

``MAX_TIMEOUT`` is the most seconds a page load may take; a larger timeout is read as
milliseconds.
"""

from dataclasses import dataclass, field
from typing import List, Literal, Optional, Type

from pydantic import BaseModel

from ..proxy.proxy import Proxy
from .browser import Browser
from .llm import LLM

CONTENTS = ("article", "page")

MAX_TIMEOUT = 600


@dataclass(kw_only=True)
class Settings:
    """What both engines share: what to keep from each page, the LLM, and how to fetch.

    ``Crawler`` and ``Scraper`` take the same ``Settings``. Which pages a crawl visits
    is an argument of the crawl, ``crawler.run(url, max_pages=...)``, not a setting.

    Attributes:
        content (Literal["article", "page"]): Which text each result holds.
            ``"article"`` is the page's main text, found by trafilatura; a page with
            no article text, such as a product page or a listing, falls back to the
            whole page, and its result says ``"page"``. ``"page"`` is the whole page
            as Markdown.
        strip_links (bool): Whether to leave out link URLs (keeping their text),
            images and page chrome (menus, share buttons, boxes of more stories).
            That also cuts what an LLM reads, and the time it takes, several-fold on
            a news page.
        exclude_selectors (Optional[List[str]]): CSS selectors removed before the
            page is converted, such as ``["nav", ".cookie-banner"]``.
        schema (Optional[Type[BaseModel]]): A Pydantic model the LLM fills in from
            each page's text; the instance comes back under ``"data"``. Needs ``llm``.
        keep_html (bool): Whether each result also carries the rendered HTML, under
            ``"html"``, for ``Extractor`` to read later.
        llm (Optional[LLM]): The model, used by ``schema`` and by a crawl's
            ``Navigator``.
        concurrency (int): Pages loaded at once.
        timeout (float): Seconds a page may take to load. Each retry doubles it.
        retries (int): Attempts after the first, at loading a page and at getting a
            usable answer from the LLM.
        proxies (Optional[List[str]]): Proxy URLs, such as
            ``"http://user:pass@host:8080"``, used in turn. A proxy that keeps failing
            is left out for a while.
        browser (Browser): How the browser loads a page.
        progress (bool): Whether to show progress bars.
    """

    content: Literal["article", "page"] = "article"
    strip_links: bool = False
    exclude_selectors: Optional[List[str]] = None
    schema: Optional[Type[BaseModel]] = None
    keep_html: bool = False

    llm: Optional[LLM] = None

    concurrency: int = 10
    timeout: float = 30
    retries: int = 1
    proxies: Optional[List[str]] = None
    browser: Browser = field(default_factory=Browser)

    progress: bool = False

    def __post_init__(self):
        if self.content not in CONTENTS:
            raise ValueError(
                f'content must be "article" or "page", got {self.content!r}'
            )
        if self.schema is not None:
            if not (
                isinstance(self.schema, type) and issubclass(self.schema, BaseModel)
            ):
                raise ValueError(
                    f"schema must be a Pydantic model class, got {self.schema!r}"
                )
            if self.llm is None:
                raise ValueError(
                    "schema needs llm=: Settings(llm=LLM(...), schema=...)"
                )
        if self.concurrency < 1:
            raise ValueError(f"concurrency must be >= 1, got {self.concurrency}")
        if self.timeout <= 0:
            raise ValueError(f"timeout must be > 0 seconds, got {self.timeout}")
        if self.timeout > MAX_TIMEOUT:
            raise ValueError(
                f"timeout is in seconds; {self.timeout} is over "
                f"{_duration(self.timeout)} (any value over {MAX_TIMEOUT})"
            )
        if self.retries < 0:
            raise ValueError(f"retries must be >= 0, got {self.retries}")
        for url in self.proxies or []:
            Proxy.from_url(url)

    @property
    def timeout_ms(self) -> int:
        """The page-load timeout in milliseconds, as Playwright takes it."""
        return int(self.timeout * 1000)

    @property
    def attempts(self) -> int:
        """Attempts in all: the first, then ``retries`` more."""
        return self.retries + 1


def _duration(seconds: float) -> str:
    hours = seconds / 3600
    if hours >= 1:
        return f"{int(hours)} hour{'s' if hours >= 2 else ''}"
    return f"{int(seconds // 60)} minutes"
