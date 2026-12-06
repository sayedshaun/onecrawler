import asyncio
import contextlib
import logging
from typing import Any, Optional
from collections.abc import Awaitable, Callable

logger = logging.getLogger(__name__)


async def goto(page, *args, settle: float = 0, **kwargs):
    """Loads a page, then waits ``settle`` seconds for its scripts to fill it in.

    The wait is best-effort: it never fails the navigation.
    """
    navigation = asyncio.create_task(page.goto(*args, **kwargs))
    try:
        response = await navigation
    except asyncio.CancelledError:
        navigation.cancel()
        with contextlib.suppress(BaseException):
            await navigation
        raise

    if settle and settle > 0:
        with contextlib.suppress(Exception):
            await page.wait_for_timeout(settle * 1000)

    return response


TRY_LATER = (408, 429)
RETRY_AFTER = 5
MAX_RETRY_AFTER = 60


class PageStatusError(Exception):
    """The server answered a page with an error status, such as 404."""

    def __init__(self, status: int, retry_after: float = 0):
        super().__init__(f"The server answered {status}")
        self.status = status
        self.retry_after = retry_after

    @property
    def lasting(self) -> bool:
        """Whether trying again cannot help: a 4xx answer, unlike a 5xx one, or one
        asking to try later (408, 429) after a wait too long to make."""
        if self.status in TRY_LATER:
            return self.retry_after > MAX_RETRY_AFTER
        return self.status < 500


def check_status(response) -> None:
    """Raises PageStatusError when ``response`` carries an error status.

    A page answered with 404 or 500 still renders, and would otherwise be read as if it
    were the page asked for.
    """
    status = getattr(response, "status", None)
    if isinstance(status, int) and status >= 400:
        wait = _retry_after(response) if status in TRY_LATER else 0
        raise PageStatusError(status, wait)


async def wait_to_retry(error: PageStatusError, url: str) -> None:
    """Waits as long as a server answering 408 or 429 asked, before ``url`` is tried
    again; other errors need no wait."""
    if not error.retry_after:
        return
    logger.info("%s for %s; trying again in %.0f s", error, url, error.retry_after)
    await asyncio.sleep(error.retry_after)


def _retry_after(response) -> float:
    """The seconds a server's Retry-After header asks for, or ``RETRY_AFTER``."""
    headers = getattr(response, "headers", None) or {}
    try:
        value = headers.get("retry-after")
    except AttributeError:
        return RETRY_AFTER
    try:
        return max(float(value), 0)
    except (TypeError, ValueError):
        return RETRY_AFTER


OpenPage = Callable[[Optional[Any]], Awaitable[Any]]
ClosePage = Callable[[Any], Awaitable[None]]
Report = Callable[[Any, bool], None]


class PageLoader:
    """Loads a page, trying again with twice the time after a load that fails, as a slow
    site's page often does at first, and after the wait a 408 or 429 asks for.

    Any other 4xx answer is final.
    """

    def __init__(
        self,
        attempts: int,
        timeout_ms: int,
        wait_until: str,
        settle: float = 0,
        report: Report = lambda page, loaded: None,
    ):
        self.attempts = max(attempts, 1)
        self.timeout_ms = timeout_ms
        self.wait_until = wait_until
        self.settle = settle
        self.report = report

    async def load(self, url: str, open_page: OpenPage, close_page: ClosePage):
        """The page ``url`` loaded on.

        ``open_page(previous)`` gives each try its page, None before the first, so a
        retry can go through another proxy. ``close_page`` releases a page given up on.

        Raises:
            Exception: The last try's error, when no load worked.
        """
        timeout = self.timeout_ms
        page = None
        for attempt in range(1, self.attempts + 1):
            page = await open_page(page)
            last = attempt == self.attempts
            try:
                response = await goto(
                    page,
                    url,
                    wait_until=self.wait_until,
                    timeout=timeout,
                    settle=self.settle,
                )
                self.report(page, True)
                check_status(response)
                return page
            except PageStatusError as error:
                if error.lasting or last:
                    await close_page(page)
                    raise
                await wait_to_retry(error, url)
            except asyncio.CancelledError:
                await close_page(page)
                raise
            except Exception as error:
                self.report(page, False)
                if last:
                    await close_page(page)
                    raise
                timeout *= 2
                logger.info(
                    "Loading %s failed; trying again with %d s: %s",
                    url,
                    timeout // 1000,
                    reason(error),
                )
        raise AssertionError("unreachable: the last try returns or raises")


def reason(error: BaseException) -> str:
    """An error's first line, which says what went wrong without Playwright's call
    log."""
    text = str(error).strip().splitlines()
    return text[0] if text else type(error).__name__
