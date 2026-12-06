import asyncio
import contextlib
import logging

logger = logging.getLogger(__name__)


async def goto(page, *args, settle: float = 0, **kwargs):
    """Loads a page, then waits ``settle`` seconds for its scripts to fill it in."""
    navigation = asyncio.create_task(page.goto(*args, **kwargs))
    try:
        response = await navigation
    except asyncio.CancelledError:
        navigation.cancel()
        with contextlib.suppress(BaseException):
            await navigation
        raise

    # Give client-side/JS-rendered content time to hydrate before the caller
    # captures the page. Best-effort: never fail navigation over the wait.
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
