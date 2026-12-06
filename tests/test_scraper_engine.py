"""Tests for Scraper: one result per URL, failed pages included, in input order."""

import asyncio
import types

import pytest
from playwright.async_api import Error as PlaywrightError

from onecrawler.crawler.engine import Scraper
from onecrawler.crawler.scraper.genai.calls import LLMConfigurationError
from onecrawler.crawler.scraper.reader import RESULT_KEYS, new_result
from onecrawler.settings import Browser, Settings


class FakePage:
    def __init__(self, browser):
        self.browser = browser

    async def goto(self, url, wait_until=None, timeout=None):
        self.browser.timeouts.append(timeout)
        outcome = self.browser.outcomes[url].pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return types.SimpleNamespace(status=outcome)

    async def content(self):
        return "<html><body>page</body></html>"

    async def close(self):
        self.browser.closed += 1


class FakeBrowser:
    def __init__(self, outcomes):
        self.outcomes = outcomes
        self.timeouts = []
        self.reports = []
        self.closed = 0

    async def new_page(self):
        return FakePage(self)

    def report(self, page, loaded):
        self.reports.append(loaded)


class FakeReader:
    def __init__(self, delays=None, error=None):
        self.delays = delays or {}
        self.error = error

    async def read(self, url, html):
        await asyncio.sleep(self.delays.get(url, 0))
        if self.error is not None:
            raise self.error
        return new_result(url, content="article", text=f"text of {url}")


def _make_scraper(outcomes, reader=None, **settings):
    """Builds a Scraper without start(), which would launch a real browser."""
    settings.setdefault("browser", Browser(settle=0))
    scraper = Scraper(Settings(**settings))
    scraper._closed = False
    scraper.browser = FakeBrowser(outcomes)
    scraper.reader = reader or FakeReader()
    return scraper


@pytest.mark.asyncio
async def test_run_returns_every_result_in_input_order():
    urls = ["https://example.com/slow", "https://example.com/fast"]
    scraper = _make_scraper(
        {url: [200] for url in urls},
        reader=FakeReader(delays={"https://example.com/slow": 0.05}),
    )

    results = await scraper.run(urls)

    assert [r["url"] for r in results] == urls
    assert results[0]["text"] == "text of https://example.com/slow"


@pytest.mark.asyncio
async def test_stream_yields_in_completion_order():
    urls = ["https://example.com/slow", "https://example.com/fast"]
    scraper = _make_scraper(
        {url: [200] for url in urls},
        reader=FakeReader(delays={"https://example.com/slow": 0.05}),
    )

    results = [item async for item in scraper.stream(urls)]

    assert [r["url"] for r in results] == list(reversed(urls))


@pytest.mark.asyncio
async def test_one_url_gives_a_list_of_one():
    scraper = _make_scraper({"https://example.com/a": [200]})

    results = await scraper.run("https://example.com/a")

    assert len(results) == 1
    assert results[0]["url"] == "https://example.com/a"


@pytest.mark.asyncio
async def test_a_page_that_fails_to_load_gives_an_error_result():
    scraper = _make_scraper(
        {"https://example.com/a": [PlaywrightError("net::ERR_FAILED\ncall log")] * 2}
    )

    (result,) = await scraper.run(["https://example.com/a"])

    assert set(result) == set(RESULT_KEYS)
    assert result["error"] == "Could not load the page: net::ERR_FAILED"
    assert result["text"] is None


@pytest.mark.asyncio
async def test_a_404_is_an_error_and_not_tried_again():
    scraper = _make_scraper({"https://example.com/a": [404, 200]}, retries=1)

    (result,) = await scraper.run(["https://example.com/a"])

    assert result["error"] == "Could not load the page: The server answered 404"
    assert len(scraper.browser.timeouts) == 1


@pytest.mark.asyncio
async def test_a_5xx_is_tried_again():
    scraper = _make_scraper({"https://example.com/a": [503, 200]}, retries=1)

    (result,) = await scraper.run(["https://example.com/a"])

    assert result["error"] is None
    assert len(scraper.browser.timeouts) == 2


@pytest.mark.asyncio
async def test_each_retry_doubles_the_timeout():
    scraper = _make_scraper(
        {"https://example.com/a": [RuntimeError("slow"), RuntimeError("slow"), 200]},
        retries=2,
        timeout=5,
    )

    (result,) = await scraper.run(["https://example.com/a"])

    assert result["error"] is None
    assert scraper.browser.timeouts == [5000, 10000, 20000]
    assert scraper.browser.closed == 3


@pytest.mark.asyncio
async def test_a_page_the_reader_fails_on_gives_an_error_result():
    scraper = _make_scraper(
        {"https://example.com/a": [200]}, reader=FakeReader(error=ValueError("bad"))
    )

    (result,) = await scraper.run(["https://example.com/a"])

    assert result["error"] == "Could not read the page: bad"


@pytest.mark.asyncio
async def test_a_refused_llm_stops_the_run():
    scraper = _make_scraper(
        {"https://example.com/a": [200]},
        reader=FakeReader(error=LLMConfigurationError("refused")),
    )

    with pytest.raises(LLMConfigurationError):
        await scraper.run(["https://example.com/a"])


@pytest.mark.asyncio
async def test_keep_html_adds_the_rendered_html():
    scraper = _make_scraper({"https://example.com/a": [200]}, keep_html=True)

    (result,) = await scraper.run(["https://example.com/a"])

    assert result["html"] == "<html><body>page</body></html>"
