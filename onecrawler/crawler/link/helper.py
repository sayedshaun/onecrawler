"""Human-like browsing and link filtering for link extraction.

The pauses and motions are slow enough to pass for a person without stalling a crawl.
"""

import asyncio
import logging
import random
from fnmatch import fnmatchcase
from urllib.parse import urlparse

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Page

logger = logging.getLogger(__name__)


MIN_DELAY, MAX_DELAY = 0.3, 1.2
MAX_SCROLLS = 50
SCROLL_PAUSE = 1.0
MIN_MOUSE_MOVES, MAX_MOUSE_MOVES = 5, 15
MIN_MOUSE_STEPS, MAX_MOUSE_STEPS = 5, 20
MIN_MOUSE_SLEEP, MAX_MOUSE_SLEEP = 0.1, 0.3

FALLBACK_VIEWPORT = {"width": 1366, "height": 768}


async def act_human_before_parse(page: Page) -> None:
    """Pauses, then scrolls to the bottom until the page stops growing, which loads lazy
    and infinite lists."""
    await asyncio.sleep(random.uniform(MIN_DELAY, MAX_DELAY))
    await human_scroll(page, max_scrolls=MAX_SCROLLS)


async def act_human_after_parse(page: Page) -> None:
    """Moves the mouse about the page."""
    await human_mouse_move(page)


async def human_scroll(page: Page, max_scrolls: int = MAX_SCROLLS) -> None:
    """Scrolls to the bottom of the page until it stops growing or ``max_scrolls``
    scrolls are done."""
    try:
        last_height = await page.evaluate("document.body.scrollHeight")

        for _ in range(max_scrolls):
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            await asyncio.sleep(SCROLL_PAUSE)

            new_height = await page.evaluate("document.body.scrollHeight")
            if new_height == last_height:
                break
            last_height = new_height

    except PlaywrightError as e:
        logger.warning(f"Scroll error: {e}")


async def human_mouse_move(page: Page) -> None:
    """Moves the mouse to random points within the page's viewport, or a laptop-sized
    area for a page opened with none."""
    viewport = page.viewport_size or FALLBACK_VIEWPORT
    try:
        for _ in range(random.randint(MIN_MOUSE_MOVES, MAX_MOUSE_MOVES)):
            await page.mouse.move(
                random.randint(0, viewport["width"]),
                random.randint(0, viewport["height"]),
                steps=random.randint(MIN_MOUSE_STEPS, MAX_MOUSE_STEPS),
            )
            await asyncio.sleep(random.uniform(MIN_MOUSE_SLEEP, MAX_MOUSE_SLEEP))

    except PlaywrightError as e:
        logger.warning(f"Error during human-like mouse movement: {e}")


def wildcard_link_match(link: str, base_prefix: str, patterns: list[str]) -> bool:
    """Return True if *link* belongs to the site and matches the section filter.

    Args:
        link:             The candidate URL.
        base_prefix:      Site origin, e.g. ``"https://www.example.com"``.
        patterns:         Glob patterns tested against the URL *path*.
                          An empty list means "accept everything".

    Examples::

        wildcard_link_match(
            "https://www.example.com/sports/football/123",
            "https://www.example.com",
            ["/sports/*"],
        )  # True

        wildcard_link_match(
            "https://www.example.com/tech/ai/456",
            "https://www.example.com",
            ["/sports/*"],
        )  # False

        wildcard_link_match(
            "https://www.example.com/anything",
            "https://www.example.com",
            [],            # no filter → always True
        )  # True
    """
    if not isinstance(link, str) or not link.startswith(base_prefix):
        return False

    if patterns:
        path = urlparse(link).path
        return any(fnmatchcase(path, pattern) for pattern in patterns)
    return True
