<div align="center">

<img src="https://raw.githubusercontent.com/sayedshaun/onecrawler/main/docs/static/onecrawl_logo.svg" alt="Onecrawler" width="200"/>

# Onecrawler

### Crawling hard? Not anymore.

**Async Python crawling library with sitemap discovery, browser-based extraction, and LLM-powered structured output — one Settings object drives it all.**

[![CI](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml/badge.svg)](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11--3.14-blue.svg)](https://www.python.org/downloads/)
[![PyPI](https://img.shields.io/badge/pypi-onecrawler-2ea44f.svg)](https://pypi.org/project/onecrawler/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**[Documentation](https://sayedshaun.github.io/onecrawler/)**

</div>

---

## Features

- **Sitemap discovery**: fast URL lists from `robots.txt`, sitemaps and feeds, no browser needed
- **Browser crawling**: Playwright for JavaScript-heavy sites, with human-like scrolling and proxies
- **Text extraction**: the main article text, or the whole page as Markdown
- **AI navigation**: a model plans a section's lists ("next", "load more") from a goal in words
- **Structured output**: an LLM fills your Pydantic schema; OpenAI, Claude, Gemini, Ollama or any OpenAI-compatible server
- **Filters**: by URL, date, keywords, file type or meaning
- **Command line**: crawl without writing a script

## Install

```bash
pip install onecrawler
python -m playwright install chromium
```

Or with Docker: `docker pull ghcr.io/sayedshaun/onecrawler:latest` ([details](https://sayedshaun.github.io/onecrawler/installation/)).

## Quick Start

```python
import asyncio

from onecrawler import Crawler, Settings


async def main():
    async with Crawler(Settings()) as crawler:
        pages = await crawler.run("https://example.com", max_pages=20)
    for page in pages:
        print(page["error"] or page["title"])


asyncio.run(main())
```

Every result has the same keys: `url`, `title`, `author`, `date`, `content`, `text`, `data` and `error`. A failed page says why under `error`, so one bad page never stops a run.

## Which Tool to Use

| You need | Use |
| --- | --- |
| A site's URLs, fast and without a browser | `SiteMap` |
| URLs found by following the site's links | `LinkExtractor` |
| The text of URLs you already have | `Scraper` |
| Discovery and text in one step | `Crawler` |
| Every story of one section, through "next" and "load more" | `Crawler` with a `Navigator` |
| Typed fields instead of text | `Settings(llm=..., schema=...)` |

## At a Glance

The snippets run inside an `async` function, as in the quick start.

**Find URLs, then read them** ([guide](https://sayedshaun.github.io/onecrawler/packages/sitemap/))

```python
urls = await SiteMap(settings).run(
    "https://example.com", max_urls=500, include_urls=["/blog/*"]
)

async with Scraper(settings) as scraper:
    pages = await scraper.run(urls)
```

**Crawl one section with AI navigation** ([guide](https://sayedshaun.github.io/onecrawler/configuration/#navigator))

```python
navigator = Navigator(llm=LLM("gpt-4o-mini"), goal="COVID-19 news from 2020")
pages = await crawler.run(
    "https://example.com/news", navigator=navigator, include_urls=["/news/*"]
)
```

**Get typed fields** ([guide](https://sayedshaun.github.io/onecrawler/configuration/#llm))

```python
class Article(BaseModel):
    title: str
    summary: str


settings = Settings(llm=LLM("claude-haiku-5-5", provider="anthropic"), schema=Article)
```

**Keep only some pages** ([guide](https://sayedshaun.github.io/onecrawler/packages/filters/))

```python
keep = AND(by_date(start="2025-01-01"), by_keywords(["python"]))
pages = await crawler.run("https://example.com/blog", filters=keep)
```

**From the command line** ([guide](https://sayedshaun.github.io/onecrawler/cli/))

```bash
onecrawler crawl https://example.com -n 20 -o pages.jsonl
onecrawler sitemap https://example.com > urls.txt
onecrawler crawl https://example.com/news --llm gpt-4o-mini --goal 'COVID-19 news from 2020'
```

## Documentation

| Read | For |
| --- | --- |
| [Quick start](https://sayedshaun.github.io/onecrawler/quick-start/) | Choosing a workflow and the shape of a result |
| [Configuration](https://sayedshaun.github.io/onecrawler/configuration/) | Every setting: LLM providers, AI navigation, browser, proxies |
| [Command line](https://sayedshaun.github.io/onecrawler/cli/) | Every command and option |
| [Filters](https://sayedshaun.github.io/onecrawler/packages/filters/) | Keeping pages by date, keywords, type or meaning |
| [Installation](https://sayedshaun.github.io/onecrawler/installation/) | Docker and platform notes |
| [Troubleshooting](https://sayedshaun.github.io/onecrawler/troubleshooting/) | What each `error` means |
| [Migration guide](https://sayedshaun.github.io/onecrawler/migration/) | Moving from the old settings classes |

## Development

```bash
git clone https://github.com/sayedshaun/onecrawler.git
cd onecrawler
make install                         # dev extras and git hooks
uv run playwright install chromium
make                                 # lists the tasks: test, lint, docs
```

Please respect `robots.txt` and each site's terms; Onecrawler does not enforce them.

## License

Onecrawler is released under the [MIT License](LICENSE), © 2026 Sayed Shaun.

You may use, copy, change and share it, in free or paid work, as long as you keep the copyright and license notice. It comes as is, without warranty.
