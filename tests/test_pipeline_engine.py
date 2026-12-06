import asyncio
import types
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from playwright.async_api import Error as PlaywrightError

from onecrawler.crawler.crawl import Crawler, CrawlerRuntime
from onecrawler.crawler.scope import NO_LIMIT
from onecrawler.crawler.scraper.reader import RESULT_KEYS, new_result
from onecrawler.settings import LLM, Navigator, Settings

_LLM = LLM("model", base_url="http://llm.test", api_key="k")


class FakeReader:
    def __init__(self, delay=0, error=None, dates=None):
        self.delay = delay
        self.error = error
        self.dates = dates or {}
        self.read_calls = []

    async def read(self, url, html):
        self.read_calls.append((url, html))
        await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return new_result(url, text="extracted", date=self.dates.get(url))


class FakePage:
    """A page whose loads answer in turn from ``statuses``; an exception raises."""

    def __init__(self, statuses=(200,), html="<html><body>x</body></html>"):
        self.statuses = list(statuses)
        self.html = html
        self.url = None
        self.loads = 0

    async def goto(self, url, **kwargs):
        self.loads += 1
        self.url = url
        status = self.statuses.pop(0) if self.statuses else 200
        if isinstance(status, Exception):
            raise status
        return types.SimpleNamespace(status=status)

    async def content(self):
        return self.html


def _scheduler(urls):
    pending = list(urls)

    async def fake_next():
        return pending.pop(0) if pending else None

    scheduler = AsyncMock()
    scheduler.next = fake_next
    scheduler.has_next = AsyncMock(side_effect=lambda: bool(pending))
    return scheduler


def _pool(page):
    pool = AsyncMock()
    pool.acquire = AsyncMock(return_value=page)
    pool.release = AsyncMock()
    pool.browser = types.SimpleNamespace(report=MagicMock(), rotates_proxies=False)
    return pool


def _runtime(urls, page=None, reader=None, links=(), **kwargs):
    spider = MagicMock()
    spider.parse = AsyncMock(return_value=list(links))
    kwargs.setdefault("max_links", 5)
    return CrawlerRuntime(
        scheduler=_scheduler(urls),
        pool=_pool(page or FakePage()),
        spider=spider,
        reader=reader or FakeReader(),
        base_prefix="https://example.com",
        concurrency=1,
        show_progress=False,
        **kwargs,
    )


class TestCrawler:
    def test_init_keeps_settings_and_starts_nothing(self):
        settings = Settings()
        crawler = Crawler(settings)

        assert crawler.settings is settings
        assert crawler.browser is None
        assert crawler.reader is None

    def test_docstring_exists(self):
        assert "crawl" in Crawler.__doc__.lower()

    @pytest.mark.asyncio
    async def test_start_makes_the_reader_and_the_browser(self):
        settings = Settings()
        crawler = Crawler(settings)

        with (
            patch("onecrawler.crawler.engine.start_browser") as start_browser,
            patch("onecrawler.crawler.engine.PageReader") as reader_cls,
        ):
            start_browser.return_value = AsyncMock()
            await crawler.start()

        start_browser.assert_called_once_with(settings)
        start_browser.return_value.start.assert_awaited_once()
        reader_cls.assert_called_once_with(settings)
        assert crawler.reader is reader_cls.return_value

    @pytest.mark.asyncio
    async def test_close_closes_the_reader_and_the_browser(self):
        crawler = Crawler(Settings())
        crawler.browser = AsyncMock()
        crawler.reader = AsyncMock()

        await crawler.close()

        crawler.browser.close.assert_awaited_once()
        crawler.reader.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_close_without_start_does_not_raise(self):
        await Crawler(Settings()).close()

    @pytest.mark.asyncio
    async def test_run_requires_start(self):
        with pytest.raises(RuntimeError):
            await Crawler(Settings()).run("https://example.com")

    async def _run(self, settings=None, **kwargs):
        """Runs a crawl with the runtime faked; returns the runtime's kwargs."""
        crawler = Crawler(settings or Settings())
        crawler._closed = False
        crawler.reader = FakeReader()
        runtime = AsyncMock()
        runtime.run.return_value = [new_result("https://example.com/a")]
        runtime.planned_by = None
        with (
            patch("onecrawler.crawler.crawl.BrowserPool") as pool_cls,
            patch(
                "onecrawler.crawler.crawl.CrawlerRuntime", return_value=runtime
            ) as runtime_cls,
        ):
            pool_cls.return_value = AsyncMock()
            results = await crawler.run("https://example.com", **kwargs)
        assert results == runtime.run.return_value
        return runtime_cls.call_args.kwargs, pool_cls

    @pytest.mark.asyncio
    async def test_run_passes_the_reader_and_scope_to_the_runtime(self):
        kwargs, _ = await self._run(
            max_pages=7, include_urls=["/news/*"], exclude_urls=["/tag/*"]
        )

        assert isinstance(kwargs["reader"], FakeReader)
        assert kwargs["max_links"] == 7
        assert kwargs["include_urls"] == ["/news/*"]
        assert kwargs["exclude_urls"] == ["/tag/*"]
        assert kwargs["start_page_only"] is False
        assert kwargs["attempts"] == 2

    @pytest.mark.asyncio
    async def test_max_pages_defaults_to_50(self):
        kwargs, _ = await self._run()

        assert kwargs["max_links"] == 50

    @pytest.mark.asyncio
    async def test_max_pages_none_sets_no_cap(self):
        kwargs, _ = await self._run(max_pages=None)

        assert kwargs["max_links"] == NO_LIMIT

    @pytest.mark.asyncio
    async def test_a_given_cap_holds_with_a_navigator_page_range(self):
        with patch("onecrawler.crawler.crawl.ModelManager"):
            kwargs, _ = await self._run(
                max_pages=50, navigator=Navigator(llm=_LLM, pages=(2, 3))
            )

        assert kwargs["max_links"] == 50

    @pytest.mark.asyncio
    async def test_follow_page_reads_only_the_start_pages_links(self):
        kwargs, _ = await self._run(follow="page")

        assert kwargs["start_page_only"] is True

    @pytest.mark.asyncio
    async def test_filters_reach_the_runtime(self):
        def keep(result):
            return True

        kwargs, _ = await self._run(filters=keep)

        assert kwargs["content_filter"] is keep

    @pytest.mark.asyncio
    async def test_a_navigator_page_range_sets_no_cap(self):
        with patch("onecrawler.crawler.crawl.ModelManager"):
            kwargs, _ = await self._run(navigator=Navigator(llm=_LLM, pages=(2, 3)))

        assert kwargs["max_links"] == NO_LIMIT
        assert kwargs["listing_pages"] == (2, 3)

    @pytest.mark.parametrize(
        ("kwargs", "error"),
        [
            ({"follow": "everywhere"}, ValueError),
            ({"max_pages": -1}, ValueError),
            ({"include_urls": "/news/*"}, TypeError),
            ({"exclude_urls": "/tag/*"}, TypeError),
        ],
    )
    @pytest.mark.asyncio
    async def test_bad_arguments_raise_before_any_page_loads(self, kwargs, error):
        crawler = Crawler(Settings())
        crawler._closed = False
        with (
            patch("onecrawler.crawler.crawl.BrowserPool") as pool_cls,
            pytest.raises(error),
        ):
            await crawler.run("https://example.com", **kwargs)

        pool_cls.assert_not_called()

    @pytest.mark.asyncio
    async def test_follow_page_with_a_navigator_raises(self):
        crawler = Crawler(Settings())
        crawler._closed = False

        with pytest.raises(ValueError, match="follow"):
            await crawler.run(
                "https://example.com", follow="page", navigator=Navigator(llm=_LLM)
            )

    @pytest.mark.asyncio
    async def test_one_planner_per_llm_across_runs(self):
        with patch("onecrawler.crawler.crawl.ModelManager") as manager:
            await self._run(navigator=Navigator(llm=_LLM))
            other = LLM("small", base_url="http://llm.test", api_key="k")
            crawler = Crawler(Settings())
            crawler._navigator(Navigator(llm=_LLM))
            crawler._navigator(Navigator(llm=_LLM, pages=(1, 2)))
            crawler._navigator(Navigator(llm=other))

        assert len(crawler._planners) == 2
        assert manager.from_llm.call_args_list[-1].args[0] is other


class TestCrawlerRuntime:
    def test_requires_a_reader(self):
        with pytest.raises(ValueError, match="PageReader"):
            CrawlerRuntime(
                scheduler=AsyncMock(),
                pool=AsyncMock(),
                spider=MagicMock(),
                base_prefix="https://example.com",
                max_links=5,
            )

    @pytest.mark.asyncio
    async def test_worker_reads_the_loaded_pages_html(self):
        reader = FakeReader()
        page = FakePage(html="<html><body>REUSED</body></html>")
        runtime = _runtime(["https://example.com/news/1"], page=page, reader=reader)

        results = await runtime.run()

        assert reader.read_calls == [
            ("https://example.com/news/1", "<html><body>REUSED</body></html>")
        ]
        assert page.loads == 1
        assert [r["url"] for r in results] == ["https://example.com/news/1"]

    @pytest.mark.asyncio
    async def test_run_never_exceeds_max_links_under_concurrency(self):
        """Concurrent workers must not overshoot the cap; the reader's small delay makes
        them interleave."""
        runtime = _runtime(
            [f"https://example.com/page-{i}" for i in range(30)],
            reader=FakeReader(delay=0.01),
            max_links=5,
        )
        runtime.concurrency = 10

        results = await runtime.run()

        assert len(results) == 5

    @pytest.mark.asyncio
    async def test_content_filter_leaves_out_what_it_rejects(self):
        reader = FakeReader(
            dates={
                "https://example.com/old": "2023-12-31",
                "https://example.com/new": "2024-06-15",
            }
        )
        runtime = _runtime(
            ["https://example.com/old", "https://example.com/new"],
            reader=reader,
            content_filter=lambda r: (r["date"] or "") >= "2024-01-01",
        )

        results = await runtime.run()

        assert [r["url"] for r in results] == ["https://example.com/new"]

    @pytest.mark.asyncio
    async def test_a_page_that_fails_to_load_is_an_error_result(self):
        runtime = _runtime(
            ["https://example.com/a"], page=FakePage([PlaywrightError("net::ERR\nlog")])
        )

        (result,) = await runtime.run()

        assert set(result) == set(RESULT_KEYS)
        assert result["error"] == "Could not load the page: net::ERR"

    @pytest.mark.asyncio
    async def test_failures_count_toward_no_cap_and_skip_filters(self):
        urls = ["https://example.com/a", "https://example.com/b"]
        runtime = _runtime(
            urls,
            reader=FakeReader(error=ValueError("bad")),
            max_links=1,
            content_filter=lambda r: False,
        )

        results = await runtime.run()

        assert [r["url"] for r in results] == urls
        assert all(r["error"] == "Could not read the page: bad" for r in results)

    @pytest.mark.asyncio
    async def test_a_404_is_not_tried_again(self):
        page = FakePage([404, 200])
        runtime = _runtime(["https://example.com/a"], page=page, attempts=2)

        (result,) = await runtime.run()

        assert result["error"] == "Could not load the page: The server answered 404"
        assert page.loads == 1

    @pytest.mark.asyncio
    async def test_a_5xx_is_tried_again(self):
        page = FakePage([503, 200])
        runtime = _runtime(["https://example.com/a"], page=page, attempts=2)

        (result,) = await runtime.run()

        assert result["error"] is None
        assert page.loads == 2

    @pytest.mark.asyncio
    async def test_keep_html_adds_the_html(self):
        runtime = _runtime(["https://example.com/a"], keep_html=True)

        (result,) = await runtime.run()

        assert result["html"] == "<html><body>x</body></html>"

    @pytest.mark.asyncio
    async def test_start_page_only_schedules_links_once(self):
        runtime = _runtime([], start_page_only=True)

        await runtime._schedule_links(["https://example.com/a"])
        await runtime._schedule_links(["https://example.com/b"])

        runtime.scheduler.add.assert_awaited_once_with("https://example.com/a")

    @pytest.mark.asyncio
    async def test_stream_yields_results_and_failures(self):
        page = FakePage([200, PlaywrightError("down")])
        runtime = _runtime(
            ["https://example.com/a", "https://example.com/b"],
            page=page,
            streaming=True,
        )

        results = [item async for item in runtime.stream()]

        assert [r["error"] is None for r in results] == [True, False]
