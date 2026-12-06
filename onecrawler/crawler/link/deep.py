import logging

from playwright.async_api import Error as PlaywrightError

from ..runtime import CrawlRuntime
from .helper import act_human_after_parse, act_human_before_parse

logger = logging.getLogger(__name__)


class BFSRuntime(CrawlRuntime):
    """Collects a site's links, breadth first, without reading the pages."""

    PROGRESS = ("Link Extracting", "link")

    async def _process_url(self, url: str, page) -> None:
        try:
            await page.goto(url, wait_until=self.wait_until, timeout=self.timeout)
        except PlaywrightError as e:
            logger.warning("Failed to load %s: %s", url, e)
            return

        if page.url and page.url != url:
            await self.scheduler.mark_visited(page.url)
        if not self._origin_settled:
            self._settle_origin(page.url)

        if self.human:
            await act_human_before_parse(page)
        links = await self.spider.parse(page)
        if self.human:
            await act_human_after_parse(page)

        for link in links:
            if self.stop_event.is_set():
                break
            if self._link_allowed(link):
                await self._record(link)

    async def _record(self, link: str) -> None:
        """Keeps a new ``link``, until ``max_links``, and crawls on from it."""

        async with self.lock:
            if len(self.results_set) >= self.max_links:
                self.stop_event.set()
                return
            if link in self.results_set:
                return
            self.results_set.add(link)
            if not self.streaming:
                self.results.append(link)
            logger.debug(
                "Discovered %s/%s links; link=%s",
                len(self.results_set),
                self.max_links,
                link,
            )
            if len(self.results_set) >= self.max_links:
                self.stop_event.set()

        await self.scheduler.add(link)
        if self.streaming:
            await self.stream_queue.put(link)
