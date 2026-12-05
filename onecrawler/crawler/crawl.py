import asyncio
import contextlib
import logging
import sys
from typing import Any, AsyncGenerator, Callable, List, Optional, Tuple
from urllib.parse import urlparse

from pydantic import BaseModel

from ..browser import GoogleChrome
from ..settings.browser import BrowserSettings
from ..settings.crawler import NO_LIMIT, ScrapingStrategy
from ..settings.simulation import HumanBehaviorSettings
from ..utils.progress import make_progress_bar
from .base import BaseEngine
from .link.helper import (
    human_delay,
    human_mouse_move,
    human_scroll,
    wildcard_link_match,
)
from .navigation import goto
from .navigator import NavigationPlan, Navigator, page_url
from .pool import BrowserPool, BrowserPoolExhausted
from .scheduler import BFScheduler
from .scraper.genai.executor import LLMConfigurationError, LLMStrategy
from .scraper.genai.model import ModelManager
from .scraper.heuristic.script import HeuristicStrategy
from .scraper.markdown.script import MarkdownifyStrategy
from .spider import LinkSpider, redirected_origin

logger = logging.getLogger(__name__)


class CrawlerRuntime:
    """Runs one breadth-first crawl of a single site to completion.

    A ``CrawlerRuntime`` is a short-lived, single-use worker pool: it owns a
    :class:`BFScheduler` (the URL queue), a :class:`BrowserPool` (pages to navigate
    with), a :class:`LinkSpider` (link discovery), and a scraping strategy (content
    extraction). ``concurrency`` workers pull URLs from the scheduler, navigate to each,
    extract its content, and feed newly discovered same-origin links back into the
    scheduler — until either ``max_links`` pages have been collected or the site runs
    out of links.

    Call :meth:`run` to crawl to completion and get back a list of extracted content
    dicts, or :meth:`stream` to get an async generator that yields each content dict as
    soon as it's extracted.

    A single instance is meant to be used for exactly one crawl; create a new
    ``CrawlerRuntime`` (via ``Crawler._create_runtime``) per crawl.
    """

    def __init__(
        self,
        scheduler: BFScheduler,
        pool: BrowserPool,
        spider: LinkSpider,
        base_prefix: str,
        max_links: int,
        strategy: Optional[Any] = None,
        human_behavior_settings: Optional[HumanBehaviorSettings] = None,
        include_pattern: Optional[List[str]] = None,
        exclude_pattern: Optional[List[str]] = None,
        enable_human_behaviors: bool = False,
        concurrency: int = 5,
        streaming: bool = False,
        content_filter: Optional[Callable[[dict], bool]] = None,
        keep_html: bool = False,
        navigator: Optional[Navigator] = None,
        listing_pages: Optional[Tuple[int, int]] = None,
        wait_until: Optional[str] = None,
        timeout: Optional[int] = None,
        settle_delay: int = 0,
        show_progress: bool = True,
        max_retries: int = 1,
        retry_delay: float = 0,
        *args,
        **kwargs,
    ):
        browser_settings = BrowserSettings()
        self.scheduler = scheduler
        self.pool = pool
        self.spider = spider
        if strategy is None:
            raise ValueError(
                "PipelineRuntime requires an initialized scraping strategy"
            )
        self.strategy = strategy

        self.base_prefix = base_prefix
        self.max_links = max_links
        self.include_pattern = include_pattern
        self.exclude_pattern = exclude_pattern
        self.enable_human_behaviors = enable_human_behaviors
        self.human_behavior_settings = human_behavior_settings
        self.concurrency = concurrency

        self.stop_event = asyncio.Event()

        self.results = []
        self.content = []
        self.results_set = set()
        self.lock = asyncio.Lock()
        self.stream_queue = asyncio.Queue(maxsize=1000)
        self.streaming = streaming
        self.wait_until = wait_until or browser_settings.wait_until
        self.timeout = timeout or browser_settings.timeout
        self.settle_delay = settle_delay
        self.show_progress = show_progress
        self.max_retries = max(max_retries, 1)
        self.retry_delay = retry_delay

        self._active_workers = 0
        self._active_lock = asyncio.Lock()

        self.content_filter = content_filter
        self.keep_html = keep_html
        self.navigator = navigator
        # With a navigator: keep items only from these pages of the start listing,
        # counted along its next-page links and "load more" clicks.
        self.listing_pages = listing_pages
        self._page_numbers: dict[str, int] = {}
        # What a queued URL is, under a navigator: "item" pages are kept as they
        # are, "listing" pages are planned. The start page has no role.
        self._roles: dict[str, str] = {}
        self._fatal_error: Optional[BaseException] = None
        self._link_allowed_cache: dict = {}
        self._origin_settled = False

    async def _next_url(self) -> Optional[str]:
        """Pulls the next URL from the scheduler, tracking active-worker count.

        Returns None if there is currently no URL to process (which may or may not mean
        the crawl is finished).
        """
        url = await self.scheduler.next()
        async with self._active_lock:
            if url is None:
                if self._active_workers == 0 and not await self.scheduler.has_next():
                    self.stop_event.set()
            else:
                self._active_workers += 1
        return url

    async def _release_worker_slot(self):
        async with self._active_lock:
            self._active_workers -= 1

    async def _acquire_page(self, url: str):
        """Acquires a page from the pool, or returns None if this attempt should be
        skipped.

        Raises if the pool is permanently exhausted.
        """
        try:
            return await self.pool.acquire()
        except BrowserPoolExhausted as e:
            logger.error("Browser pool permanently exhausted; aborting crawl: %s", e)
            self._fatal_error = e
            self.stop_event.set()
            raise
        except Exception as e:
            logger.warning("Failed to acquire page for %s: %s", url, e)
            return None

    async def _simulate_human_behavior_before_parse(self, page):
        await human_delay(
            self.human_behavior_settings.min_delay,
            self.human_behavior_settings.max_delay,
        )
        await human_scroll(page, max_scrolls=self.human_behavior_settings.max_scrolls)

    async def _simulate_human_behavior_after_parse(self, page):
        s = self.human_behavior_settings
        await human_mouse_move(
            page,
            min_mouse_moves=s.min_mouse_moves,
            max_mouse_moves=s.max_mouse_moves,
            mouse_width=s.mouse_width,
            mouse_height=s.mouse_height,
            min_mouse_steps=s.min_mouse_steps,
            max_mouse_steps=s.max_mouse_steps,
            min_mouse_sleep=s.min_mouse_sleep,
            max_mouse_sleep=s.max_mouse_sleep,
        )

    async def _claim_for_extraction(self, url: str) -> bool:
        """Atomically checks whether url still needs extracting, and if so marks it as
        claimed so no other worker duplicates the work."""

        async with self.lock:
            should_extract = (
                not self.stop_event.is_set() and url not in self.results_set
            )
            if should_extract:
                self.results_set.add(url)
        return should_extract

    async def _record_content(self, url: str, content: dict) -> bool:
        """Stores extracted content if under max_links.

        Returns True if it was appended (and thus should be streamed/logged).
        """

        async with self.lock:
            appended = len(self.results) < self.max_links
            if appended:
                self.results.append(url)
                self.content.append(content)
            if len(self.results) >= self.max_links:
                self.stop_event.set()
        return appended

    async def _extract_and_store(self, url: str, page):
        if not await self._claim_for_extraction(url):
            return

        try:
            html = await page.content()
            content = await self.strategy.extract(url, html=html)
        except LLMConfigurationError:
            raise
        except Exception as e:
            logger.warning("Error extracting content for %s: %s", url, e)
            return

        if content is None:
            logger.debug("Content extraction returned None for %s", url)
            return

        if isinstance(content, dict):
            content["url"] = url
        elif isinstance(content, BaseModel):
            # The same shape Scraper gives a GenAI result, so code reading one reads
            # the other.
            content = {"url": url, "result": content}
        else:
            content = {"text": content, "url": url}

        if self.keep_html:
            content["html"] = html

        if self.content_filter is not None and not self.content_filter(content):
            logger.debug("Content did not pass filter for %s", url)
            return

        if not await self._record_content(url, content):
            return

        if self.streaming:
            await self.stream_queue.put(content)
        logger.debug(
            "Discovered %s/%s links; link=%s", len(self.results), self.max_links, url
        )

    def _link_allowed(self, link: str) -> bool:
        cached = self._link_allowed_cache.get(link)
        if cached is not None:
            return cached

        allowed = self._compute_link_allowed(link)
        self._link_allowed_cache[link] = allowed
        return allowed

    def _compute_link_allowed(self, link: str) -> bool:
        # LinkSpider.parse() already restricts links to the same origin
        # before they ever reach here, so no origin check is needed.
        if self.include_pattern and not wildcard_link_match(
            link, self.base_prefix, self.include_pattern
        ):
            return False
        if self.exclude_pattern and wildcard_link_match(
            link, self.base_prefix, self.exclude_pattern
        ):
            return False
        return True

    async def _schedule_links(self, links):
        for link in links:
            if self.stop_event.is_set():
                break
            if not self._link_allowed(link):
                continue
            await self.scheduler.add(link)

    def _settle_origin(self, final_url: str) -> None:
        """Re-anchors the crawl on the origin the first page actually landed on.

        A seed that redirects — an apex domain sent to its ``www`` host, say — would
        otherwise leave every link on the landing page looking cross-origin, and every
        include/exclude pattern unmatchable, since those are tested against
        ``base_prefix``. The crawl would stop after that one page.
        """
        self._origin_settled = True
        origin = redirected_origin(self.base_prefix, final_url)
        if origin is None:
            return

        logger.info(
            "%s redirected to %s; crawling that origin", self.base_prefix, origin
        )
        self.base_prefix = origin
        self.spider.retarget(origin)
        self._link_allowed_cache.clear()

    async def _process_url(self, url: str, page):
        loaded = await self._load(url, page)
        if loaded is None:
            return
        try:
            await self._use_page(url, loaded)
        finally:
            if loaded is not page:
                # A page opened for a retry; the pool's own page is released by the
                # worker.
                with contextlib.suppress(Exception):
                    await loaded.close()

    async def _use_page(self, url: str, page):
        if page.url and page.url != url:
            await self.scheduler.mark_visited(page.url)

        if not self._origin_settled:
            self._settle_origin(page.url)

        if self.navigator is not None:
            await self._navigate(url, page)
        else:
            await self._follow_every_link(url, page)

    async def _load(self, url: str, page):
        """Loads ``url``, trying again with twice the time after a load that failed, as
        a slow site's page often does at the first try; ``max_retries`` loads in all.

        With several proxies, a load is tried again through the next one, on a page of
        its own: a dead or blocked proxy fails every try. Returns the page that loaded,
        or None.
        """
        browser = getattr(self.pool, "browser", None)
        pool_page = page
        timeout = self.timeout
        for attempt in range(1, self.max_retries + 1):
            try:
                await goto(
                    page,
                    url,
                    wait_until=self.wait_until,
                    timeout=timeout,
                    settle_delay=self.settle_delay,
                )
                self._report(browser, page, loaded=True)
                return page
            except Exception as e:
                self._report(browser, page, loaded=False)
                if attempt == self.max_retries:
                    logger.warning("Failed to load %s: %s", url, e)
                    if page is not pool_page:
                        await self._close_retry_page(page)
                    return None
                timeout *= 2
                logger.info(
                    "Loading %s failed; trying again with %d s: %s",
                    url,
                    timeout // 1000,
                    str(e).splitlines()[0],
                )
                await asyncio.sleep(self.retry_delay)
                fresh = await self._page_for_retry(browser)
                if fresh is not None:
                    if page is not pool_page:
                        await self._close_retry_page(page)
                    page = fresh
        return None

    @staticmethod
    def _report(browser, page, loaded: bool) -> None:
        if browser is not None and hasattr(browser, "report"):
            browser.report(page, loaded)

    @staticmethod
    async def _page_for_retry(browser):
        """A page through the next proxy, or None to retry on the same page."""
        if not getattr(browser, "rotates_proxies", False):
            return None
        try:
            return await browser.new_page()
        except Exception as e:
            logger.debug("No page through another proxy (%s); retrying as before", e)
            return None

    @staticmethod
    async def _close_retry_page(page) -> None:
        with contextlib.suppress(Exception):
            await page.close()

    async def _follow_every_link(self, url: str, page):
        if self.enable_human_behaviors:
            await self._simulate_human_behavior_before_parse(page)

        links = await self.spider.parse(page)

        if self.enable_human_behaviors:
            await self._simulate_human_behavior_after_parse(page)

        await self._extract_and_store(url, page)
        await self._schedule_links(links)

    async def _navigate(self, url: str, page):
        """Keeps an item page; follows a listing page by the model's plan for it."""
        role = self._roles.get(url)
        # Scrolling an infinite list loads its next pages into this one, and a page
        # range counts this page as a single page.
        if self.enable_human_behaviors and (role == "item" or not self.listing_pages):
            await self._simulate_human_behavior_before_parse(page)

        if role == "item":
            await self._extract_and_store(url, page)
            return

        number = self._page_numbers.get(url, 1)
        if self.listing_pages:
            # Click through to the last page wanted, however many items that takes.
            visit = await self.navigator.visit(
                page,
                url,
                self.spider.same_origin,
                wanted=sys.maxsize,
                max_clicks=max(self.listing_pages[1] - number, 0),
            )
        else:
            visit = await self.navigator.visit(
                page, url, self.spider.same_origin, wanted=self.max_links
            )
        if visit is None or visit.kind == "other":
            # Only the start page has no role: with no plan for it, the crawl would
            # end there.
            if role is None and self.listing_pages:
                # Every link would bring the whole site, not the pages asked for.
                logger.error(
                    "No crawl plan for %s, so pages %d to %d of its list cannot be "
                    "found; stopping",
                    url,
                    *self.listing_pages,
                )
                return
            if role is None:
                logger.warning(
                    "No crawl plan for %s; following every link instead", url
                )
                self.navigator = None
                await self._follow_every_link(url, page)
            return

        if visit.kind == "content":
            await self._extract_and_store(url, page)
            return

        if self.listing_pages:
            await self._follow_page_range(url, visit, number)
            return

        # Items go first: they are the results, the listings only lead to more.
        await self._schedule_with_role(visit.items, "item", priority=True)
        await self._schedule_with_role(visit.pages, "listing")

    async def _follow_page_range(self, url: str, visit, number: int):
        """Keeps the items on the wanted pages of the start listing and follows its next
        page until the last one; its sub-sections are other lists, left out.

        A list whose page URLs carry the page number is entered at the first page
        wanted, not walked to it.
        """
        first, last = self.listing_pages
        batches = visit.batches or [visit.items]
        for offset, items in enumerate(batches):
            if first <= number + offset <= last:
                await self._schedule_with_role(items, "item", priority=True)

        following = number + len(batches)
        if following > last:
            return
        if not visit.next_page:
            # The list ends here, or goes on in a way the plan does not know.
            logger.warning(
                'The list at %s shows no next page or "load more" after page %d, so '
                "pages %d to %d cannot all be reached",
                url,
                following - 1,
                max(first, following),
                last,
            )
            return
        targets = visit.next_page
        if following < first and len(batches) == 1:
            jump = page_url(url, visit.next_page[0], number, first)
            if jump is not None:
                logger.info("Going straight to page %d: %s", first, jump)
                targets, following = [jump], first
        for link in targets:
            self._page_numbers.setdefault(link, following)
        await self._schedule_with_role(targets, "listing")

    async def _schedule_with_role(self, links, role: str, priority: bool = False):
        for link in links:
            if self.stop_event.is_set():
                break
            # include/exclude choose which items to keep; the listings that lead to
            # them are followed whatever their path.
            if role == "item" and not self._link_allowed(link):
                continue
            self._roles.setdefault(link, role)
            await self.scheduler.add(link, priority=priority)

    async def worker(self):
        while not self.stop_event.is_set():
            url = await self._next_url()
            if url is None:
                await asyncio.sleep(0.05)
                continue

            try:
                page = await self._acquire_page(url)
            except BrowserPoolExhausted:
                await self._release_worker_slot()
                raise
            if page is None:
                await self._release_worker_slot()
                continue

            try:
                await self._process_url(url, page)
            except asyncio.CancelledError:
                raise
            except LLMConfigurationError as e:
                logger.error("Stopping the crawl: %s", e)
                self._fatal_error = e
                self.stop_event.set()
            except Exception as e:
                logger.warning(
                    "Worker error processing %s: [%s] %s", url, type(e).__name__, e
                )
            finally:
                await self.pool.release(page)
                await self._release_worker_slot()

    def _spawn_workers(self) -> list:
        return [asyncio.create_task(self.worker()) for _ in range(self.concurrency)]

    def _make_progress_bar(self):
        return make_progress_bar(
            total=None if self.max_links >= NO_LIMIT else self.max_links,
            desc="Crawling",
            unit="page",
            show_progress=self.show_progress,
        )

    async def run(self) -> list:
        if self.max_links <= 0:
            return []

        tasks = self._spawn_workers()
        pbar = self._make_progress_bar()

        async def monitor():
            last = 0
            while not all(task.done() for task in tasks):
                async with self.lock:
                    current = len(self.results)
                if current > last:
                    pbar.update(current - last)
                    last = current
                await asyncio.sleep(0.2)
            async with self.lock:
                current = len(self.results)
            if current > last:
                pbar.update(current - last)

        monitor_task = asyncio.create_task(monitor())

        results = await asyncio.gather(*tasks, return_exceptions=True)
        await monitor_task
        pbar.close()

        for result in results:
            if isinstance(result, Exception):
                logger.warning(
                    "Worker task failed: [%s] %s", type(result).__name__, result
                )

        if self._fatal_error is not None:
            raise self._fatal_error

        return self.content

    async def stream(self) -> AsyncGenerator[dict, None]:
        if self.max_links <= 0:
            return

        tasks = self._spawn_workers()
        pbar = self._make_progress_bar()

        try:
            while True:
                try:
                    item = await asyncio.wait_for(
                        self.stream_queue.get(),
                        timeout=0.5,
                    )
                    pbar.update(1)
                    yield item

                except asyncio.TimeoutError:
                    if all(task.done() for task in tasks) and self.stream_queue.empty():
                        break

        finally:
            self.stop_event.set()
            for task in tasks:
                if not task.done():
                    task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in results:
                    if isinstance(result, Exception) and not isinstance(
                        result, asyncio.CancelledError
                    ):
                        logger.warning(
                            "Worker task failed: [%s] %s", type(result).__name__, result
                        )
            pbar.close()

            if self._fatal_error is not None:
                raise self._fatal_error


class Crawler(BaseEngine):
    """Crawls a site and returns all content with no filtering.

    Supports optional proxy configuration via ``Settings.proxy`` for
    anonymised crawling. Acts as the primary crawler entry-point.

    Attributes:
        settings (Settings): Configuration for the crawl.
        strategy (Optional[Any]): The content-extraction strategy in use
            (``HeuristicStrategy`` or ``LLMStrategy``); set on ``start()``.
        browser (Optional[GoogleChrome]): The shared browser instance; set on
            ``start()``.

    Example:
        ```python
        from onecrawler import Crawler, Settings

        async with Crawler(Settings()) as crawler:
            results = await crawler.run("https://example.com")
            print(results)
        ```

        Streaming:

        ```python
        async with Crawler(Settings()) as crawler:
            async for result in crawler.stream("https://example.com"):
                print(result)
        ```
    """

    def __init__(self, settings):
        """Initializes the crawler with the given settings.

        Args:
            settings (Settings): Configuration for the crawl.
        """
        super().__init__()
        self.settings = settings
        self.strategy = None
        self.browser = None
        self.session = None
        self.navigator = None
        self.logger.info("Crawler initialized")

    async def start(self):
        """Starts the browser and initializes the configured scraping strategy.

        Raises:
            ValueError: If ``scraping_strategy`` is ``"genai"`` but
                ``settings.genai`` is not configured, or an unknown strategy
                is requested.
        """
        self._closed = False

        scraping_strategy = getattr(
            self.settings, "scraping_strategy", ScrapingStrategy.HEURISTIC
        )
        if not isinstance(scraping_strategy, str):
            scraping_strategy = ScrapingStrategy.HEURISTIC

        if scraping_strategy == ScrapingStrategy.GENAI:
            if not getattr(self.settings, "genai", None):
                raise ValueError("GenAI settings is required for GenAI strategy")
        elif scraping_strategy not in (
            ScrapingStrategy.HEURISTIC,
            ScrapingStrategy.MARKDOWNIFY,
        ):
            raise ValueError(f"Unknown strategy: {scraping_strategy}")

        self.browser = GoogleChrome(
            self.settings.browser_settings,
            proxy_pool=self.settings.create_proxy_pool(),
        )
        await self.browser.start()

        if scraping_strategy == ScrapingStrategy.HEURISTIC:
            strategy = HeuristicStrategy(
                settings=self.settings,
                browser=self.browser,
            )
        elif scraping_strategy == ScrapingStrategy.MARKDOWNIFY:
            strategy = MarkdownifyStrategy(
                settings=self.settings,
                browser=self.browser,
            )
        else:
            strategy = LLMStrategy(
                provider=self.settings.genai.provider,
                model_name=self.settings.genai.model_name,
                max_retries=self.settings.max_retries,
                api_key=self.settings.genai.api_key,
                base_url=self.settings.genai.base_url,
                output_schema=self.settings.genai.output_schema,
                provider_kwargs=self.settings.genai.provider_kwargs,
                timeout=self.settings.genai.timeout,
                think=self.settings.genai.think,
                exclude_selectors=self.settings.exclude_selectors,
                strip_links=self.settings.strip_links,
                browser=self.browser,
            )
            await strategy.initialize()

        self.strategy = strategy
        self.navigator = self._make_navigator()

    def _make_navigator(self) -> Optional[Navigator]:
        llm = getattr(self.settings, "navigator", None)
        if llm is None:
            return None
        return Navigator(
            ModelManager(
                schema=NavigationPlan,
                model_provider=llm.provider,
                model_name=llm.model_name,
                api_key=llm.api_key,
                base_url=llm.base_url,
                provider_kwargs=llm.provider_kwargs,
                timeout=llm.timeout,
                think=llm.think,
            ),
            max_load_more=self.settings.max_load_more,
        )

    async def close(self):
        """Closes the scraping strategy, the navigator's model client and the
        browser."""
        if self.strategy:
            await self.strategy.close()

        if self.navigator:
            logger.info("AI navigation: %s", self.navigator.summary())
            await self.navigator.llm.close()

        if self.browser:
            await self.browser.close()

    async def _create_runtime(
        self,
        url: str,
        streaming: bool = False,
        content_filter: Optional[Callable[[dict], bool]] = None,
    ) -> Tuple[CrawlerRuntime, BrowserPool]:
        parsed = urlparse(url)
        base_prefix = f"{parsed.scheme}://{parsed.netloc}"

        scheduler = BFScheduler(url)
        spider = LinkSpider(base_prefix)
        pool = BrowserPool(self.browser, self.settings.concurrency)
        await pool.init()

        runtime = CrawlerRuntime(
            scheduler=scheduler,
            pool=pool,
            spider=spider,
            strategy=self.strategy,
            base_prefix=base_prefix,
            max_links=self.settings.link_extraction_limit,
            include_pattern=self.settings.include_link_patterns,
            exclude_pattern=self.settings.exclude_link_patterns,
            enable_human_behaviors=self.settings.human_behavior_settings is not None,
            human_behavior_settings=self.settings.human_behavior_settings,
            concurrency=self.settings.concurrency,
            streaming=streaming,
            content_filter=content_filter,
            keep_html=self.settings.keep_html,
            navigator=self.navigator,
            listing_pages=self.settings.listing_pages,
            wait_until=self.settings.browser_settings.wait_until,
            timeout=self.settings.browser_settings.timeout,
            settle_delay=self.settings.browser_settings.settle_delay,
            show_progress=self.settings.show_progress,
            max_retries=self.settings.max_retries,
            retry_delay=self.settings.retry_delay,
        )
        return runtime, pool

    async def run(self, url: str, filters=None) -> list[dict]:
        """Crawls ``url`` and collects all extracted content.

        Args:
            url (str): The starting URL; the crawl stays within its origin.
            filters (Optional[Callable[[dict], bool]]): Predicate applied to
                each extracted content dict post-extraction, pre-collection;
                items failing it are dropped. See ``onecrawler.filters``.

        Returns:
            list[dict]: Extracted content dicts, each including its source
            ``url``.
        """
        self._ensure_open()
        runtime, pool = await self._create_runtime(url, content_filter=filters)
        try:
            return await runtime.run()
        finally:
            await pool.close()

    async def stream(self, url: str, filters=None) -> AsyncGenerator[dict, None]:
        """Crawls ``url``, yielding extracted content dicts as they arrive.

        Args:
            url (str): The starting URL; the crawl stays within its origin.
            filters (Optional[Callable[[dict], bool]]): Predicate applied to
                each extracted content dict post-extraction, pre-yield; items
                failing it are dropped. See ``onecrawler.filters``.

        Yields:
            dict: An extracted content dict, including its source ``url``.
        """
        self._ensure_open()
        runtime, pool = await self._create_runtime(
            url, streaming=True, content_filter=filters
        )
        try:
            async for item in runtime.stream():
                yield item
        finally:
            await pool.close()
