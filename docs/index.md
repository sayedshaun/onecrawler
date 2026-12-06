---
title: OneCrawler
hide:
  - navigation
---

<div class="hero" markdown>

<img src="static/onecrawl_logo.svg" alt="OneCrawler logo" class="hero-logo">

# OneCrawler

### Crawling hard? Not anymore.

**Async Python crawling library with sitemap discovery, browser-based extraction, and LLM-powered structured output — one Settings object drives it all.**

[![PyPI](https://img.shields.io/badge/pypi-onecrawler-6B45A7.svg)](https://pypi.org/project/onecrawler/)
[![CI](https://img.shields.io/badge/CI-passing-brightgreen.svg)](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/badge/coverage-85%25-orange.svg)](https://codecov.io/gh/sayedshaun/onecrawler)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](https://github.com/sayedshaun/onecrawler/blob/main/LICENSE)
[![Python](https://img.shields.io/badge/python-3.11--3.14-blue.svg)](https://www.python.org/downloads/)

[Get started](quick-start.md){ .md-button .md-button--primary }
[Installation](installation.md){ .md-button }
[View on GitHub](https://github.com/sayedshaun/onecrawler){ .md-button }

</div>

```python
from onecrawler import Scraper, Settings, SiteMap
from onecrawler.utils import writer


async def main():
    settings = Settings(concurrency=10)

    urls = await SiteMap(settings).run("https://example.com", include_urls=["/news/*"])

    async with Scraper(settings) as scraper:
        pages = await scraper.run(
            urls
        )  # [{"url": ..., "title": ..., "text": ...}, ...]

    writer.dump_json(pages, "output.json")
```

## Why OneCrawler

Many crawling projects start as small scripts and become hard to maintain once they
need retries, concurrency, browser rendering, sitemap fallback, URL filtering, and
structured extraction. OneCrawler gives those concerns one `Settings` object and a
few focused async engines, so production scripts stay readable.

<div class="grid cards" markdown>

-   :material-sitemap:{ .lg .middle } __Sitemap-first discovery__

    ---

    Collect URLs from `robots.txt`, sitemap indexes, `.xml.gz`, and feeds — no browser
    required. Falls back to HTML crawling only when needed.

    [:octicons-arrow-right-24: Sitemap discovery](packages/sitemap.md)

-   :material-web:{ .lg .middle } __Browser link extraction__

    ---

    Playwright-backed link discovery for JavaScript-rendered pages and sites without
    usable sitemaps: the start page's links, or the whole site.

    [:octicons-arrow-right-24: Link extraction](packages/link-extraction.md)

-   :material-text-box-search:{ .lg .middle } __Article text or typed data__

    ---

    The main text of each page by default, the whole page as Markdown, or a Pydantic
    `schema` filled in by an LLM.

    [:octicons-arrow-right-24: Scraping engine](packages/scraping.md)

-   :material-filter-variant:{ .lg .middle } __Composable filters__

    ---

    Filter extracted content by date, keywords, file type, or similarity — and combine
    predicates with `AND` / `OR` / `NOT`.

    [:octicons-arrow-right-24: Filters](packages/filters.md)

-   :material-lightning-bolt:{ .lg .middle } __Async & concurrent__

    ---

    Every engine is `async with`-managed with tunable concurrency, retries, and
    timeouts from a single `Settings` object.

    [:octicons-arrow-right-24: Configuration](configuration.md)

-   :material-server-network:{ .lg .middle } __Proxy rotation__

    ---

    Give a list of proxy URLs; they are used in turn by both the sitemap layer and
    the browser, and one that keeps failing is left out for a while.

    [:octicons-arrow-right-24: Settings](packages/settings.md)

</div>

!!! tip "Recommended first path"
    Start with sitemap discovery, store the URL list, then scrape those URLs in a
    separate step. This gives you cleaner retries and easier debugging.

## Choosing the right tool

| Goal | Use | Why |
| --- | --- | --- |
| Collect most public URLs quickly | `SiteMap(settings).run(url)` | Uses `robots.txt`, common sitemap paths, nested sitemap indexes, and optional HTML fallback |
| Inspect one listing page | `LinkExtractor` with `follow="page"` | Lower crawl cost and easier to reason about |
| Explore a site section | `LinkExtractor` or `Crawler` with `follow="site"` | Follows same-site links up to `max_pages` |
| Read the pages you already have | `Scraper` | Reads exactly the URLs you give, following no links |
| Produce strongly typed output | `Settings(llm=LLM(...), schema=MyModel)` | Each result's `data` is an instance of your model |
| Filter results by date, keywords, or topic | `onecrawler.filters` with `AND`/`OR`/`NOT` | Composable post-extraction filters keep only relevant content |
| Avoid noisy crawls | `include_urls=["/news/*"]` | Keeps discovery focused on URL paths you trust |

## The full workflow

Start with sitemap discovery whenever possible — it is the fastest, cleanest, and
least expensive way to collect URLs. If the site has no useful sitemap, use
`LinkExtractor`, then pass the final URL list to `Scraper`.

```python
import asyncio

from onecrawler import LinkExtractor, Scraper, Settings
from onecrawler.utils import writer


async def main():
    settings = Settings(concurrency=10)

    async with LinkExtractor(settings) as links:
        urls = await links.run(
            "https://example.com", max_pages=500, include_urls=["/news/*"]
        )
    print(f"Found {len(urls)} URLs")

    async with Scraper(settings) as scraper:
        pages = await scraper.run(urls)

    failed = [page for page in pages if page["error"]]
    print(f"Read {len(pages) - len(failed)} pages, {len(failed)} failed")
    writer.dump_json(pages, "output.json")


if __name__ == "__main__":
    asyncio.run(main())
```

!!! warning "Crawling needs boundaries"
    Always set `max_pages`, `include_urls`, `retries`, and `concurrency` to values
    that suit the target. Clear crawl boundaries protect both your job and the site.

## Production principles

- **Prefer sitemaps before crawling pages.** They are faster, friendlier to target
  sites, and usually more complete than what a browser can discover from navigation.
- **Constrain every job.** Pass `max_pages` and `include_urls` to each crawl, and set
  `concurrency`, `timeout`, and `retries` in `Settings`, so a crawl behaves
  predictably when the target site changes.
- **Read text by default.** It is cheaper and more repeatable; add an `llm` and a
  `schema` only when you need typed fields, or run `Extractor` over saved pages
  later.
- **Treat browser crawling as the heavier tool.** It is useful for JavaScript-rendered
  pages and dynamic link discovery, but has more moving parts than sitemap parsing.

## Where to next

<div class="grid cards" markdown>

-   :material-download:{ .lg .middle } __Installation__

    ---

    Package setup, browser requirements, and optional extras.

    [:octicons-arrow-right-24: Install OneCrawler](installation.md)

-   :material-rocket-launch:{ .lg .middle } __Quick start__

    ---

    First complete discovery and scraping workflows, end to end.

    [:octicons-arrow-right-24: Quick start](quick-start.md)

-   :material-cog:{ .lg .middle } __Configuration__

    ---

    Every `Settings` field, defaults, and how the engines use them.

    [:octicons-arrow-right-24: Configuration](configuration.md)

-   :material-swap-horizontal:{ .lg .middle } __Migrating__

    ---

    Coming from the old settings names? Every old name and what replaces it.

    [:octicons-arrow-right-24: Migration guide](migration.md)

</div>
