---
title: Settings Configuration
---

# Settings Package

`onecrawler.settings` holds four classes, all importable from `onecrawler`:

| Class | What it describes |
| --- | --- |
| `Settings` | What every engine shares: what to keep from each page, the LLM, and how to fetch |
| `Browser` | How the browser loads a page; `Settings(browser=...)` |
| `LLM` | A model: `Settings(llm=...)` for a schema, `Navigator(llm=...)` for navigation |
| `Navigator` | Lets its LLM plan a crawl's listing pages; `crawler.run(url, navigator=...)` |

Every field, its default, and how the engines use it is on the
[Settings](../configuration.md) page.

!!! tip "Treat settings as the crawl contract"
    One `Settings` serves every crawl and scrape; the scope of each crawl is given to
    `run()`. Explicit settings make crawls easier to review, reproduce, and operate.

## A Complete Example

```python
from pydantic import BaseModel

from onecrawler import LLM, Browser, Crawler, Navigator, Settings


class Article(BaseModel):
    title: str
    summary: str


settings = Settings(
    content="article",
    strip_links=True,
    llm=LLM("gpt-4o-mini", options={"temperature": 0}),
    schema=Article,
    concurrency=4,
    timeout=20,
    retries=2,
    proxies=["http://proxy.example:8080"],
    browser=Browser(human=True, settle=0),
)

async with Crawler(settings) as crawler:
    pages = await crawler.run(
        "https://example.com/news",
        max_pages=100,
        include_urls=["/news/*"],
        navigator=Navigator(llm=settings.llm, pages=(1, 3)),
    )
```

## Validation

Each class checks its fields when it is built and says what would work:

```python
Settings(timeout=30000)
# ValueError: timeout is in seconds; 30000 is over 8 hours (any value over 600)

Settings(schema=Article)
# ValueError: schema needs llm=: Settings(llm=LLM(...), schema=...)

Navigator(llm=LLM("gpt-4o-mini"), pages=(15, 10))
# ValueError: pages must run from low to high, such as (10, 15), got (15, 10)
```

Crawl arguments are checked when `run()` is called, before any page loads: a string
where a list of patterns belongs, an unknown `follow`, or `navigator` with
`follow="page"`. A `Navigator` without an `llm` fails as it is built.

## Settings from the Environment

`LLM` reads its key from `ONECRAWLER_API_KEY` when none is given. Other values can
come from wherever you keep configuration:

```python
import os

from onecrawler import Settings

settings = Settings(
    concurrency=int(os.getenv("CRAWLER_CONCURRENCY", "10")),
    timeout=float(os.getenv("CRAWLER_TIMEOUT", "30")),
)
```

## Best Practices

1. **Scope every crawl**: give `max_pages` and `include_urls` to `run()`.
2. **Keep the timeout in seconds**: `timeout=30`, not `30000`.
3. **Keep keys out of code**: use `ONECRAWLER_API_KEY`.
4. **Build settings early**: invalid values fail before a long crawl begins.
