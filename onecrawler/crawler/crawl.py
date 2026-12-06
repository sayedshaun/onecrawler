import asyncio
import contextlib
import logging
import sys
from dataclasses import replace
from typing import AsyncGenerator, Callable, Dict, List, Literal, Optional, Tuple
from urllib.parse import urlparse

from ..browser import DEFAULT_TIMEOUT_MS, GoogleChrome, close_quietly
from ..settings.crawler import Settings
from ..settings.llm import LLM
from ..settings.navigator import Navigator as NavigatorSettings
from ..filters import AND, by_date
from ..utils.progress import make_progress_bar
from .base import BaseEngine
from .engine import _reason, start_browser
from .link.helper import (
    act_human_after_parse,
    act_human_before_parse,
    wildcard_link_match,
)
from .navigation import PageStatusError, check_status, goto, wait_to_retry
from .navigator import NavigationPlan, Navigator, page_url
from .navigator.goal import Goal, read_goal
from .pool import BrowserPool, BrowserPoolExhausted
from .scheduler import BFScheduler
from .scope import DEFAULT_MAX_PAGES, NO_LIMIT, check_scope
from .scraper.genai.calls import LLMConfigurationError
from .scraper.genai.model import ModelManager
from .scraper.reader import PageReader, failed_result
from .spider import LinkSpider, redirected_origin

logger = logging.getLogger(__name__)


class CrawlerRuntime:
    """Runs one breadth-first crawl of a single site to completion.

    A ``CrawlerRuntime`` is a short-lived, single-use worker pool: it owns a
    :class:`BFScheduler` (the URL queue), a :class:`BrowserPool` (pages to navigate
    with), a :class:`LinkSpider` (link discovery), and a :class:`PageReader` (each
    page's result). ``concurrency`` workers pull URLs from the scheduler, navigate to
    each, extract its content, and feed newly discovered same-origin links back into the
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
        reader: Optional[PageReader] = None,
        include_pattern: Optional[List[str]] = None,
        exclude_pattern: Optional[List[str]] = None,
        human: bool = False,
        concurrency: int = 5,
        streaming: bool = False,
        content_filter: Optional[Callable[[dict], bool]] = None,
        keep_html: bool = False,
        navigator: Optional[Navigator] = None,
        listing_pages: Optional[Tuple[int, int]] = None,
        wait_until: Optional[str] = None,
        timeout: Optional[int] = None,
        settle: float = 0,
        show_progress: bool = True,
        attempts: int = 1,
        start_page_only: bool = False,
    ):
        self.scheduler = scheduler
        self.pool = pool
        self.spider = spider
        if reader is None:
            raise ValueError("CrawlerRuntime requires a PageReader")
        self.reader = reader

        self.base_prefix = base_prefix
        self.max_links = max_links
        self.include_pattern = include_pattern
        self.exclude_pattern = exclude_pattern
        self.human = human
        self.concurrency = concurrency

        self.stop_event = asyncio.Event()

        self.results = []
        self.content = []
        self.results_set = set()
        self.lock = asyncio.Lock()
        self.stream_queue = asyncio.Queue(maxsize=1000)
        self.streaming = streaming
        self.wait_until = wait_until or "domcontentloaded"
        self.timeout = timeout or DEFAULT_TIMEOUT_MS
        self.settle = settle
        self.show_progress = show_progress
        self.attempts = max(attempts, 1)
        # Follow only the start page's links, which is the first page read.
        self.start_page_only = start_page_only
        self._links_followed = False

        self._active_workers = 0
        self._active_lock = asyncio.Lock()

        self.content_filter = content_filter
        self.keep_html = keep_html
        self.navigator = navigator
        # The navigator stays here when the crawl falls back to following every link.
        self.planned_by = navigator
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
        """Stores a page's result if under max_links.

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

    async def _record_failure(self, result: dict) -> None:
        """Hands on a page that failed, so the caller sees why; it counts toward no cap,
        and no filter judges it."""

        async with self.lock:
            if self.stop_event.is_set():
                return
            self.content.append(result)
        if self.streaming:
            await self.stream_queue.put(result)

    async def _extract_and_store(self, url: str, page):
        if not await self._claim_for_extraction(url):
            return

        html = None
        try:
            html = await page.content()
            content = await self.reader.read(url, html)
        except LLMConfigurationError:
            raise
        except Exception as e:
            logger.warning("Could not read %s: %s", url, e)
            content = failed_result(url, f"Could not read the page: {_reason(e)}")

        if self.keep_html and html is not None:
            content["html"] = html

        if content["error"] is not None:
            await self._record_failure(content)
            return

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
        if self.start_page_only:
            if self._links_followed:
                return
            self._links_followed = True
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
        if isinstance(loaded, BaseException):
            await self._record_failure(
                failed_result(url, f"Could not load the page: {_reason(loaded)}")
            )
            return
        try:
            await self._use_page(url, loaded)
        finally:
            if loaded is not page:
                # A page opened for a retry; the pool's own page is released by the
                # worker.
                await close_quietly(loaded)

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
        a slow site's page often does at the first try; ``attempts`` loads in all.

        With several proxies, a load is tried again through the next one, on a page of
        its own: a dead or blocked proxy fails every try. Returns the page that loaded,
        or the last load's error.
        """
        browser = getattr(self.pool, "browser", None)
        pool_page = page
        timeout = self.timeout
        for attempt in range(1, self.attempts + 1):
            try:
                response = await goto(
                    page,
                    url,
                    wait_until=self.wait_until,
                    timeout=timeout,
                    settle=self.settle,
                )
                self._report(browser, page, loaded=True)
                check_status(response)
                return page
            except PageStatusError as e:
                if e.lasting or attempt == self.attempts:
                    logger.info("Leaving out %s: %s", url, e)
                    if page is not pool_page:
                        await self._close_retry_page(page)
                    return e
                await wait_to_retry(e, url)
            except Exception as e:
                self._report(browser, page, loaded=False)
                if attempt == self.attempts:
                    logger.warning("Failed to load %s: %s", url, _reason(e))
                    if page is not pool_page:
                        await self._close_retry_page(page)
                    return e
                timeout *= 2
                logger.info(
                    "Loading %s failed; trying again with %d s: %s",
                    url,
                    timeout // 1000,
                    _reason(e),
                )
                fresh = await self._page_for_retry(browser)
                if fresh is not None:
                    if page is not pool_page:
                        await self._close_retry_page(page)
                    page = fresh
        raise AssertionError("unreachable: the last attempt returns")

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
        await close_quietly(page)

    async def _follow_every_link(self, url: str, page):
        if self.human:
            await act_human_before_parse(page)

        links = await self.spider.parse(page)

        if self.human:
            await act_human_after_parse(page)

        await self._extract_and_store(url, page)
        await self._schedule_links(links)

    async def _navigate(self, url: str, page):
        """Keeps an item page; follows a listing page by the model's plan for it."""
        role = self._roles.get(url)
        # Scrolling an infinite list loads its next pages into this one, and a page
        # range counts this page as a single page.
        if self.human and (role == "item" or not self.listing_pages):
            await act_human_before_parse(page)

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
                stop=self.stop_event,
            )
        else:
            visit = await self.navigator.visit(
                page,
                url,
                self.spider.same_origin,
                wanted=max(self.max_links - len(self.results), 1),
                stop=self.stop_event,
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
            topic = self.navigator.topic
            if role is None and topic:
                logger.error(
                    "No crawl plan for %s, so items about %r cannot be chosen from "
                    "its list; stopping",
                    url,
                    topic,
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
                    if item["error"] is None:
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
    """Crawls a site from a start URL and reads each page it keeps.

    Results have the same keys as ``Scraper``'s. Which pages a crawl visits is given
    to ``run()`` or ``stream()``, so one ``Settings`` serves every crawl and scrape.

    Example:
        ```python
        from onecrawler import Crawler, Settings

        async with Crawler(Settings()) as crawler:
            pages = await crawler.run("https://example.com", max_pages=100)
        ```
    """

    def __init__(self, settings: Settings):
        super().__init__()
        self.settings = settings
        self.browser: Optional[GoogleChrome] = None
        self.reader: Optional[PageReader] = None
        # One planning client per LLM, kept for every run of this crawler.
        self._planners: Dict[int, Tuple[LLM, ModelManager]] = {}

    async def start(self):
        """Starts the browser, and the LLM client when a schema is set."""
        self._closed = False
        self.reader = PageReader(self.settings)
        self.browser = start_browser(self.settings)
        await self.browser.start()

    async def close(self):
        """Closes the LLM clients and the browser."""
        if self.reader:
            await self.reader.close()
        for _, planner in self._planners.values():
            await planner.close()
        self._planners.clear()
        if self.browser:
            await self.browser.close()

    async def run(
        self,
        url: str,
        *,
        max_pages: Optional[int] = DEFAULT_MAX_PAGES,
        follow: Literal["site", "page"] = "site",
        include_urls: Optional[List[str]] = None,
        exclude_urls: Optional[List[str]] = None,
        navigator: Optional[NavigatorSettings] = None,
        filters: Optional[Callable[[dict], bool]] = None,
    ) -> List[dict]:
        """Crawls from ``url`` and returns every result.

        Args:
            url: Where to start; the crawl stays on its site.
            max_pages: Pages to keep, at most; None for no cap. Left out, it is
                50, or every page of ``navigator``'s page range.
            follow: ``"site"`` follows links across the site; ``"page"`` reads only
                the start page's links.
            include_urls: Keep only pages whose path matches one of these patterns,
                such as ``["/news/*"]``.
            exclude_urls: Leave out pages whose path matches one of these.
            navigator: Let its LLM plan the listing pages.
            filters: Keep only results this returns True for; see
                ``onecrawler.filters``. A failed page is kept whatever it says.

        Raises:
            ValueError: When an argument cannot work, before any page loads.
            LLMConfigurationError: When the LLM provider refuses the key, model or URL.
        """
        self._ensure_open()
        runtime, pool = await self._create_runtime(
            url, max_pages, follow, include_urls, exclude_urls, navigator, filters
        )
        try:
            return await runtime.run()
        finally:
            await pool.close()
            _log_navigation(runtime)

    async def stream(
        self,
        url: str,
        *,
        max_pages: Optional[int] = DEFAULT_MAX_PAGES,
        follow: Literal["site", "page"] = "site",
        include_urls: Optional[List[str]] = None,
        exclude_urls: Optional[List[str]] = None,
        navigator: Optional[NavigatorSettings] = None,
        filters: Optional[Callable[[dict], bool]] = None,
    ) -> AsyncGenerator[dict, None]:
        """Crawls from ``url``, yielding each result as it is done; arguments as
        ``run``."""
        self._ensure_open()
        runtime, pool = await self._create_runtime(
            url,
            max_pages,
            follow,
            include_urls,
            exclude_urls,
            navigator,
            filters,
            streaming=True,
        )
        try:
            async for item in runtime.stream():
                yield item
        finally:
            await pool.close()
            _log_navigation(runtime)

    async def _create_runtime(
        self,
        url: str,
        max_pages: Optional[int],
        follow: str,
        include_urls: Optional[List[str]],
        exclude_urls: Optional[List[str]],
        navigator: Optional[NavigatorSettings],
        filters: Optional[Callable[[dict], bool]],
        streaming: bool = False,
    ) -> Tuple[CrawlerRuntime, BrowserPool]:
        check_scope(max_pages, follow, navigator, include_urls, exclude_urls)
        if navigator is not None and follow == "page":
            raise ValueError(
                'follow="page" and navigator cannot go together: the navigator '
                "decides which links to follow"
            )
        goal = Goal()
        if navigator is not None:
            goal = await read_goal(self._planner(navigator.llm), navigator)
            filters = _keep_dates(goal, filters)
        listing_pages = goal.pages
        # The goal may have named pages, which change the cap.
        if listing_pages and navigator.pages is None:
            navigator = replace(navigator, pages=listing_pages)
        max_pages = check_scope(
            max_pages, follow, navigator, include_urls, exclude_urls
        )

        parsed = urlparse(url)
        base_prefix = f"{parsed.scheme}://{parsed.netloc}"
        scheduler = BFScheduler(url)
        pool = BrowserPool(self.browser, self.settings.concurrency)
        await pool.init()

        runtime = CrawlerRuntime(
            scheduler=scheduler,
            pool=pool,
            spider=LinkSpider(base_prefix),
            reader=self.reader,
            base_prefix=base_prefix,
            max_links=max_pages,
            include_pattern=include_urls,
            exclude_pattern=exclude_urls,
            human=self.settings.browser.human,
            concurrency=self.settings.concurrency,
            streaming=streaming,
            content_filter=filters,
            keep_html=self.settings.keep_html,
            navigator=self._navigator(navigator, goal.topic),
            listing_pages=listing_pages,
            wait_until=self.settings.browser.wait_until,
            timeout=self.settings.timeout_ms,
            settle=self.settings.browser.settle,
            show_progress=self.settings.progress,
            attempts=self.settings.attempts,
            start_page_only=follow == "page",
        )
        return runtime, pool

    def _navigator(
        self, navigator: Optional[NavigatorSettings], topic: Optional[str] = None
    ) -> Optional[Navigator]:
        if navigator is None:
            return None
        return Navigator(
            self._planner(navigator.llm),
            max_load_more=navigator.max_load_more,
            topic=topic,
        )

    def _planner(self, llm: LLM) -> ModelManager:
        """The client for ``llm``, made once and kept for every run of this crawler."""
        if id(llm) not in self._planners:
            self._planners[id(llm)] = (llm, ModelManager.from_llm(llm, NavigationPlan))
        return self._planners[id(llm)][1]


def _keep_dates(
    goal: Goal, filters: Optional[Callable[[dict], bool]]
) -> Optional[Callable[[dict], bool]]:
    """``filters``, and only pages published within ``goal``'s dates as well."""
    if not goal.dates:
        return filters
    start, end = goal.dates
    in_dates = by_date(
        start.isoformat() if start else None, end.isoformat() if end else None
    )
    return in_dates if filters is None else AND(filters, in_dates)


def _log_navigation(runtime: CrawlerRuntime) -> None:
    if runtime.planned_by is not None:
        logger.info("AI navigation: %s", runtime.planned_by.summary())
