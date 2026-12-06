"""What every breadth-first crawl of one site shares, whatever it keeps from a page."""

import asyncio
import contextlib
import logging
from typing import Optional
from collections.abc import AsyncGenerator

from ..browser import DEFAULT_TIMEOUT_MS
from ..settings.browser import Browser
from ..utils.progress import make_progress_bar
from .link.helper import wildcard_link_match
from .pool import BrowserPool, BrowserPoolExhausted
from .scheduler import BFScheduler
from .scope import NO_LIMIT
from .spider import LinkSpider, redirected_origin

logger = logging.getLogger(__name__)


class CrawlRuntime:
    """Runs ``concurrency`` workers over one site until ``max_links`` results or no URLs
    are left; a subclass says what a worker does with each page it loads.

    A runtime serves a single crawl; make a new one for the next.
    """

    FATAL: tuple = ()
    PROGRESS = ("Crawling", "page")

    def __init__(
        self,
        scheduler: BFScheduler,
        pool: BrowserPool,
        spider: LinkSpider,
        base_prefix: str,
        max_links: int,
        include_pattern: Optional[list[str]] = None,
        exclude_pattern: Optional[list[str]] = None,
        human: bool = False,
        concurrency: int = 5,
        streaming: bool = False,
        wait_until: Optional[str] = None,
        timeout: Optional[int] = None,
        show_progress: bool = True,
    ):
        self.scheduler = scheduler
        self.pool = pool
        self.spider = spider
        self.base_prefix = base_prefix
        self.max_links = max_links
        self.include_pattern = include_pattern
        self.exclude_pattern = exclude_pattern
        self.human = human
        self.concurrency = concurrency
        self.streaming = streaming
        self.wait_until = wait_until or Browser().wait_until
        self.timeout = timeout or DEFAULT_TIMEOUT_MS
        self.show_progress = show_progress

        self.stop_event = asyncio.Event()
        self.results: list = []
        self.results_set: set = set()
        self.lock = asyncio.Lock()
        self.stream_queue: asyncio.Queue = asyncio.Queue(maxsize=1000)

        self._active_workers = 0
        self._active_lock = asyncio.Lock()
        self._fatal_error: Optional[BaseException] = None
        self._link_allowed_cache: dict = {}
        self._origin_settled = False

    async def _process_url(self, url: str, page) -> None:
        """Does this crawl's work on ``url`` with the pool's ``page``."""
        raise NotImplementedError

    def _collected(self) -> list:
        """What ``run()`` returns."""
        return self.results

    def _counts(self, item) -> bool:
        """Whether a streamed ``item`` moves the progress bar."""
        return True

    async def worker(self):
        """Takes URLs until the crawl stops; a page's error ends only that page."""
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
            except self.FATAL as e:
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

    async def _next_url(self) -> Optional[str]:
        """The next URL, or None when there is none yet; the crawl stops once no URL is
        left and no worker is busy."""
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
        """A page from the pool, or None to skip ``url``.

        Raises:
            BrowserPoolExhausted: When the pool can give no more pages, which ends
                the crawl.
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

    def _link_allowed(self, link: str) -> bool:
        """Whether ``link`` passes include/exclude; the spider has checked its
        origin."""
        cached = self._link_allowed_cache.get(link)
        if cached is None:
            cached = self._link_allowed_cache[link] = self._compute_link_allowed(link)
        return cached

    def _compute_link_allowed(self, link: str) -> bool:
        if self.include_pattern and not wildcard_link_match(
            link, self.base_prefix, self.include_pattern
        ):
            return False
        if self.exclude_pattern and wildcard_link_match(
            link, self.base_prefix, self.exclude_pattern
        ):
            return False
        return True

    def _settle_origin(self, final_url: str) -> None:
        """Re-anchors the crawl on the origin the first page landed on.

        A seed that redirects, such as an apex domain sent to its ``www`` host, would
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

    def _spawn_workers(self) -> list:
        return [asyncio.create_task(self.worker()) for _ in range(self.concurrency)]

    def _make_progress_bar(self):
        desc, unit = self.PROGRESS
        return make_progress_bar(
            total=None if self.max_links >= NO_LIMIT else self.max_links,
            desc=desc,
            unit=unit,
            show_progress=self.show_progress,
        )

    async def run(self) -> list:
        """Crawls to the end and returns what was collected.

        Raises:
            Exception: The error that stopped the crawl, if one did.
        """
        if self.max_links <= 0:
            return []

        tasks = self._spawn_workers()
        pbar = self._make_progress_bar()

        async def monitor():
            last = 0
            while True:
                done = all(task.done() for task in tasks)
                async with self.lock:
                    current = len(self.results)
                if current > last:
                    pbar.update(current - last)
                    last = current
                if done:
                    return
                await asyncio.sleep(0.2)

        monitor_task = asyncio.create_task(monitor())
        results = await asyncio.gather(*tasks, return_exceptions=True)
        await monitor_task
        pbar.close()
        self._log_failed_workers(results)

        if self._fatal_error is not None:
            raise self._fatal_error
        return self._collected()

    async def stream(self) -> AsyncGenerator:
        """Yields each result as it is found; closing the generator stops the crawl.

        Raises:
            Exception: The error that stopped the crawl, if one did.
        """
        if self.max_links <= 0:
            return

        tasks = self._spawn_workers()
        pbar = self._make_progress_bar()

        try:
            while True:
                try:
                    item = await asyncio.wait_for(self.stream_queue.get(), timeout=0.5)
                except asyncio.TimeoutError:
                    if all(task.done() for task in tasks) and self.stream_queue.empty():
                        break
                    continue
                if self._counts(item):
                    pbar.update(1)
                yield item
        finally:
            self.stop_event.set()
            for task in tasks:
                if not task.done():
                    task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                results = await asyncio.gather(*tasks, return_exceptions=True)
                self._log_failed_workers(results)
            pbar.close()

            if self._fatal_error is not None:
                raise self._fatal_error

    @staticmethod
    def _log_failed_workers(results) -> None:
        for result in results:
            if isinstance(result, Exception) and not isinstance(
                result, asyncio.CancelledError
            ):
                logger.warning(
                    "Worker task failed: [%s] %s", type(result).__name__, result
                )
