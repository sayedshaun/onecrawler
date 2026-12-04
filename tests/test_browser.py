from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from onecrawler.browser import GoogleChrome
from onecrawler.settings.browser import BrowserSettings


def _fake_playwright(launch):
    playwright = MagicMock()
    playwright.chromium.launch = launch
    playwright.stop = AsyncMock()
    starter = MagicMock()
    starter.start = AsyncMock(return_value=playwright)
    return playwright, starter


class TestGoogleChromeStart:
    async def test_failed_launch_stops_playwright_and_reraises(self):
        """Nothing calls close() after a failed start, so start() must stop the
        Playwright driver itself or its process outlives the event loop."""
        launch = AsyncMock(side_effect=RuntimeError("Executable doesn't exist"))
        playwright, starter = _fake_playwright(launch)

        browser = GoogleChrome(BrowserSettings())
        with patch("onecrawler.browser.async_playwright", return_value=starter):
            with pytest.raises(RuntimeError, match="Executable doesn't exist"):
                await browser.start()

        playwright.stop.assert_awaited_once()
        assert browser.playwright is None
        assert not browser._started

    async def test_failed_context_closes_the_launched_browser(self):
        chromium = MagicMock()
        chromium.new_context = AsyncMock(side_effect=RuntimeError("bad proxy"))
        chromium.close = AsyncMock()
        playwright, starter = _fake_playwright(AsyncMock(return_value=chromium))

        browser = GoogleChrome(BrowserSettings())
        with patch("onecrawler.browser.async_playwright", return_value=starter):
            with pytest.raises(RuntimeError, match="bad proxy"):
                await browser.start()

        chromium.close.assert_awaited_once()
        playwright.stop.assert_awaited_once()
        assert browser.browser is None
