import argparse
from unittest.mock import patch

import pytest
from playwright.async_api import Error as PlaywrightError

from onecrawler import __main__ as cli


def _args():
    return argparse.Namespace(command="crawl", url="https://example.com")


def _failing_crawl(message):
    async def run(args):
        raise PlaywrightError(message)

    return run


class TestCrawlCommand:
    def test_missing_browser_exits_with_the_install_command(self):
        missing = "BrowserType.launch: Executable doesn't exist at /x/chrome"
        with patch.object(cli, "_run_crawl", _failing_crawl(missing)):
            with pytest.raises(SystemExit) as exit_info:
                cli._crawl(_args())

        assert "python -m playwright install chromium" in str(exit_info.value.code)

    def test_other_playwright_errors_propagate(self):
        with patch.object(cli, "_run_crawl", _failing_crawl("Target closed")):
            with pytest.raises(PlaywrightError, match="Target closed"):
                cli._crawl(_args())
