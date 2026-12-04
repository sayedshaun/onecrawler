"""Clicking a page's "load more" control until it stops bringing new items.

A click counts only by its effect: new item links on the same page. A control that
navigates away is a link, not a "load more", and one that adds nothing has nothing left
to load. Both end the clicking.
"""

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from typing import Callable, List
from urllib.parse import urldefrag

from .dom import attempts

logger = logging.getLogger(__name__)

# Time for the click's request to land and the page to draw the new items.
SETTLE_SECONDS = 1.5
CLICK_TIMEOUT_MS = 5000


@dataclass
class Clicks:
    """What clicking did: every item link seen, per click, and how the clicking ended.

    ``batches[0]`` holds the items on the page before any click, and ``batches[n]``
    those the n-th click added: page n + 1 of the list.
    """

    items: List[str]
    batches: List[List[str]] = field(default_factory=list)
    clicks: int = 0
    left_page: str = ""
    added_nothing: bool = False


async def load_more(
    page,
    url: str,
    xpath: str,
    read_items: Callable[[str], List[str]],
    max_clicks: int,
    wanted: int,
) -> Clicks:
    """Clicks ``xpath`` until ``wanted`` item links are on the page, a click adds none,
    or ``max_clicks`` is reached.

    ``read_items(html)`` lists the item links in the page's HTML. If a click leaves the
    page, the page is loaded again at ``url`` so the caller finds it as it was.
    """
    items = read_items(await page.content())
    result = Clicks(items=items, batches=[list(items)])
    while result.clicks < max_clicks and len(result.items) < wanted:
        if not await _click(page, xpath):
            break
        result.clicks += 1
        await _settle(page)

        if _strip(page.url) != _strip(url):
            result.left_page = page.url
            with contextlib.suppress(Exception):
                await page.goto(url)
            break

        seen = set(result.items)
        added = [u for u in read_items(await page.content()) if u not in seen]
        if not added:
            result.added_nothing = True
            break
        result.items.extend(added)
        result.batches.append(added)
    return result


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
        except Exception as exc:
            logger.debug("Clicking %s failed: %s", candidate, exc)
    return False


async def _settle(page) -> None:
    with contextlib.suppress(Exception):
        await page.wait_for_load_state("networkidle", timeout=CLICK_TIMEOUT_MS)
    await asyncio.sleep(SETTLE_SECONDS)


def _strip(url: str) -> str:
    return urldefrag(url).url.rstrip("/")
