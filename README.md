<div align="center">

<img src="https://raw.githubusercontent.com/sayedshaun/onecrawler/main/docs/static/onecrawl_logo.svg" alt="Onecrawler" width="200"/>

# Onecrawler

### Crawling hard? Not anymore.

**Async Python crawling: sitemap discovery, browser extraction, AI navigation and LLM-structured output, driven by one `Settings` object.**

[![CI](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml/badge.svg)](https://github.com/sayedshaun/onecrawler/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.11--3.14-blue.svg)](https://www.python.org/downloads/)
[![PyPI](https://img.shields.io/badge/pypi-onecrawler-2ea44f.svg)](https://pypi.org/project/onecrawler/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

[Install](#install) · [Quick start](#quick-start) · [Guides](#guides) · [CLI](#command-line) · [Documentation](https://sayedshaun.github.io/onecrawler/)

</div>

---

## Why Onecrawler

- **One settings object.** `Settings` says *how* pages are read; each call says *which* pages.
- **Cheap by default.** Sitemaps and plain text extraction cost no model calls; add a model only where it pays off.
- **Never stops on one bad page.** Every result has the same keys, and a failed page says why under `error`.

| Feature | What it does |
| --- | --- |
| Sitemap discovery | `robots.txt`, nested indexes, `.xml.gz`, feeds, with an HTML fallback |
| Browser link extraction | Playwright discovery for JavaScript-heavy or sitemap-poor sites |
| Text extraction | Main article text, or the whole page as Markdown |
| Structured extraction | An LLM fills your Pydantic schema for each page |
| AI navigation | An LLM plans a section's lists: items, next page, "load more", a goal in words |
| Filters | By URL path, date, keywords, file type or similarity, combined with `AND`/`OR`/`NOT` |
| Proxies and browser control | Rotating proxies, headless or visible, human-like scrolling, locale, headers |

---

## Install

```bash
pip install onecrawler
python -m playwright install chromium   # for browser-based crawling
```

<details>
<summary>Docker</summary>

The image includes the browser and its dependencies.

```bash
docker pull ghcr.io/sayedshaun/onecrawler:latest
docker tag ghcr.io/sayedshaun/onecrawler:latest onecrawler

docker run --rm onecrawler onecrawler crawl https://example.com -n 20   # the CLI
docker run -it --rm -v $(pwd):/app onecrawler python your_script.py    # a script in this folder
```

</details>

<details>
<summary>From source</summary>

Requires [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/sayedshaun/onecrawler.git
cd onecrawler
uv sync --extra dev
uv run playwright install chromium
```

</details>

---

## Quick Start

```python
import asyncio

from onecrawler import Crawler, Settings
from onecrawler.utils import writer


async def main():
    async with Crawler(Settings(concurrency=5)) as crawler:
        pages = await crawler.run("https://example.com", max_pages=100)
    writer.dump_json(pages, "output.json")


asyncio.run(main())
```

Each result is a dict with the same keys: `url`, `title`, `author`, `date`, `content`, `text`, `data` and `error`. A key that does not apply is `None`.

`max_pages` is 50 when left out, so a broad site never crawls forever by accident. Pass `max_pages=None` for no cap.

> The examples below show only the inside of `main()`.

---

## Choose the Right Tool

| You need | Use |
| --- | --- |
| URLs of a public site, fast | `SiteMap` |
| The links on one page | `LinkExtractor.run(url, follow="page")` |
| URLs found through the site's links | `LinkExtractor.run(url)` |
| Text of a list of URLs | `Scraper.run(urls)` |
| Discovery and text in one step | `Crawler.run(url)` or `Crawler.stream(url)` |
| Every story of one section, through "next" and "load more" | `Crawler.run(url, navigator=Navigator(...))` |
| Typed fields | `Settings(llm=LLM(...), schema=YourModel)` |

---

## Guides

### Discover URLs, then read them

Splitting the two gives you a checkpoint: if reading fails partway, the URL list is already saved.

```python
from onecrawler import LinkExtractor, Scraper, Settings, SiteMap

settings = Settings(concurrency=5)

urls = await SiteMap(settings).run("https://example.com", max_urls=1000)

# No usable sitemap? Follow the site's links instead.
async with LinkExtractor(settings) as links:
    urls = await links.run("https://example.com/news", max_pages=250, include_urls=["/news/*"])

async with Scraper(settings) as scraper:
    pages = await scraper.run(urls)
```

`include_urls` and `exclude_urls` take path wildcards such as `"/blog/*"`.

### Choose what text to keep

| Setting | Keeps |
| --- | --- |
| `Settings(content="article")` (default) | The main text, by `trafilatura` |
| `Settings(content="page")` | The whole page as Markdown; add `exclude_selectors=["nav", "footer"]` to drop page chrome |

### Filter results

```python
from onecrawler import Crawler, Settings
from onecrawler.filters import AND, NOT, by_date, by_files, by_keywords

settings = Settings()
keep = AND(
    by_date(start="2025-01-01", end="2025-12-31"),
    by_keywords(["python", "async"]),
    NOT(by_files(["pdf"])),
)

async with Crawler(settings) as crawler:
    pages = await crawler.run("https://example.com/blog", max_pages=50, filters=keep)
```

| Filter | Keeps pages |
| --- | --- |
| `by_date(start, end)` | Published within the range (`YYYY-MM-DD`); pages with no date found are left out |
| `by_keywords(words)` | Whose text contains any of the words |
| `by_files(types)` | Of a file type: `pdf`, `image`, `docx`, `text` |
| `by_extension(exts)` | With a URL extension such as `.pdf` |
| `by_cosine_similarity(query, threshold)` | Whose text is close in meaning to `query` |

Filters run after each page is read, with `run()` and `stream()` alike. A failed page is never filtered out, so you still see its `error`.

### Extract typed fields with an LLM

```python
from pydantic import BaseModel

from onecrawler import LLM, Scraper, Settings


class Article(BaseModel):
    title: str
    summary: str
    topics: list[str]


settings = Settings(llm=LLM("gpt-4o-mini"), schema=Article, concurrency=2)

async with Scraper(settings) as scraper:
    [page] = await scraper.run("https://example.com/articles/story")

print(page["error"] or page["data"].model_dump())
```

| `provider` | Reaches | Example |
| --- | --- | --- |
| `"openai"` (default) | OpenAI | `LLM("gpt-4o-mini")` |
| | Any OpenAI-compatible service: Groq, DeepSeek, Mistral, OpenRouter, Together, Fireworks, xAI | `LLM("deepseek-chat", base_url="https://api.deepseek.com/v1")` |
| | Local servers: llama.cpp, vLLM, LM Studio | `LLM("my-model", base_url="http://localhost:8080/v1")` |
| `"anthropic"` | Claude | `LLM("claude-haiku-5-5", provider="anthropic")` |
| `"google"` | Gemini | `LLM("gemini-2.5-flash", provider="google")` |
| `"ollama"` | Ollama | `LLM("llama3:8b", provider="ollama", base_url="http://localhost:11434/")` |

The API key comes from `ONECRAWLER_API_KEY`; local servers need none.

- Keep `concurrency` at 2–4: every page is a model call.
- Never put an API key in code; use the environment variable.
- Ollama's default context is small and cuts long pages off. Raise it with `OLLAMA_CONTEXT_LENGTH=32768`.
- For pages you already saved, use `Extractor(settings)` or `onecrawler extract`.

### Crawl a section with AI navigation

A `Navigator` asks its model, once per kind of listing page, which links are the items, which is the next page and which control loads more. The rest of the crawl needs no model.

```python
from onecrawler import LLM, Crawler, Navigator, Settings

llm = LLM("gpt-4o-mini")

async with Crawler(Settings()) as crawler:
    # The stories on list pages 2 to 5
    pages = await crawler.run("https://example.com/news", navigator=Navigator(llm=llm, pages=(2, 5)))

    # Or say what to keep, in words: a topic, dates and pages, in any mix
    pages = await crawler.run(
        "https://example.com/news",
        navigator=Navigator(llm=llm, goal="COVID-19 news from 2020"),
        include_urls=["/news/*"],  # keep only stories of this section
    )
```

- The model reads the goal once, before the crawl, and the log says what it understood.
- A topic is matched by headline on each list, so off-topic stories are never opened.
- A navigator may follow other lists to find more stories. Add `include_urls` to keep only one section's.

### Proxies and browser behaviour

```python
from onecrawler import Browser, Settings

settings = Settings(
    proxies=["http://proxy-1.example:8080", "http://user:pass@proxy-2.example:8080"],
    retries=2,
    browser=Browser(human=True),
)
```

- Proxies are used in turn; one that keeps failing is left out. A failed page is retried through the next proxy.
- `Browser(human=True)` pauses and scrolls each page like a person, which also loads lazy and infinite lists.
- A `429 Too Many Requests` answer is retried after the wait the server asks for. If many pages get one, lower `concurrency`.

---

## Command Line

```bash
onecrawler crawl https://example.com -n 20                    # watch it in the terminal
onecrawler crawl https://example.com -n 20 -o pages.jsonl     # save the pages
onecrawler links https://example.com -i '/blog/*' > urls.txt  # links only
onecrawler sitemap https://example.com                        # sitemap URLs, no browser

# AI navigation of one section, with a goal in words
onecrawler crawl https://example.com/news --llm gpt-4o-mini --goal 'COVID-19 news from 2020'

# Typed fields from saved pages
onecrawler crawl https://example.com -n 20 --html -o pages.jsonl
onecrawler extract pages.jsonl --schema schema.py:Article -m gpt-4o-mini -o articles.jsonl
```

In a terminal you get live progress and a summary; piped, results stream as JSON lines. Proxies and human-like browsing need the Python API. See `onecrawler --help` or the [CLI guide](https://sayedshaun.github.io/onecrawler/cli/).

---

## Good Practice

- **Start with `SiteMap`.** It is faster, cheaper and more complete than browser crawling on well-kept sites.
- **Use plain text extraction for bulk work.** Save structured extraction for when you need typed fields.
- **Respect `robots.txt` and each site's terms.** Onecrawler does not enforce crawl policies; that is up to you.

## Learn More

- [Configuration](https://sayedshaun.github.io/onecrawler/configuration/): every setting and crawl argument
- [Troubleshooting](https://sayedshaun.github.io/onecrawler/troubleshooting/): what each `error` means
- [Migration guide](https://sayedshaun.github.io/onecrawler/migration/): moving from the old settings classes
- [API reference](https://sayedshaun.github.io/onecrawler/api-reference/)

## License

[MIT](LICENSE)
