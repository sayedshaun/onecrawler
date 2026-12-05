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


class TestProxyRotation:
    async def test_each_page_goes_through_the_next_proxy_and_reports_to_it(self):
        from onecrawler.proxy.pool import ProxyPool
        from onecrawler.settings.proxy import ProxySettings

        first = ProxySettings(server="http://proxy-1.test:8080")
        second = ProxySettings(server="http://proxy-2.test:8080")
        pool = ProxyPool([first, second])
        chromium = MagicMock()
        contexts = []

        async def new_context(**kwargs):
            context = MagicMock()
            context.new_page = AsyncMock(return_value=MagicMock())
            context.close = AsyncMock()
            contexts.append(kwargs["proxy"])
            return context

        chromium.new_context = new_context
        _, starter = _fake_playwright(AsyncMock(return_value=chromium))
        browser = GoogleChrome(BrowserSettings(), proxy_pool=pool)

        with patch("onecrawler.browser.async_playwright", return_value=starter):
            pages = [await browser.new_page() for _ in range(3)]

        assert [c["server"] for c in contexts] == [
            first.server,
            second.server,
            first.server,
        ]
        for _ in range(3):
            browser.report(pages[1], loaded=False)
        assert pool.next() is first and pool.next() is first
