<div align="center">

<img src="https://raw.githubusercontent.com/sayedshaun/onecrawler/main/docs/static/onecrawl_logo.svg" alt="Onecrawler" width="200"/>

# Onecrawler

### Crawling hard? Not anymore.

**Async Python crawling library with sitemap discovery, browser-based extraction, and LLM-powered structured output — one Settings object drives it all.**

[![CI](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml/badge.svg)](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11--3.14-blue.svg)](https://www.python.org/downloads/)
[![PyPI](https://img.shields.io/badge/pypi-onecrawler-2ea44f.svg)](https://pypi.org/project/onecrawler/)
[![Code style: black](https://img.shields.io/badge/code%20style-black-000000.svg)](https://github.com/psf/black)
[![Imports: isort](https://img.shields.io/badge/imports-isort-1674b1.svg)](https://pycqa.github.io/isort/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Installation](#installation) · [Quick Start](#quick-start) · [CLI](#command-line-interface) · [Documentation](https://sayedshaun.github.io/onecrawler/)

</div>

---

## Overview

Onecrawler helps you build maintainable crawling and extraction workflows without turning every project into a custom scraping script. One `Settings` object says how pages are read; each call says which pages to read.

**Recommended workflow:**

1. Use sitemaps first whenever possible.
2. Fall back to browser link extraction when sitemap coverage is missing or dynamic.
3. Read the final URL list as Markdown text, which costs no model calls.
4. Add an `LLM` and a Pydantic `schema` when you need typed fields.

```python
from onecrawler import LinkExtractor, Scraper, Settings

settings = Settings()

async with LinkExtractor(settings) as links:
    urls = await links.run("https://example.com", max_pages=100)

async with Scraper(settings) as scraper:
    pages = await scraper.run(urls)  # [{"url": ..., "title": ..., "text": ..., ...}, ...]
```

Every result has the same keys, whatever the settings: `url`, `title`, `author`, `date`, `content`, `text`, `data` and `error`. A key that does not apply is `None`, and a page that failed says why under `error`, so one bad page never stops a run.

---

## Features

| Capability | Details |
| --- | --- |
| **Sitemap discovery** | Resolves `robots.txt`, common sitemap paths, nested indexes, `.xml.gz`, feeds, and HTML fallback |
| **Browser link extraction** | Playwright-backed discovery for JavaScript-rendered or sitemap-poor sites |
| **URL filtering** | Wildcard path filters with `include_urls` and `exclude_urls` |
| **Content filtering** | Composable post-extraction filters by date, keywords, file type, and cosine similarity with `AND`/`OR`/`NOT` logic |
| **Async performance** | Tunable concurrency, retries and timeouts |
| **Text extraction** | `content="article"` keeps the main text with `trafilatura` (the whole page when it finds none); `content="page"` converts the whole page to Markdown |
| **Structured extraction** | An `LLM` fills a Pydantic `schema` for each page |
| **AI navigation** | A `Navigator` lets its LLM plan a section's listing pages: items, next page, "load more" |
| **Proxy support** | Proxy URLs, rotated in turn; a proxy that keeps failing is left out |
| **Browser controls** | Headless or visible, human-like scrolling, viewport, user agent, locale, timezone, headers and storage state |

---

## When To Use What

| Need | Use | Why |
| --- | --- | --- |
| Fast URL discovery from a public site | `SiteMap` | Simplest, fastest, and least expensive way to collect URLs |
| Links from one listing page | `LinkExtractor.run(url, follow="page")` | Reads the start page's same-site links |
| Discovery through the site's navigation | `LinkExtractor.run(url)` | Follows internal links until `max_pages` |
| Text of article pages | `Settings(content="article")`, the default | Deterministic and costs no model calls |
| Non-article pages (product, docs, dashboards) | `Settings(content="page")` | The whole page as Markdown, page chrome included |
| Every item of one section, through "next" and "load more" | `navigator=Navigator(llm=...)` / `--llm` | A model plans each kind of listing page once; the rest of the crawl needs no model |
| Typed fields or semantic normalization | `Settings(llm=LLM(...), schema=...)` | Produces schema-shaped output for downstream systems |

---

## Installation

```bash
pip install onecrawler
```

Install Playwright browser binaries when you use browser-backed crawling or scraping:

```bash
python -m playwright install chromium
```

> [!NOTE]
> Structured extraction works out of the box — no extra install is needed. It only requires an API key from your chosen provider (OpenAI, Google) or a running Ollama instance. See [Structured Extraction](#structured-extraction-with-a-schema) for details.

For local development (requires [uv](https://docs.astral.sh/uv/)):

```bash
git clone https://github.com/sayedshaun/onecrawler.git
cd onecrawler
uv sync --extra dev
uv run playwright install chromium
```

---

## Docker Support

OneCrawler provides an optimized Docker image that includes all necessary browser dependencies. This is the recommended way to run onecrawler in production or CI/CD environments.

### Build the Image
```bash
docker pull ghcr.io/sayedshaun/onecrawler:latest
```
> [!TIP]
You can rename it for convenience
```bash
docker tag ghcr.io/sayedshaun/onecrawler:latest onecrawler
```

### Run a Script with Docker
```bash
docker run -it --rm -v $(pwd):/app onecrawler python your_script.py
```
> [!NOTE]
> The script must be located at the root of the mounted volume.

### Run the Built-in CLI with Docker
```bash
docker run --rm onecrawler onecrawler crawl https://example.com --limit 20
```

---

## Command-Line Interface

For a quick one-off crawl without writing a script:

```bash
onecrawler install-browser                                   # once per machine
onecrawler crawl https://example.com -n 20                    # watch it in the terminal
onecrawler crawl https://example.com -n 20 -o pages.jsonl     # save the pages
onecrawler links https://example.com -i '/blog/*' > urls.txt  # list links only
onecrawler sitemap https://example.com                        # URLs from sitemaps, no browser

# Let a model plan the crawl of one section: items, next page, "load more"
onecrawler crawl https://example.com/news -n 200 --llm gpt-4o-mini

# Structured data with a model, after the crawl
onecrawler crawl https://example.com -n 20 --html -o pages.jsonl
onecrawler extract pages.jsonl --schema schema.py:Article -m gpt-4o-mini -o articles.jsonl
```

In a terminal you get live progress and a summary; piped or redirected, results stream as JSON lines. Run `onecrawler --help`, or see the [CLI guide](https://sayedshaun.github.io/onecrawler/cli/). Proxies and human-like browsing need the Python API below.

---

## Quick Start
```python
import asyncio

from onecrawler import Crawler, Settings
from onecrawler.utils import writer


async def main():
    async with Crawler(Settings(concurrency=5)) as crawler:
        pages = await crawler.run("https://example.com/", max_pages=100)

    writer.dump_json(pages, "output.json")


if __name__ == "__main__":
    asyncio.run(main())
```

`max_pages` is 50 when you leave it out, so a broad site never crawls forever by accident; pass a larger number for more, or `max_pages=None` for no cap.

## Separate Workflow

```python
import asyncio

from onecrawler import Browser, LinkExtractor, Scraper, Settings
from onecrawler.utils import writer


async def main():
    settings = Settings(concurrency=7, browser=Browser(human=True))

    async with LinkExtractor(settings) as links:
        urls = await links.run("https://www.example.com/", max_pages=10)

    async with Scraper(settings) as scraper:
        pages = await scraper.run(urls)

    writer.dump_json(pages, "output.json")


if __name__ == "__main__":
    asyncio.run(main())
```

`Browser(human=True)` pauses and scrolls each page to the bottom like a person would, which also loads lazy and infinite lists.

---

## Browser Link Extraction

Use browser extraction when sitemaps are incomplete, unavailable, or unable to expose JavaScript-rendered links.

```python
import asyncio

from onecrawler import LinkExtractor, Settings


async def main():
    async with LinkExtractor(Settings(concurrency=5)) as links:
        urls = await links.run(
            "https://example.com/news",
            max_pages=250,
            include_urls=["/news/*"],
        )

    print(f"Collected {len(urls)} links")


if __name__ == "__main__":
    asyncio.run(main())
```

> [!TIP]
> Use `include_urls` to keep discovery focused on relevant paths. For example, `["/blog/*", "/docs/*"]` prevents the crawler from wandering into auth pages, admin routes, or unrelated sections. `exclude_urls` leaves paths out.

> [!NOTE]
> By default discovery follows internal links across the site. Pass `follow="page"` when you only need the links on the start page — it's significantly faster.

---

## Content Filtering

Filter crawled results by date, keywords, file type, or semantic similarity. Filters are passed to `Crawler.run()` or `Crawler.stream()` and applied after content extraction.

```python
import asyncio
from onecrawler import Crawler, Settings
from onecrawler.filters import AND, by_date, by_keywords


async def main():
    settings = Settings(concurrency=5)

    # Keep only pages from 2025 that mention "python" or "async"
    content_filter = AND(
        by_date(start="2025-01-01", end="2025-12-31"),
        by_keywords(["python", "async"]),
    )

    async with Crawler(settings) as engine:
        results = await engine.run(
            "https://example.com/blog",
            max_pages=50,
            filters=content_filter,
        )

    print(f"Matched {len(results)} pages")


if __name__ == "__main__":
    asyncio.run(main())
```

### Available Filters

| Filter | Import | Purpose |
| --- | --- | --- |
| `by_date(start, end)` | `onecrawler.filters` | Keep items within a `YYYY-MM-DD` date range |
| `by_keywords(keywords)` | `onecrawler.filters` | Keep items whose text contains any keyword |
| `by_files(types)` | `onecrawler.filters` | Keep items by logical file type (`pdf`, `image`, `docx`, `text`) |
| `by_extension(extensions)` | `onecrawler.filters` | Keep items by URL file extension (`.pdf`, `.jpg`) |
| `by_cosine_similarity(query, threshold)` | `onecrawler.filters` | Keep items whose text is semantically similar to a query |

### Composing Filters

Use `AND`, `OR`, and `NOT` from `onecrawler.filters` to combine filters:

```python
from onecrawler.filters import AND, OR, NOT, by_date, by_keywords, by_files

# Pages from 2025 that mention "python" but are not PDFs
f = AND(
    by_date(start="2025-01-01"),
    by_keywords(["python"]),
    NOT(by_files(["pdf"])),
)

# Pages that mention "AI" or are from 2025
f = OR(
    by_keywords(["AI"]),
    by_date(start="2025-01-01", end="2025-12-31"),
)
```

### Streaming With Filters

Filters work with `Crawler.stream()` for real-time filtered output:

```python
async with Crawler(settings) as engine:
    async for item in engine.stream(
        "https://example.com/news",
        filters=by_cosine_similarity("climate policy", threshold=0.3),
    ):
        print(item["title"])
```

> [!TIP]
> Filters run after content extraction, so they work with any settings. A page that failed is never filtered out: it still arrives, with its `error`. Use `by_cosine_similarity` for topic-focused crawls and `by_date` to keep results fresh.

> [!NOTE]
> `by_date` reads each result's `date`, the publication date found on the page. Pages without a parseable date are excluded when a date filter is active.

---

## Structured Extraction With a Schema

Set an `llm` and a Pydantic `schema` when you need a strongly typed response shape instead of plain text. Each result then carries the schema instance under `data`.

```python
import asyncio
from typing import Optional

from pydantic import BaseModel

from onecrawler import LLM, Scraper, Settings


class ArticleSummary(BaseModel):
    title: str
    author: Optional[str] = None
    published_at: Optional[str] = None
    summary: str
    topics: list[str]


async def main():
    settings = Settings(
        llm=LLM("gpt-4o-mini"),  # the key comes from ONECRAWLER_API_KEY
        schema=ArticleSummary,
        concurrency=2,
    )

    async with Scraper(settings) as scraper:
        [page] = await scraper.run("https://example.com/articles/story")

    if page["error"]:
        print("Failed:", page["error"])
    else:
        print(page["data"].model_dump())


if __name__ == "__main__":
    asyncio.run(main())
```

> [!TIP]
> Keep `concurrency` low (2–4) for structured extraction. Each page triggers a model call; high concurrency can exhaust rate limits quickly and inflate costs.

> [!WARNING]
> Never hardcode your API key in source files. Leave `api_key` out and set the `ONECRAWLER_API_KEY` environment variable, or pass `api_key=os.environ["OPENAI_API_KEY"]`.

To extract from pages you already saved, use `Extractor(settings)`, or `onecrawler extract` on the command line.

### Supported Providers

| Provider | Requires | Models |
| --- | --- | --- |
| **OpenAI** | `api_key` (optional with a custom `base_url`) | GPT-4o, GPT-4o-mini, or any OpenAI-compatible server |
| **Google** | `api_key` | Gemini models |
| **Ollama** | `base_url` (no key needed) | Any locally hosted model |

> [!NOTE]
> Set `base_url` with the `openai` provider to target any OpenAI-compatible server (llama.cpp, vLLM, LM Studio, LocalAI, …). `api_key` is optional for those keyless endpoints — it is only required for the real `api.openai.com` default.

### Ollama Example

```python
settings = Settings(
    llm=LLM("llama3:8b", provider="ollama", base_url="http://localhost:11434/"),
    schema=ArticleSummary,
)
```

> [!NOTE]
> Ollama requires a running local instance. Install it from [ollama.com](https://ollama.com) and pull your model (`ollama pull llama3:8b`) before running.

> [!WARNING]
> onecrawler reaches Ollama through its OpenAI-compatible endpoint, which ignores `num_ctx`. Ollama's default context is small, so a long page is cut off: set a larger context on the model (`PARAMETER num_ctx 32768` in a Modelfile) or the server (`OLLAMA_CONTEXT_LENGTH=32768`).

---

## AI Navigation

A `Navigator` lets its LLM plan a section's listing pages: which links are the items, which link is the next page, which control loads more. It asks once per kind of listing page, so the rest of the crawl costs no model calls.

```python
from onecrawler import LLM, Crawler, Navigator, Settings

async with Crawler(Settings()) as crawler:
    pages = await crawler.run(
        "https://example.com/news",
        # Only the items on list pages 2 to 5.
        navigator=Navigator(llm=LLM("gpt-4o-mini"), pages=(2, 5)),
    )
```

Or say what to keep in words; the model reads it once, before the crawl, and the log says what it understood:

```python
navigator = Navigator(llm=LLM("gpt-4o-mini"), goal="news from 2020, pages 5 to 20")
```

---

## Proxy Support

Give proxies as URLs; they are used in turn, and a proxy that keeps failing is left out.

```python
from onecrawler import Settings

settings = Settings(
    proxies=[
        "http://proxy-1.example:8080",
        "http://user:pass@proxy-2.example:8080",
    ],
)
```

A failed page is tried again, through the next proxy, `retries` times (1 by default).

> [!TIP]
> For rate-limited targets, pair a proxy pool with a modest `concurrency` value to avoid triggering bans.

---

## Production Tips

> [!IMPORTANT]
> Split URL discovery and scraping into separate pipeline steps. Collecting all URLs first gives you a checkpoint to resume from if scraping fails partway through — without re-running discovery.

> [!TIP]
> Start with `SiteMap` before reaching for browser extraction. Sitemap-based discovery is faster, cheaper, and more complete on well-maintained sites. Fall back to `LinkExtractor` only when sitemaps are missing or stale.

> [!TIP]
> Use the default text extraction for bulk content. Reserve structured extraction for cases where you genuinely need schema-shaped output — it adds latency and cost at scale.

> [!TIP]
> On non-article pages (product listings, dashboards, docs), the article extractor may keep only a fragment. Set `content="page"` to keep the whole page, and `exclude_selectors=["nav", "footer"]` to leave page chrome out.

> [!NOTE]
> `timeout` is in seconds (30 by default). Coming from an older release that took milliseconds, a value such as `30000` is refused with a message that says so.

> [!CAUTION]
> Respect `robots.txt` and a site's terms of service before crawling. Onecrawler does not enforce crawl policies automatically — you are responsible for staying within allowed access patterns.

---

## License

Released under the [MIT License](LICENSE). See `LICENSE` for full terms.
