import json
from typing import ClassVar
from unittest.mock import patch

import pytest
from playwright.async_api import Error as PlaywrightError
from typer.testing import CliRunner

from onecrawler import __version__
from onecrawler.cli import commands as cli
from onecrawler.cli.output import Sink
from onecrawler.crawler.navigator.goal import GoalError
from onecrawler.crawler.scope import DEFAULT_MAX_PAGES

runner = CliRunner(env={"TERM": "dumb"})

PAGES = [
    {"url": "https://example.com/", "title": "Home", "text": "hello"},
    {"url": "https://example.com/a", "title": "A", "text": "world"},
]


FAILED = {"url": "https://example.com/x", "error": "The server answered 404"}


class FakeEngine:
    """Stands in for Crawler, LinkExtractor and Scraper: yields fixed results."""

    results: ClassVar[list] = []
    error: Exception = None
    seen_settings = None
    seen_scope: ClassVar[dict] = {}

    def __init__(self, settings):
        FakeEngine.seen_settings = settings

    async def __aenter__(self):
        if FakeEngine.error is not None:
            raise FakeEngine.error
        return self

    async def __aexit__(self, *exc):
        return False

    async def stream(self, url, **scope):
        FakeEngine.seen_scope = scope
        for item in FakeEngine.results:
            yield item

    async def run(self, url, **scope):
        FakeEngine.seen_scope = scope
        return list(FakeEngine.results)


@pytest.fixture(autouse=True)
def fake_engines():
    FakeEngine.results, FakeEngine.error = list(PAGES), None
    FakeEngine.seen_settings, FakeEngine.seen_scope = None, {}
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
            "-c",
            "2",
            "--content",
            "page",
            "--exclude-selector",
            "nav",
            "--timeout",
            "5",
            "--show-browser",
        )

        settings = FakeEngine.seen_settings
        assert settings.concurrency == 2
        assert settings.content == "page"
        assert settings.exclude_selectors == ["nav"]
        assert settings.timeout == 5
        assert settings.browser.headless is False
        assert settings.progress is False

    def test_passes_the_scope_to_the_run(self):
        invoke(
            "crawl",
            "https://example.com",
            "-n",
            "7",
            "--follow",
            "page",
            "-i",
            "/blog/*",
            "-e",
            "/tag/*",
        )

        assert FakeEngine.seen_scope == {
            "max_pages": 7,
            "follow": "page",
            "include_urls": ["/blog/*"],
            "exclude_urls": ["/tag/*"],
            "navigator": None,
        }

    @pytest.mark.parametrize(
        "flag", [["-f", "json"], ["-x", "markdownify"], ["-s", "shallow"]]
    )
    def test_old_flags_are_gone(self, flag):
        result = invoke("crawl", "https://example.com", *flag)

        assert result.exit_code == 2

    @pytest.mark.parametrize("command", ["crawl", "scrape"])
    def test_html_keeps_each_pages_html(self, command):
        invoke(command, "https://example.com", "--html")

        assert FakeEngine.seen_settings.keep_html is True

    @pytest.mark.parametrize("command", ["crawl", "scrape"])
    def test_strip_links_leaves_links_out(self, command):
        invoke(command, "https://example.com", "--strip-links")

        assert FakeEngine.seen_settings.strip_links is True

    def test_llm_plans_the_crawl(self, monkeypatch):
        monkeypatch.delenv("ONECRAWLER_API_KEY", raising=False)
        invoke(
            "crawl",
            "https://example.com",
            "--llm",
            "gemma",
            "--llm-base-url",
            "http://localhost:8080/v1",
            "--load-more",
            "5",
        )

        assert FakeEngine.seen_settings.llm is None
        llm = FakeEngine.seen_scope["navigator"].llm
        assert llm.name == "gemma"
        assert llm.base_url == "http://localhost:8080/v1"
        assert llm.options == {"temperature": 0}
        assert FakeEngine.seen_scope["navigator"].max_load_more == 5

    def test_llm_api_key_comes_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("ONECRAWLER_API_KEY", "sk-test")

        invoke("crawl", "https://example.com", "--llm", "m")

        assert FakeEngine.seen_scope["navigator"].llm.api_key == "sk-test"

    def test_pages_takes_a_range(self):
        invoke("crawl", "https://example.com", "--llm", "m", "--pages", "10-15")

        assert FakeEngine.seen_scope["navigator"].pages == (10, 15)
        assert FakeEngine.seen_scope["max_pages"] is DEFAULT_MAX_PAGES

    def test_crawl_leaves_the_page_cap_to_the_library(self):
        """The library keeps 50 pages, or every page of a --pages range."""
        invoke("crawl", "https://example.com")

        assert FakeEngine.seen_scope["max_pages"] is DEFAULT_MAX_PAGES

    @pytest.mark.parametrize("pages", ["15-10", "0-3", "ten"])
    def test_pages_rejects_a_bad_range(self, pages):
        result = invoke("crawl", "https://example.com", "--llm", "m", "--pages", pages)

        assert result.exit_code == 2

    def test_goal_reaches_the_navigator(self):
        invoke("crawl", "https://example.com", "--llm", "m", "--goal", "news from 2020")

        assert FakeEngine.seen_scope["navigator"].goal == "news from 2020"

    def test_goal_needs_llm(self):
        result = invoke("crawl", "https://example.com", "--goal", "news from 2020")

        assert result.exit_code == 2
        assert "--goal needs --llm" in result.stderr

    def test_a_goal_that_cannot_be_read_ends_with_its_reason(self):
        FakeEngine.error = GoalError("The LLM could not read the goal 'x'")

        result = invoke("crawl", "https://example.com", "--llm", "m", "--goal", "x")

        assert result.exit_code == 1
        assert "could not read the goal" in result.stderr

    def test_pages_needs_llm(self):
        result = invoke("crawl", "https://example.com", "--pages", "2-5")

        assert result.exit_code == 2
        assert "--pages needs --llm" in result.stderr

    def test_without_llm_every_link_is_followed(self):
        invoke("crawl", "https://example.com")

        assert FakeEngine.seen_settings.llm is None
        assert FakeEngine.seen_scope["navigator"] is None

    def test_failed_pages_are_written_and_counted_apart(self):
        FakeEngine.results = [*PAGES, FAILED]

        result = invoke("crawl", "https://example.com")

        assert result.exit_code == 0
        lines = [json.loads(line) for line in result.stdout.splitlines()]
        assert lines == [*PAGES, FAILED]
        assert "2 pages from example.com" in result.stderr
        assert "1 page could not be read" in result.stderr

    def test_only_failed_pages_is_a_failure(self):
        FakeEngine.results = [FAILED]

        result = invoke("crawl", "https://example.com")

        assert result.exit_code == 1
        assert "No pages found" in result.stderr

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
            ["https://example.com", "--follow", "wide"],
            ["https://example.com", "--content", "xml"],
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
        assert "python -m playwright install chromium" in result.stderr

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

    def test_follow_page_uses_run(self):
        FakeEngine.results = ["https://example.com/a"]

        result = invoke("links", "https://example.com", "--follow", "page")

        assert result.stdout.splitlines() == ["https://example.com/a"]
        assert FakeEngine.seen_scope["follow"] == "page"

    def test_passes_the_scope_to_the_run(self):
        FakeEngine.results = ["https://example.com/a"]

        invoke("links", "https://example.com", "-n", "3", "-i", "/blog/*")

        assert FakeEngine.seen_scope == {
            "max_pages": 3,
            "include_urls": ["/blog/*"],
            "exclude_urls": None,
        }


class TestSitemap:
    def test_prints_the_urls_found(self):
        seen = {}

        class FakeSiteMap:
            def __init__(self, settings):
                pass

            async def run(self, url, **options):
                seen.update(options)
                return ["https://example.com/a"]

        with patch.object(cli, "SiteMap", FakeSiteMap):
            result = invoke(
                "sitemap", "https://example.com", "-n", "3", "-i", "/blog/*"
            )

        assert result.exit_code == 0
        assert result.stdout.splitlines() == ["https://example.com/a"]
        assert seen == {"max_urls": 3, "include_urls": ["/blog/*"]}


class TestScrape:
    def test_warns_when_some_pages_fail(self):
        FakeEngine.results = [PAGES[0], FAILED]

        result = invoke("scrape", "https://example.com/", "https://example.com/x")

        assert result.exit_code == 0
        assert "1 page from example.com" in result.stderr
        assert "1 page could not be read" in result.stderr

    def test_passes_options_to_the_settings(self):
        invoke("scrape", "https://example.com/", "--content", "page", "--html")

        assert FakeEngine.seen_settings.content == "page"
        assert FakeEngine.seen_settings.keep_html is True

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
