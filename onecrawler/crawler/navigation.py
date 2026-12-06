import asyncio
import contextlib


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


class PageStatusError(Exception):
    """The server answered a page with an error status, such as 404."""

    def __init__(self, status: int):
        super().__init__(f"The server answered {status}")
        self.status = status

    @property
    def lasting(self) -> bool:
        """Whether trying again cannot help: a 4xx answer, unlike a 5xx one."""
        return self.status < 500


def check_status(response) -> None:
    """Raises PageStatusError when ``response`` carries an error status.

    A page answered with 404 or 500 still renders, and would otherwise be read as if it
    were the page asked for.
    """
    status = getattr(response, "status", None)
    if isinstance(status, int) and status >= 400:
        raise PageStatusError(status)
