import asyncio
from collections.abc import AsyncGenerator
from typing import Literal
from urllib.parse import urlparse

from playwright.async_api import Error as PlaywrightError

from ..browser import GoogleChrome, close_quietly
from ..proxy.pool import ProxyPool
from ..settings.crawler import Settings
from ..utils.progress import make_progress_bar
from .base import BaseEngine
from .link.deep import BFSRuntime
from .link.helper import act_human_before_parse
from .link.shallow import extract_url_from_current_page
from .navigation import PageLoader, PageStatusError, reason
from .pool import BrowserPool
from .scheduler import BFScheduler
from .scope import DEFAULT_MAX_PAGES, check_scope
from .scraper.genai.calls import LLMConfigurationError
from .scraper.reader import PageReader, failed_result
from .spider import LinkSpider

Urls = str | list[str]


def start_browser(settings: Settings) -> GoogleChrome:
    """The browser every engine loads pages with, as ``settings`` describe it."""
    return GoogleChrome(
        settings.browser,
        proxy_pool=ProxyPool.from_urls(settings.proxies),
        timeout_ms=settings.timeout_ms,
    )


class ReadingEngine(BaseEngine):
    """An engine that loads pages in a browser and reads each into a result."""

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.browser: GoogleChrome | None = None
        self.reader: PageReader | None = None

    async def start(self):
        """Starts the browser, and the LLM client when a schema is set."""
        self._closed = False
        self.reader = PageReader(self.settings)
        self.browser = start_browser(self.settings)
        await self.browser.start()

    async def close(self):
        """Closes the LLM client and the browser."""
        if self.reader:
            await self.reader.close()
        if self.browser:
            await self.browser.close()


class Scraper(ReadingEngine):
    """Reads the pages you name, and only those.

    Each page gives one result with the same keys whatever the settings: ``url``,
    ``title``, ``author``, ``date``, ``content``, ``text``, ``data`` and ``error``,
    each None where it does not apply. A page that fails says why under ``"error"``,
    so a run never stops on one bad page.

    Example:
        ```python
        from onecrawler import Scraper, Settings

        async with Scraper(Settings()) as scraper:
            pages = await scraper.run(["https://example.com/a", "https://example.com/b"])
        ```
    """

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.semaphore = asyncio.Semaphore(settings.concurrency)

    async def stream(self, urls: Urls) -> AsyncGenerator[dict, None]:
        """Yields each page's result as it is done, in the order they finish.

        Args:
            urls: One URL or a list of them.

        Raises:
            LLMConfigurationError: When the LLM provider refuses the key, model or
                URL; every page would fail alike, so the run stops.
        """
        self._ensure_open()
        urls = [urls] if isinstance(urls, str) else list(urls)
        tasks = [asyncio.create_task(self._scrape(url)) for url in urls]

        with make_progress_bar(
            total=len(tasks),
            desc="Scraping",
            unit="url",
            show_progress=self.settings.progress,
        ) as pbar:
            try:
                for task in asyncio.as_completed(tasks):
                    yield await task
                    pbar.update(1)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def run(self, urls: Urls) -> list[dict]:
        """Reads every page; results come back in the order of ``urls``.

        Args:
            urls: One URL or a list of them; one URL gives a list of one.

        Raises:
            LLMConfigurationError: As ``stream``.
        """
        urls = [urls] if isinstance(urls, str) else list(urls)
        results = [result async for result in self.stream(urls)]
        order = {url: index for index, url in reversed(list(enumerate(urls)))}
        return sorted(results, key=lambda result: order[result["url"]])

    async def _scrape(self, url: str) -> dict:
        async with self.semaphore:
            try:
                html = await self._load(url)
            except (PageStatusError, PlaywrightError) as exc:
                self.logger.warning("Could not load %s: %s", url, reason(exc))
                return failed_result(url, f"Could not load the page: {reason(exc)}")

            try:
                result = await self.reader.read(url, html)
            except LLMConfigurationError:
                raise
            except Exception as exc:
                self.logger.warning(
                    "Could not read %s: %s", url, reason(exc), exc_info=True
                )
                return failed_result(url, f"Could not read the page: {reason(exc)}")

        if self.settings.keep_html:
            result["html"] = html
        return result

    async def _load(self, url: str) -> str:
        """The page's rendered HTML, each try on a page of its own, so through the next
        proxy too.

        Raises:
            Exception: The last load's error, when no load worked.
        """
        loader = PageLoader(
            self.settings.attempts,
            self.settings.timeout_ms,
            self.settings.browser.wait_until,
            self.settings.browser.settle,
            self.browser.report,
        )

        async def open_page(previous):
            if previous is not None:
                await close_quietly(previous)
            return await self.browser.new_page()

        page = await loader.load(url, open_page, close_quietly)
        try:
            if self.settings.browser.human:
                await act_human_before_parse(page)
            return await page.content()
        finally:
            await close_quietly(page)


class LinkExtractor(BaseEngine):
    """Finds a site's links without reading the pages.

    Example:
        ```python
        from onecrawler import LinkExtractor, Settings

        async with LinkExtractor(Settings()) as links:
            urls = await links.run("https://example.com", max_pages=100)
        ```
    """

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.browser: GoogleChrome | None = None

    async def start(self):
        """Starts the browser."""
        self._closed = False
        self.browser = start_browser(self.settings)
        await self.browser.start()

    async def close(self):
        """Closes the browser."""
        if self.browser:
            await self.browser.close()

    async def run(
        self,
        url: str,
        *,
        max_pages: int | None = DEFAULT_MAX_PAGES,
        follow: Literal["site", "page"] = "site",
        include_urls: list[str] | None = None,
        exclude_urls: list[str] | None = None,
    ) -> list[str]:
        """Finds the links of ``url``'s site.

        Args:
            url: Where to start.
            max_pages: Links to find, at most; None for no cap.
            follow: ``"site"`` follows links across the site; ``"page"`` takes only
                the start page's links.
            include_urls: Keep only links whose path matches one of these patterns,
                such as ``["/news/*"]``.
            exclude_urls: Leave out links whose path matches one of these.

        Returns:
            The links found, as absolute URLs.
        """
        self._ensure_open()
        max_pages = check_scope(
            max_pages, follow, include_urls=include_urls, exclude_urls=exclude_urls
        )
        if follow == "page":
            return await extract_url_from_current_page(
                url=url,
                browser=self.browser,
                include_urls=include_urls,
                exclude_urls=exclude_urls,
                max_links=max_pages,
            )
        return [
            link
            async for link in self.stream(
                url,
                max_pages=max_pages,
                include_urls=include_urls,
                exclude_urls=exclude_urls,
            )
        ]

    async def stream(
        self,
        url: str,
        *,
        max_pages: int | None = DEFAULT_MAX_PAGES,
        include_urls: list[str] | None = None,
        exclude_urls: list[str] | None = None,
    ) -> AsyncGenerator[str, None]:
        """Yields the links of ``url``'s site as they are found, following links across
        the site; arguments as ``run``."""
        self._ensure_open()
        max_pages = check_scope(
            max_pages, "site", include_urls=include_urls, exclude_urls=exclude_urls
        )

        parsed = urlparse(url)
        base_prefix = f"{parsed.scheme}://{parsed.netloc}"
        pool = BrowserPool(self.browser, self.settings.concurrency)
        await pool.init()

        runtime = BFSRuntime(
            scheduler=BFScheduler(url),
            pool=pool,
            spider=LinkSpider(base_prefix),
            base_prefix=base_prefix,
            max_links=max_pages,
            include_urls=include_urls,
            exclude_urls=exclude_urls,
            human=self.settings.browser.human,
            concurrency=self.settings.concurrency,
            streaming=True,
            wait_until=self.settings.browser.wait_until,
            timeout=self.settings.timeout_ms,
            show_progress=self.settings.progress,
        )
        try:
            async for link in runtime.stream():
                yield link
        finally:
            await pool.close()
