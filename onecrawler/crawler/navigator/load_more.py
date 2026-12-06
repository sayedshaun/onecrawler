"""Clicking a page's "load more" control until it stops bringing new items.

A click counts only by its effect: new item links on the same page. A control that
navigates away is a link, not a "load more". When a click adds nothing, or the control
is gone, the page is scrolled to the bottom, since many lists load the rest as they
scroll; only when that brings nothing either has the list nothing left to load.
``SETTLE_SECONDS`` gives a click's request time to land and the page to draw the items.
"""

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from urllib.parse import urldefrag

from playwright.async_api import Error as PlaywrightError

from .dom import attempts

logger = logging.getLogger(__name__)

SETTLE_SECONDS = 1.5
CLICK_TIMEOUT_MS = 5000
SCROLLS = 2


@dataclass
class Clicks:
    """What clicking did: every item link seen, per click, and how the clicking ended.

    ``batches[0]`` holds the items on the page before any click, and ``batches[n]``
    those the n-th click added: page n + 1 of the list.
    """

    items: list[str]
    batches: list[list[str]] = field(default_factory=list)
    clicks: int = 0
    left_page: str = ""
    added_nothing: bool = False


async def load_more(
    page,
    url: str,
    xpath: str,
    read_items: Callable[[str], list[str]],
    max_clicks: int,
    wanted: int,
    count: Callable[[list[str]], Awaitable[int]] | None = None,
    stop: asyncio.Event | None = None,
) -> Clicks:
    """Clicks ``xpath`` until ``wanted`` items count, a click adds none, or
    ``max_clicks`` is reached.

    ``read_items(html)`` lists the item links in the page's HTML. ``count(items)`` says
    how many of them count toward ``wanted``, such as those about a topic; every item
    counts without it. Clicking ends as soon as ``stop`` is set, such as when the crawl
    has all it wants. If a click leaves the page, the page is loaded again at ``url`` so
    the caller finds it as it was.
    """
    items = read_items(await page.content())
    result = Clicks(items=items, batches=[list(items)])
    clickable = True
    while (
        result.clicks < max_clicks
        and not (stop is not None and stop.is_set())
        and await counted(result.items, count) < wanted
    ):
        clicked = clickable and await _click(page, xpath)
        clickable = clicked
        if clicked:
            await _settle(page)
            if _strip(page.url) != _strip(url):
                result.left_page = page.url
                with contextlib.suppress(Exception):
                    await page.goto(url)
                break

        seen = set(result.items)
        added = _new(read_items(await page.content()), seen)
        if not added:
            added = await _scroll_for_more(page, read_items, seen)
        if not added:
            result.added_nothing = clicked
            break
        result.clicks += 1
        result.items.extend(added)
        result.batches.append(added)
    return result


async def _scroll_for_more(page, read_items, seen: set) -> list[str]:
    """New item links that scrolling to the bottom brings, trying ``SCROLLS`` times."""
    for _ in range(SCROLLS):
        with contextlib.suppress(Exception):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        await _settle(page)
        added = _new(read_items(await page.content()), seen)
        if added:
            return added
    return []


def _new(found: list[str], seen: set) -> list[str]:
    return [u for u in dict.fromkeys(found) if u not in seen]


async def counted(items: list[str], count) -> int:
    """How many of ``items`` count: by ``count``, or all of them."""
    return len(items) if count is None else await count(items)


async def _click(page, xpath: str) -> bool:
    for candidate in attempts(xpath):
        locator = page.locator(f"xpath={candidate}")
        try:
            if await locator.count() == 0:
                continue
            target = locator.last
            await target.scroll_into_view_if_needed(timeout=CLICK_TIMEOUT_MS)
            await target.click(timeout=CLICK_TIMEOUT_MS)
            return True
        except PlaywrightError as exc:
            logger.debug("Clicking %s failed: %s", candidate, exc)
    return False


async def _settle(page) -> None:
    with contextlib.suppress(Exception):
        await page.wait_for_load_state("networkidle", timeout=CLICK_TIMEOUT_MS)
    await asyncio.sleep(SETTLE_SECONDS)


def _strip(url: str) -> str:
    return urldefrag(url).url.rstrip("/")
