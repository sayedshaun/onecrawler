"""A list that loads the rest as it scrolls, once its "load more" was clicked or in its
place."""

import pytest

from onecrawler.crawler.navigator import load_more as load_more_module
from onecrawler.crawler.navigator.load_more import SCROLLS, load_more
from tests.test_navigator import (
    GOOD,
    LIST,
    FakePage,
    _items,
    listing,
    no_settling,  # noqa: F401  waits for nothing
)


class ScrollingPage(FakePage):
    """A page where clicking "load more" shows five more stories once, then hides the
    control; from then on each scroll to the bottom shows five more, up to ``limit``."""

    def __init__(self, limit=30, click_adds=True):
        super().__init__(listing(count=5), on_click=self._clicked)
        self.limit, self.click_adds, self.scrolls = limit, click_adds, 0

    def _shown(self):
        return self.html.count('class="card big"')

    def _clicked(self, page):
        if self.click_adds:
            self.html = listing(count=self._shown() + 5, more=False)

    async def evaluate(self, script):
        self.scrolls += 1
        shown = self._shown()
        if shown < self.limit:
            self.html = listing(count=shown + 5, more=False)


@pytest.mark.asyncio
async def test_after_the_control_is_gone_scrolling_loads_the_rest():
    page = ScrollingPage(limit=30)

    clicks = await load_more(page, LIST, GOOD.load_more, _items, 20, wanted=25)

    assert len(clicks.items) == 25
    assert page.clicks == 1
    assert [len(batch) for batch in clicks.batches] == [5, 5, 5, 5, 5]


@pytest.mark.asyncio
async def test_a_click_that_adds_nothing_is_followed_by_a_scroll():
    page = ScrollingPage(limit=15, click_adds=False)

    clicks = await load_more(page, LIST, GOOD.load_more, _items, 20, wanted=15)

    assert len(clicks.items) == 15
    assert not clicks.added_nothing


@pytest.mark.asyncio
async def test_the_list_ends_when_neither_click_nor_scroll_adds_anything():
    page = ScrollingPage(limit=5, click_adds=False)

    clicks = await load_more(page, LIST, GOOD.load_more, _items, 20, wanted=50)

    assert len(clicks.items) == 5
    assert clicks.added_nothing
    assert page.scrolls == SCROLLS


@pytest.mark.asyncio
async def test_a_control_that_is_gone_is_not_tried_again(monkeypatch):
    page = ScrollingPage(limit=30)
    tries = []
    click = load_more_module._click

    async def counting_click(*args):
        tries.append(await click(*args))
        return tries[-1]

    monkeypatch.setattr(load_more_module, "_click", counting_click)

    await load_more(page, LIST, GOOD.load_more, _items, 20, wanted=25)

    # One click that worked, one that found the control gone; then only scrolls.
    assert tries == [True, False]


@pytest.mark.asyncio
async def test_scrolls_count_toward_max_clicks():
    page = ScrollingPage(limit=100)

    clicks = await load_more(page, LIST, GOOD.load_more, _items, 3, wanted=100)

    assert clicks.clicks == 3
    assert len(clicks.items) == 20
