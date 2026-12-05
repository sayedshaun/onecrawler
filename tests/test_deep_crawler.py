import asyncio
import sys

import pytest

from tests._support import load_link_modules

_, deep_module = load_link_modules()


class FakePage:
    def __init__(self, links=None, url="https://example.com"):
        self.links = links or []
        self.closed = False
        self.visited = []
        self.url = url

    async def goto(self, url, **kwargs):
        self.visited.append((url, kwargs))

    async def eval_on_selector_all(self, selector, script):
        return self.links

    async def close(self):
        self.closed = True


class TestDeepCrawler:
    pytestmark = pytest.mark.asyncio

    async def test_scheduler_prioritizes_priority_queue_and_deduplicates(self):
        scheduler = deep_module.BFScheduler("https://example.com")

        await scheduler.add("https://example.com/a")
        await scheduler.add("https://example.com/a")
        await scheduler.add("https://example.com/priority", priority=True)

        assert await scheduler.next() == "https://example.com/priority"
        assert await scheduler.next() == "https://example.com"
        assert await scheduler.next() == "https://example.com/a"
        await scheduler.add("https://example.com/a")
        assert await scheduler.next() is None

    async def test_scheduler_skips_a_url_marked_visited(self):
        scheduler = deep_module.BFScheduler("https://example.com")

        await scheduler.mark_visited("https://www.example.com")
        await scheduler.add("https://www.example.com")

        assert await scheduler.next() == "https://example.com"
        assert await scheduler.next() is None

    async def test_scheduler_drops_a_queued_url_marked_visited(self):
        scheduler = deep_module.BFScheduler("https://example.com")
        await scheduler.add("https://example.com/a")
        await scheduler.add("https://example.com/b")

        await scheduler.mark_visited("https://example.com/a")

        assert await scheduler.next() == "https://example.com"
        assert await scheduler.next() == "https://example.com/b"
        assert await scheduler.next() is None
        assert not await scheduler.has_next()

    async def test_scheduler_respects_max_queue_size(self):
        scheduler = deep_module.BFScheduler("https://example.com", max_queue_size=1)

        await scheduler.add("https://example.com/ignored")

        assert list(scheduler.queue) == ["https://example.com"]

    async def test_link_spider_returns_only_same_prefix_links(self):
        spider = deep_module.LinkSpider("https://example.com")
        page = FakePage(
            [
                "https://example.com/a",
                "https://other.com/b",
                123,
                "mailto:test@example.com",
            ]
        )

        assert await spider.parse(page) == ["https://example.com/a"]

    async def test_link_spider_rejects_prefix_lookalike_domains(self):
        spider = deep_module.LinkSpider("https://example.com")
        page = FakePage(
            [
                "https://example.com/a",
                "https://example.com.evil.test/b",
            ]
        )

        assert await spider.parse(page) == ["https://example.com/a"]

    async def test_browser_pool_closes_pages_without_closing_browser(self):
        class Browser:
            def __init__(self):
                self.started = False
                self.closed = False
                self.created = []

            async def start(self):
                self.started = True

            async def new_page(self):
                page = FakePage()
                self.created.append(page)
                return page

            async def close(self):
                self.closed = True

        browser = Browser()
        pool = deep_module.BrowserPool(browser, 2)

        await pool.init()
        await pool.close()

        assert not browser.started
        assert not browser.closed
        assert all(page.closed for page in browser.created)

    async def test_browser_pool_cleans_up_pages_when_initialization_fails(self):
        class Browser:
            def __init__(self):
                self.calls = 0
                self.created = []

            async def new_page(self):
                self.calls += 1
                if self.calls == 2:
                    raise RuntimeError("page creation failed")
                page = FakePage()
                self.created.append(page)
                return page

        browser = Browser()
        pool = deep_module.BrowserPool(browser, 2)

        with pytest.raises(RuntimeError, match="page creation failed"):
            await pool.init()

        assert pool._closed
        assert all(page.closed for page in browser.created)

    async def test_browser_pool_release_does_not_wait_forever_on_a_page_close(
        self, monkeypatch
    ):
        """A page whose connections were cut off mid-load can hang in close(); the slot
        must still be refilled, or every worker ends up stuck there."""

        class HangingPage(FakePage):
            async def close(self):
                await asyncio.Event().wait()

        class Browser:
            async def new_page(self):
                return FakePage()

        monkeypatch.setattr(sys.modules["onecrawler.browser"], "CLOSE_TIMEOUT", 0.01)
        pool = deep_module.BrowserPool(Browser(), 1)

        await asyncio.wait_for(pool.release(HangingPage()), 1)

        assert pool.pages.qsize() == 1

    @pytest.mark.skipif(
        sys.version_info < (3, 11), reason="Task.cancelling() arrived in Python 3.11"
    )
    async def test_browser_pool_does_not_replenish_for_a_cancelled_worker(self):
        """A worker cancelled at shutdown (Ctrl-C, say) hands its page back while the
        browser is closing; opening a replacement would fail and start retrying."""

        class Browser:
            def __init__(self):
                self.new_pages = 0

            async def new_page(self):
                self.new_pages += 1
                return FakePage()

        browser = Browser()
        pool = deep_module.BrowserPool(browser, 1)
        await pool.init()
        page = await pool.acquire()

        async def worker():
            try:
                await asyncio.sleep(10)
            finally:
                await pool.release(page)

        task = asyncio.create_task(worker())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert page.closed
        assert browser.new_pages == 1

    async def test_runtime_collects_links_until_limit(self):
        class Pool:
            def __init__(self):
                self.page = FakePage()

            async def acquire(self):
                return self.page

            async def release(self, page):
                return None

        class Spider:
            async def parse(self, page):
                return ["https://example.com/a", "https://example.com/b"]

        runtime = deep_module.BFSRuntime(
            scheduler=deep_module.BFScheduler("https://example.com"),
            pool=Pool(),
            spider=Spider(),
            base_prefix="https://example.com",
            max_links=1,
            human_behavior_settings=deep_module.HumanBehaviorSettings(),
            include_pattern=None,
            enable_human_behaviors=False,
            concurrency=1,
        )

        result = await asyncio.wait_for(runtime.run(), timeout=1)

        assert result == ["https://example.com/a"]

    async def test_runtime_zero_limit_returns_no_links(self):
        class Pool:
            async def acquire(self):
                raise AssertionError("crawler should not acquire a page")

        class Spider:
            async def parse(self, page):
                raise AssertionError("crawler should not parse pages")

        runtime = deep_module.BFSRuntime(
            scheduler=deep_module.BFScheduler("https://example.com"),
            pool=Pool(),
            spider=Spider(),
            base_prefix="https://example.com",
            max_links=0,
            human_behavior_settings=deep_module.HumanBehaviorSettings(),
            include_pattern=None,
            enable_human_behaviors=False,
            concurrency=1,
        )

        result = await asyncio.wait_for(runtime.run(), timeout=1)

        assert result == []


class TestSeedRedirect:
    pytestmark = pytest.mark.asyncio

    async def test_spider_retarget_switches_origin(self):
        spider = deep_module.LinkSpider("https://example.com")
        page = FakePage(["https://www.example.com/a", "https://example.com/b"])

        assert await spider.parse(page) == ["https://example.com/b"]

        spider.retarget("https://www.example.com")

        assert await spider.parse(page) == ["https://www.example.com/a"]

    async def test_runtime_follows_a_seed_redirect_to_www(self):
        """A bare domain that redirects to www would otherwise see every link on the
        landing page as cross-origin and stop after one page."""

        class Pool:
            def __init__(self):
                self.page = FakePage(url="https://www.example.com")

            async def acquire(self):
                return self.page

            async def release(self, page):
                return None

        runtime = deep_module.BFSRuntime(
            scheduler=deep_module.BFScheduler("https://example.com"),
            pool=Pool(),
            spider=deep_module.LinkSpider("https://example.com"),
            base_prefix="https://example.com",
            max_links=1,
            human_behavior_settings=deep_module.HumanBehaviorSettings(),
            include_pattern=None,
            enable_human_behaviors=False,
            concurrency=1,
        )

        await asyncio.wait_for(runtime.run(), timeout=1)

        assert runtime.base_prefix == "https://www.example.com"
        assert runtime.spider.base_netloc == "www.example.com"

    async def test_runtime_does_not_reload_the_page_a_seed_redirected_to(self):
        """The landing page links to itself, as a home page does; following that link
        would load the page the seed already landed on a second time."""
        page = FakePage(
            ["https://www.example.com", "https://www.example.com/a"],
            url="https://www.example.com",
        )

        class Pool:
            async def acquire(self):
                return page

            async def release(self, page):
                return None

        runtime = deep_module.BFSRuntime(
            scheduler=deep_module.BFScheduler("https://example.com"),
            pool=Pool(),
            spider=deep_module.LinkSpider("https://example.com"),
            base_prefix="https://example.com",
            max_links=10,
            human_behavior_settings=deep_module.HumanBehaviorSettings(),
            include_pattern=None,
            enable_human_behaviors=False,
            concurrency=1,
        )

        await asyncio.wait_for(runtime.run(), timeout=1)

        assert [url for url, _ in page.visited] == [
            "https://example.com",
            "https://www.example.com/a",
        ]

    async def test_runtime_keeps_its_origin_without_a_redirect(self):
        class Pool:
            def __init__(self):
                self.page = FakePage(url="https://example.com")

            async def acquire(self):
                return self.page

            async def release(self, page):
                return None

        runtime = deep_module.BFSRuntime(
            scheduler=deep_module.BFScheduler("https://example.com"),
            pool=Pool(),
            spider=deep_module.LinkSpider("https://example.com"),
            base_prefix="https://example.com",
            max_links=1,
            human_behavior_settings=deep_module.HumanBehaviorSettings(),
            include_pattern=None,
            enable_human_behaviors=False,
            concurrency=1,
        )

        await asyncio.wait_for(runtime.run(), timeout=1)

        assert runtime.base_prefix == "https://example.com"
