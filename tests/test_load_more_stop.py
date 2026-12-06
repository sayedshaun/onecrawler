"""Clicking "load more" ends when the crawl has all it wants."""

import asyncio

import pytest

from onecrawler.crawler.navigator import Visit
from onecrawler.crawler.navigator.load_more import load_more
from tests.test_navigator import (
    GOOD,
    LIST,
    SITE,
    FakeNavigator,
    FakePage,
    _items,
    _runtime,
    listing,
    loads_five_more,
    no_settling,  # noqa: F401  clicks wait for nothing
)


@pytest.mark.asyncio
async def test_clicking_ends_once_the_crawl_stops():
    stop = asyncio.Event()

    def stop_after_first_click(page):
        loads_five_more(limit=50)(page)
        stop.set()

    page = FakePage(listing(), on_click=stop_after_first_click)

    clicks = await load_more(page, LIST, GOOD.load_more, _items, 20, 50, stop=stop)

    assert page.clicks == 1
    assert len(clicks.items) == 10


@pytest.mark.asyncio
async def test_a_stopped_crawl_clicks_nothing():
    stop = asyncio.Event()
    stop.set()
    page = FakePage(listing(), on_click=loads_five_more())

    await load_more(page, LIST, GOOD.load_more, _items, 20, 50, stop=stop)

    assert page.clicks == 0


class RecordingNavigator(FakeNavigator):
    async def visit(self, page, url, same_site, wanted, max_clicks=None, stop=None):
        self.wanted, self.stop = wanted, stop
        return Visit("listing", [f"{SITE}/politics/1"])


@pytest.mark.asyncio
async def test_a_list_is_asked_only_for_the_results_still_missing():
    navigator = RecordingNavigator(None)
    runtime = _runtime(navigator)
    runtime.results = ["a"] * 7

    await runtime._navigate(LIST, page=None)

    assert navigator.wanted == 3
    assert navigator.stop is runtime.stop_event
