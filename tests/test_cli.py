import json
from unittest.mock import patch

import pytest
from playwright.async_api import Error as PlaywrightError
from typer.testing import CliRunner

from onecrawler import __version__
from onecrawler.cli import commands as cli
from onecrawler.cli.output import Sink

runner = CliRunner()

PAGES = [
    {"url": "https://example.com/", "title": "Home", "text": "hello"},
    {"url": "https://example.com/a", "title": "A", "text": "world"},
]


class FakeEngine:
    """Stands in for Crawler, LinkExtractor and Scraper: yields fixed results."""

    results: list = []
    error: Exception = None
    seen_settings = None

    def __init__(self, settings):
        FakeEngine.seen_settings = settings

    async def __aenter__(self):
        if FakeEngine.error is not None:
            raise FakeEngine.error
        return self

    async def __aexit__(self, *exc):
        return False

    async def stream(self, url):
        for item in FakeEngine.results:
            yield item

    async def run(self, url):
        return list(FakeEngine.results)


@pytest.fixture(autouse=True)
def fake_engines():
    FakeEngine.results, FakeEngine.error = list(PAGES), None
    with (
        patch.object(cli, "Crawler", FakeEngine),
        patch.object(cli, "LinkExtractor", FakeEngine),
        patch.object(cli, "Scraper", FakeEngine),
    ):
        yield


def invoke(*args):
    return runner.invoke(cli.app, list(args))


class TestCrawl:
    def test_streams_json_lines_when_piped(self):
        result = invoke("crawl", "https://example.com")

        assert result.exit_code == 0
        lines = [json.loads(line) for line in result.stdout.splitlines()]
        assert lines == PAGES
        assert "2 pages from example.com" in result.stderr

    def test_writes_a_json_array_file(self, tmp_path):
        out = tmp_path / "pages.json"

        result = invoke("crawl", "https://example.com", "-o", str(out))

        assert result.exit_code == 0
        assert result.stdout == ""
        assert json.loads(out.read_text()) == PAGES

    def test_writes_json_lines_for_other_files(self, tmp_path):
        out = tmp_path / "pages.jsonl"

        invoke("crawl", "https://example.com", "-o", str(out))

        assert [json.loads(line) for line in out.read_text().splitlines()] == PAGES

    def test_passes_options_to_the_settings(self):
        invoke(
            "crawl",
            "https://example.com",
            "-n",
            "7",
            "-c",
            "2",
            "-s",
            "shallow",
            "-i",
            "/blog/*",
            "-e",
            "/tag/*",
            "-x",
            "markdownify",
            "--timeout",
            "5",
            "--show-browser",
        )

        settings = FakeEngine.seen_settings
        assert settings.link_extraction_limit == 7
        assert settings.concurrency == 2
        assert settings.link_extraction_strategy == "shallow"
        assert settings.include_link_patterns == ["/blog/*"]
        assert settings.exclude_link_patterns == ["/tag/*"]
        assert settings.scraping_strategy == "markdownify"
        assert settings.browser_settings.timeout == 5000
        assert settings.browser_settings.headless is False
        assert settings.show_progress is False

    @pytest.mark.parametrize("output_format", ["xml", "xmltei"])
    def test_format_offers_only_json_and_markdown(self, output_format):
        result = invoke("crawl", "https://example.com", "-f", output_format)

        assert result.exit_code == 2

    @pytest.mark.parametrize("command", ["crawl", "scrape"])
    def test_html_keeps_each_pages_html(self, command):
        invoke(command, "https://example.com", "--html")

        assert FakeEngine.seen_settings.keep_html is True

    @pytest.mark.parametrize("command", ["crawl", "scrape"])
    def test_strip_links_leaves_links_out(self, command):
        invoke(command, "https://example.com", "--strip-links")

        assert FakeEngine.seen_settings.strip_links is True

    def test_ai_model_plans_the_crawl(self, monkeypatch):
        monkeypatch.delenv("ONECRAWLER_API_KEY", raising=False)
        invoke(
            "crawl",
            "https://example.com",
            "--ai-model",
            "gemma",
            "--ai-base-url",
            "http://localhost:8080/v1",
            "--load-more",
            "5",
        )

        settings = FakeEngine.seen_settings
        assert settings.navigator.model_name == "gemma"
        assert settings.navigator.base_url == "http://localhost:8080/v1"
        assert settings.navigator.provider_kwargs == {"temperature": 0}
        assert settings.max_load_more == 5

    def test_pages_takes_a_range(self):
        invoke("crawl", "https://example.com", "--ai-model", "m", "--pages", "10-15")

        assert FakeEngine.seen_settings.listing_pages == (10, 15)
        assert FakeEngine.seen_settings.link_extraction_limit > 1_000_000

    def test_crawl_collects_50_pages_by_default(self):
        invoke("crawl", "https://example.com")

        assert FakeEngine.seen_settings.link_extraction_limit == 50

    @pytest.mark.parametrize("pages", ["15-10", "0-3", "ten"])
    def test_pages_rejects_a_bad_range(self, pages):
        result = invoke("crawl", "https://example.com", "--pages", pages)

        assert result.exit_code == 2

    def test_without_ai_model_every_link_is_followed(self):
        invoke("crawl", "https://example.com")

        assert FakeEngine.seen_settings.navigator is None

    def test_no_pages_is_a_failure(self):
        """An unreachable seed only logs a warning; a script must not read the empty
        result as success."""
        FakeEngine.results = []

        result = invoke("crawl", "https://example.com")

        assert result.exit_code == 1
        assert "No pages found" in result.stderr

    def test_quiet_prints_no_summary(self):
        result = invoke("crawl", "https://example.com", "-q")

        assert result.exit_code == 0
        assert result.stderr == ""

    @pytest.mark.parametrize(
        "args",
        [
            ["example.com"],
            ["ftp://example.com"],
            ["https://example.com", "-n", "0"],
            ["https://example.com", "-c", "0"],
            ["https://example.com", "-s", "wide"],
        ],
    )
    def test_rejects_bad_input_as_a_usage_error(self, args):
        result = invoke("crawl", *args)

        assert result.exit_code == 2

    def test_missing_browser_says_how_to_install_it(self):
        FakeEngine.error = PlaywrightError(
            "BrowserType.launch: Executable doesn't exist at /x/chrome"
        )

        result = invoke("crawl", "https://example.com")

        assert result.exit_code == 1
        assert "onecrawler install-browser" in result.stderr

    def test_other_browser_errors_propagate(self):
        FakeEngine.error = PlaywrightError("Target closed")

        result = invoke("crawl", "https://example.com")

        assert isinstance(result.exception, PlaywrightError)


class TestLinks:
    def test_prints_one_url_per_line(self):
        FakeEngine.results = ["https://example.com/a", "https://example.com/b"]

        result = invoke("links", "https://example.com")

        assert result.exit_code == 0
        assert result.stdout.splitlines() == FakeEngine.results

    def test_shallow_uses_run(self):
        FakeEngine.results = ["https://example.com/a"]

        result = invoke("links", "https://example.com", "-s", "shallow")

        assert result.stdout.splitlines() == ["https://example.com/a"]


class TestSitemap:
    def test_prints_the_urls_found(self):
        class FakeSiteMap:
            def __init__(self, settings):
                assert settings.sitemap.max_pages == 3

            async def run(self, url):
                return ["https://example.com/a"]

        with patch.object(cli, "SiteMap", FakeSiteMap):
            result = invoke("sitemap", "https://example.com", "-n", "3")

        assert result.exit_code == 0
        assert result.stdout.splitlines() == ["https://example.com/a"]


class TestScrape:
    def test_warns_when_some_pages_fail(self):
        FakeEngine.results = [PAGES[0]]

        result = invoke("scrape", "https://example.com/", "https://example.com/x")

        assert result.exit_code == 0
        assert "1 of 2 pages could not be extracted" in result.stderr

    def test_rejects_a_url_without_a_scheme(self):
        result = invoke("scrape", "https://example.com/", "example.com/x")

        assert result.exit_code == 2


class TestApp:
    def test_version(self):
        result = invoke("--version")

        assert result.stdout.strip() == f"onecrawler {__version__}"

    def test_bare_command_shows_help_and_succeeds(self, monkeypatch):
        monkeypatch.setattr("sys.argv", ["onecrawler"])

        with pytest.raises(SystemExit) as exit_info:
            cli.main()

        assert exit_info.value.code == 0


class TestSink:
    def test_preview_only_counts(self):
        sink = Sink.discard()
        sink.write({"url": "x"})
        sink.close()

        assert sink.count == 1
        assert sink.is_preview


class TestDisplay:
    def _tracking(self, every_result):
        from onecrawler.cli.display import Display

        display = Display(quiet=False, every_result=every_result)
        display.show_items = every_result

        class Progress:
            def advance(self, task):
                pass

        display._progress = Progress()
        return display

    def test_keeps_only_the_latest_results_by_default(self):
        """A long crawl must not flood the terminal; -v lists every result."""
        display = self._tracking(every_result=False)

        for n in range(8):
            display.advance(f"page {n}")

        assert list(display._recent.lines) == [f"page {n}" for n in range(3, 8)]

    def test_verbose_prints_every_result_instead(self):
        display = self._tracking(every_result=True)

        with patch("onecrawler.cli.display.console.print") as printed:
            for n in range(8):
                display.advance(f"page {n}")

        assert printed.call_count == 8
        assert not display._recent.lines


class TestDotBarColumn:
    def _task(self, completed, total):
        from unittest.mock import MagicMock

        task = MagicMock(completed=completed, total=total, elapsed=7, speed=1.4)
        task.time_remaining = 3
        return task

    def test_renders_a_braille_bar_with_count_and_speed(self):
        from onecrawler.cli.display import DotBarColumn

        text = DotBarColumn("pages", exact_total=False, width=4).render(
            self._task(1, 2)
        )

        assert text.plain == "⣿⣿⣀⣀  1/2 [00:07, 1.40 pages/s]"

    def test_fills_the_edge_cell_in_steps(self):
        from onecrawler.cli.display import _dots

        assert _dots(0.25, 2).plain == "⣦⣀"

    def test_shows_time_remaining_only_for_an_exact_total(self):
        """A crawl's total is only its --limit; a countdown to it would be wrong."""
        from onecrawler.cli.display import DotBarColumn

        text = DotBarColumn("pages", exact_total=True, width=4).render(self._task(1, 2))

        assert "[00:07<00:03, 1.40 pages/s]" in text.plain
