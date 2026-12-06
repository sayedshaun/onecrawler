"""The ``onecrawler`` commands: crawl, links, sitemap, scrape and install-browser.

``extract`` lives in its own module.
"""

import subprocess
import sys
from contextlib import aclosing
from enum import Enum
from pathlib import Path
from typing import Annotated, AsyncIterator, Callable, List, Optional, Tuple
from urllib.parse import urlparse

import typer

from ..crawler import Crawler, LinkExtractor, Scraper
from ..crawler.map.sitemap import SiteMap
from ..crawler.scope import DEFAULT_MAX_PAGES, NO_LIMIT, check_scope
from ..settings import LLM, Browser, Navigator, Settings
from ..version import __version__
from .display import (
    Display,
    console,
    error,
    log_level,
    page_line,
    setup_logging,
    url_line,
)
from .errors import CommandFailed, run
from .output import Sink, open_sink

app = typer.Typer(
    name="onecrawler",
    help=(
        "Crawl websites and extract their content.\n\n"
        "In a terminal you see live progress; piped or redirected, results "
        "stream as JSON lines (pages) or one URL per line (links, sitemap)."
    ),
    no_args_is_help=True,
    rich_markup_mode="rich",
    context_settings={"help_option_names": ["-h", "--help"]},
    pretty_exceptions_show_locals=False,
)


class Follow(str, Enum):
    site = "site"
    page = "page"


class Content(str, Enum):
    article = "article"
    page = "page"


def _http_url(value: str) -> str:
    # Without a scheme the browser cannot navigate at all, and the run would end
    # with nothing to show and no clear reason.
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise typer.BadParameter(f"must be an http:// or https:// URL, got {value!r}")
    return value


def _http_urls(values: List[str]) -> List[str]:
    return [_http_url(value) for value in values]


_CRAWL = "Crawl"
_FILTER = "Filtering"
_EXTRACT = "Extraction"
_OUTPUT = "Output"
_BROWSER = "Browser"
_NAVIGATE = "AI navigation"

Url = Annotated[
    str, typer.Argument(callback=_http_url, help="Start URL (http:// or https://).")
]
Limit = Annotated[
    int,
    typer.Option(
        "--limit",
        "-n",
        min=1,
        help="Maximum number of results.",
        rich_help_panel=_CRAWL,
    ),
]
CrawlLimit = Annotated[
    Optional[int],
    typer.Option(
        "--limit",
        "-n",
        min=1,
        help="Maximum number of results. Default 50, or none with --pages.",
        rich_help_panel=_CRAWL,
        show_default=False,
    ),
]
Concurrency = Annotated[
    int,
    typer.Option(
        "--concurrency",
        "-c",
        min=1,
        help="Browser pages working at once.",
        rich_help_panel=_CRAWL,
    ),
]
FollowLinks = Annotated[
    Follow,
    typer.Option(
        "--follow",
        help="[b]site[/b] follows links page to page; [b]page[/b] takes only the "
        "start page's links.",
        rich_help_panel=_CRAWL,
    ),
]
Include = Annotated[
    Optional[List[str]],
    typer.Option(
        "--include",
        "-i",
        metavar="PATTERN",
        help="Only follow paths matching this wildcard, e.g. '/blog/*'. Repeatable.",
        rich_help_panel=_FILTER,
    ),
]
Exclude = Annotated[
    Optional[List[str]],
    typer.Option(
        "--exclude",
        "-e",
        metavar="PATTERN",
        help="Skip paths matching this wildcard, e.g. '/tag/*'. Repeatable.",
        rich_help_panel=_FILTER,
    ),
]
PageContent = Annotated[
    Content,
    typer.Option(
        "--content",
        help="[b]article[/b] keeps the main text, or the whole page when it has "
        "none; [b]page[/b] converts the whole page to Markdown.",
        rich_help_panel=_EXTRACT,
    ),
]
ExcludeSelector = Annotated[
    Optional[List[str]],
    typer.Option(
        "--exclude-selector",
        metavar="CSS",
        help="Remove elements matching this CSS selector before the page is "
        "read, e.g. 'nav'. Repeatable.",
        rich_help_panel=_EXTRACT,
    ),
]
StripLinks = Annotated[
    bool,
    typer.Option(
        "--strip-links",
        help="Leave link URLs (keeping their text), images, menus and other page "
        "chrome out of the text.",
        rich_help_panel=_EXTRACT,
    ),
]
Output = Annotated[
    Optional[Path],
    typer.Option(
        "--output",
        "-o",
        dir_okay=False,
        help="Write results to this file: [b].json[/b] for one array, anything "
        "else for one result per line.",
        rich_help_panel=_OUTPUT,
    ),
]
KeepHtml = Annotated[
    bool,
    typer.Option(
        "--html",
        help="Keep each page's rendered HTML in its result, for [b]onecrawler "
        "extract[/b] to read later.",
        rich_help_panel=_OUTPUT,
    ),
]
JsonOutput = Annotated[
    bool,
    typer.Option(
        "--json",
        help="Print results to stdout even in a terminal.",
        rich_help_panel=_OUTPUT,
    ),
]
Verbose = Annotated[
    int,
    typer.Option(
        "--verbose",
        "-v",
        count=True,
        help="List every result; -vv adds the library's logs, -vvv debug detail.",
        rich_help_panel=_OUTPUT,
    ),
]
Quiet = Annotated[
    bool,
    typer.Option(
        "--quiet",
        "-q",
        help="Show only errors: no progress, no summary.",
        rich_help_panel=_OUTPUT,
    ),
]
ShowBrowser = Annotated[
    bool,
    typer.Option(
        "--show-browser",
        help="Open a visible browser window, to watch what the crawler sees.",
        rich_help_panel=_BROWSER,
    ),
]
Timeout = Annotated[
    int,
    typer.Option(
        "--timeout",
        "-t",
        min=1,
        metavar="SECONDS",
        help="Give up on a page that takes longer than this to load.",
        rich_help_panel=_BROWSER,
    ),
]

NavigateWith = Annotated[
    Optional[str],
    typer.Option(
        "--llm",
        metavar="MODEL",
        help="Let this model plan the crawl: once per kind of listing page it "
        "names the item links, the next page, the [b]load more[/b] control and "
        "the links to more of the list; every other page costs no model call.",
        rich_help_panel=_NAVIGATE,
        show_default=False,
    ),
]
NavigateBaseUrl = Annotated[
    Optional[str],
    typer.Option(
        "--llm-base-url",
        help="The OpenAI-compatible API to call, if not OpenAI's own.",
        rich_help_panel=_NAVIGATE,
        show_default=False,
    ),
]
NavigateApiKey = Annotated[
    Optional[str],
    typer.Option(
        "--llm-api-key",
        envvar="ONECRAWLER_API_KEY",
        help="The provider's API key; not needed for a local server.",
        rich_help_panel=_NAVIGATE,
        show_default=False,
    ),
]
LoadMore = Annotated[
    int,
    typer.Option(
        "--load-more",
        min=0,
        metavar="CLICKS",
        help="Clicks, at most, on a listing page's [b]load more[/b] control.",
        rich_help_panel=_NAVIGATE,
    ),
]


def _page_range(value: Optional[str]) -> Optional[Tuple[int, int]]:
    if value is None:
        return None
    first, _, last = value.partition("-")
    try:
        pages = (int(first), int(last or first))
    except ValueError:
        raise typer.BadParameter("give pages as FIRST-LAST, e.g. 10-15") from None
    if not 1 <= pages[0] <= pages[1]:
        raise typer.BadParameter("pages count from 1, first before last: e.g. 10-15")
    return pages


Pages = Annotated[
    Optional[str],
    typer.Option(
        "--pages",
        metavar="FIRST-LAST",
        help="With --llm, keep only the stories on these pages of the list, "
        "e.g. 10-15; each [b]load more[/b] click counts as a page.",
        rich_help_panel=_NAVIGATE,
        show_default=False,
    ),
]
Goal = Annotated[
    Optional[str],
    typer.Option(
        "--goal",
        metavar="WORDS",
        help="With --llm, what to keep, in words: "
        "[b]'COVID-19 news from 2020'[/b] or [b]'pages 5 to 20'[/b]. "
        "The model reads it once, and the log says what it understood.",
        rich_help_panel=_NAVIGATE,
        show_default=False,
    ),
]


def _llm(model: str, base_url: Optional[str], api_key: Optional[str]) -> LLM:
    return LLM(model, base_url=base_url, api_key=api_key, options={"temperature": 0})


def _version(value: bool) -> None:
    if value:
        typer.echo(f"onecrawler {__version__}")
        raise typer.Exit()


@app.callback()
def _main(
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            "-V",
            callback=_version,
            is_eager=True,
            help="Show the version and exit.",
        ),
    ] = False,
) -> None:
    pass


def _settings(
    verbose: int,
    quiet: bool,
    show_browser: bool = False,
    timeout: int = 30,
    **fields,
) -> Settings:
    setup_logging(log_level(verbose, quiet))
    return Settings(
        timeout=timeout,
        browser=Browser(headless=not show_browser),
        **fields,
    )


def _destination(output: Optional[Path], json_output: bool) -> Sink:
    """Results go to ``output``, else to stdout unless a person is reading it."""
    if output is not None:
        return open_sink(output)
    if json_output or not sys.stdout.isatty():
        return open_sink(None)
    return Sink.discard()


def _display(sink: Sink, quiet: bool, verbose: int) -> Display:
    # Results printed to a terminal are progress enough; a bar redrawn under
    # them would tear the lines apart.
    printing_to_terminal = sink.is_stdout and sys.stdout.isatty()
    return Display(quiet=quiet or printing_to_terminal, every_result=verbose >= 1)


async def _emit(
    results: AsyncIterator,
    sink: Sink,
    display: Display,
    describe: Callable[[object], str],
) -> int:
    """Writes every result, failed pages too, and returns how many failed."""
    failed = 0
    # aclosing: an error raised here (a closed pipe, say) would otherwise leave the
    # generator, and the crawl workers behind it, running while the browser closes.
    async with aclosing(results):
        async for item in results:
            sink.write(item)
            if isinstance(item, dict) and item.get("error") is not None:
                failed += 1
            display.advance(describe(item))
    return failed


def _finish(
    sink: Sink,
    display: Display,
    noun: str,
    url: str,
    output: Optional[Path],
    failed: int = 0,
) -> None:
    found = sink.count - failed
    if found == 0:
        error(
            f"No {noun}s found at {url}.",
            hint="Check that the URL loads in a browser; -v shows what happened.",
        )
        raise CommandFailed()

    where = f" → {output}" if output else ""
    plural = noun if found == 1 else f"{noun}s"
    display.success(f"{found} {plural} from {urlparse(url).netloc}{where}")
    if failed:
        display.warning(
            f"{failed} {noun if failed == 1 else noun + 's'} could not be read; "
            'their results say why under "error".'
        )
    if sink.is_preview and not display.quiet:
        console.print(
            "  [dim]Not saved: add -o results.jsonl to keep them, or --json "
            "to print them.[/]"
        )


# Examples sit in the epilog: the docstring formatter would break their URLs apart.
_CRAWL_EXAMPLES = (
    "[dim]onecrawler crawl https://example.com -n 20 -o pages.jsonl\n\n"
    "onecrawler crawl https://example.com/news --llm gpt-4o-mini --pages 2-5\n\n"
    "onecrawler crawl https://example.com/news --llm gpt-4o-mini "
    "--goal 'COVID-19 news from 2020'"
    "[/dim]"
)


@app.command(epilog=_CRAWL_EXAMPLES)
def crawl(
    url: Url,
    limit: CrawlLimit = None,
    concurrency: Concurrency = 10,
    follow: FollowLinks = Follow.site,
    include: Include = None,
    exclude: Exclude = None,
    content: PageContent = Content.article,
    exclude_selector: ExcludeSelector = None,
    strip_links: StripLinks = False,
    output: Output = None,
    keep_html: KeepHtml = False,
    json_output: JsonOutput = False,
    verbose: Verbose = 0,
    quiet: Quiet = False,
    show_browser: ShowBrowser = False,
    timeout: Timeout = 30,
    llm: NavigateWith = None,
    llm_base_url: NavigateBaseUrl = None,
    llm_api_key: NavigateApiKey = None,
    load_more: LoadMore = 20,
    pages: Pages = None,
    goal: Goal = None,
) -> None:
    """Crawl a site from URL and read each page it keeps."""
    page_range = _page_range(pages)
    if page_range and llm is None:
        raise typer.BadParameter("--pages needs --llm, which finds the pages")
    if goal is not None and llm is None:
        raise typer.BadParameter("--goal needs --llm, which reads it")
    navigator = (
        Navigator(
            llm=_llm(llm, llm_base_url, llm_api_key),
            goal=goal,
            pages=page_range,
            max_load_more=load_more,
        )
        if llm
        else None
    )
    settings = _settings(
        verbose,
        quiet,
        show_browser,
        timeout,
        concurrency=concurrency,
        content=content.value,
        exclude_selectors=exclude_selector,
        strip_links=strip_links,
        keep_html=keep_html,
    )
    scope = dict(
        max_pages=DEFAULT_MAX_PAGES if limit is None else limit,
        follow=follow.value,
        include_urls=include,
        exclude_urls=exclude,
        navigator=navigator,
    )
    sink = _destination(output, json_output)
    display = _display(sink, quiet, verbose)

    async def go() -> None:
        failed = 0
        try:
            cap = check_scope(scope["max_pages"], follow.value, navigator)
            total = None if cap >= NO_LIMIT else cap
            with display.track(f"Crawling {urlparse(url).netloc}", total=total):
                async with Crawler(settings) as crawler:
                    failed = await _emit(
                        crawler.stream(url, **scope),
                        sink,
                        display,
                        lambda item: page_line(item, url),
                    )
        finally:
            sink.close()
        _finish(sink, display, "page", url, output, failed)

    run(go())


@app.command()
def links(
    url: Url,
    limit: Limit = 50,
    concurrency: Concurrency = 10,
    follow: FollowLinks = Follow.site,
    include: Include = None,
    exclude: Exclude = None,
    output: Output = None,
    json_output: JsonOutput = False,
    verbose: Verbose = 0,
    quiet: Quiet = False,
    show_browser: ShowBrowser = False,
    timeout: Timeout = 30,
) -> None:
    """List the links of a site, without reading the pages.

    [dim]onecrawler links https://example.com -i '/blog/*' > urls.txt[/dim]
    """
    settings = _settings(verbose, quiet, show_browser, timeout, concurrency=concurrency)
    scope = dict(max_pages=limit, include_urls=include, exclude_urls=exclude)
    sink = _destination(output, json_output)
    display = _display(sink, quiet, verbose)

    async def discovered(extractor: LinkExtractor) -> AsyncIterator[str]:
        # Following the site streams; the start page alone is read in one go.
        if follow is Follow.site:
            async with aclosing(extractor.stream(url, **scope)) as stream:
                async for link in stream:
                    yield link
            return
        for link in await extractor.run(url, follow="page", **scope):
            yield link

    async def go() -> None:
        try:
            with display.track(
                f"Finding links on {urlparse(url).netloc}", limit, unit="links"
            ):
                async with LinkExtractor(settings) as extractor:
                    await _emit(
                        discovered(extractor),
                        sink,
                        display,
                        lambda link: url_line(link, url),
                    )
        finally:
            sink.close()
        _finish(sink, display, "link", url, output)

    run(go())


@app.command()
def sitemap(
    url: Url,
    limit: Annotated[
        int,
        typer.Option(
            "--limit",
            "-n",
            min=1,
            help="Maximum number of URLs.",
            rich_help_panel=_CRAWL,
        ),
    ] = 500,
    include: Include = None,
    output: Output = None,
    json_output: JsonOutput = False,
    verbose: Verbose = 0,
    quiet: Quiet = False,
) -> None:
    """List a site's URLs from robots.txt and its sitemaps, without a browser.

    [dim]onecrawler sitemap https://example.com -o urls.json[/dim]
    """
    settings = _settings(verbose, quiet)
    sink = _destination(output, json_output)
    display = _display(sink, quiet, verbose)

    async def go() -> None:
        try:
            with display.track(f"Reading sitemaps of {urlparse(url).netloc}", None):
                urls = await SiteMap(settings).run(
                    url, max_urls=limit, include_urls=include
                )
            for found in urls:
                sink.write(found)
                if display.show_items:
                    console.print(url_line(found, url))
        finally:
            sink.close()
        _finish(sink, display, "URL", url, output)

    run(go())


@app.command()
def scrape(
    urls: Annotated[
        List[str],
        typer.Argument(
            callback=_http_urls, help="One or more page URLs.", show_default=False
        ),
    ],
    concurrency: Concurrency = 10,
    content: PageContent = Content.article,
    exclude_selector: ExcludeSelector = None,
    strip_links: StripLinks = False,
    output: Output = None,
    keep_html: KeepHtml = False,
    json_output: JsonOutput = False,
    verbose: Verbose = 0,
    quiet: Quiet = False,
    show_browser: ShowBrowser = False,
    timeout: Timeout = 30,
) -> None:
    """Read the given pages, without following their links.

    [dim]onecrawler scrape https://example.com/a https://example.com/b -o pages.json[/dim]
    """
    settings = _settings(
        verbose,
        quiet,
        show_browser,
        timeout,
        concurrency=concurrency,
        content=content.value,
        exclude_selectors=exclude_selector,
        strip_links=strip_links,
        keep_html=keep_html,
    )
    sink = _destination(output, json_output)
    display = _display(sink, quiet, verbose)
    first = urls[0]

    async def go() -> None:
        failed = 0
        try:
            with display.track("Scraping", total=len(urls), exact_total=True):
                async with Scraper(settings) as scraper:
                    failed = await _emit(
                        scraper.stream(urls),
                        sink,
                        display,
                        lambda item: page_line(item, first),
                    )
        finally:
            sink.close()
        _finish(sink, display, "page", first, output, failed)

    run(go())


@app.command("install-browser")
def install_browser(
    with_deps: Annotated[
        bool,
        typer.Option(
            "--with-deps",
            help="Also install the system libraries Chromium needs (Linux; may "
            "ask for sudo).",
        ),
    ] = False,
) -> None:
    """Download the Chromium OneCrawler drives; needed once per machine."""
    command = [sys.executable, "-m", "playwright", "install", "chromium"]
    if with_deps:
        command.append("--with-deps")

    console.print("Installing Chromium for Playwright…")
    code = subprocess.call(command)
    if code != 0:
        error("Chromium could not be installed; see the output above.")
        raise typer.Exit(code)
    console.print("[green]✓[/] Chromium is ready.")


def main() -> None:
    # Click treats a bare command as a usage error (exit 2); asking for the overview
    # is not one.
    app(args=sys.argv[1:] or ["--help"])
