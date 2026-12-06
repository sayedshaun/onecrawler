---
title: Link Extraction
---

# Link Extraction Package

`LinkExtractor` finds a site's links in a real browser, without reading the pages.

!!! note "Use this after sitemaps"
    Browser link extraction is best when sitemaps are missing, incomplete, or unable
    to expose JavaScript-rendered links. If a sitemap is available, start with
    `SiteMap`.

## LinkExtractor

```python
from onecrawler import LinkExtractor, Settings

async with LinkExtractor(Settings()) as links:
    urls = await links.run("https://example.com", max_pages=100)
```

`run(url, *, max_pages=None, follow="site", include_urls=None, exclude_urls=None)`
returns the links found, as absolute URLs. `stream(url, ...)` yields them as they
are found, following links across the site, and takes the same arguments but
`follow`.

| Argument | Default | Use it for |
| --- | --- | --- |
| `max_pages` | `None` | Links to find, at most; `None` means 50 |
| `follow` | `"site"` | `"site"` follows same-site links; `"page"` takes only the start page's links |
| `include_urls` | `None` | Keep only links whose path matches one of these wildcards, such as `["/news/*"]` |
| `exclude_urls` | `None` | Leave out links whose path matches one of these |

`concurrency`, `timeout`, `proxies` and `browser` come from `Settings`.

!!! tip "Try the start page first"
    Use `follow="page"` on a listing page where all target links are visible. Follow
    the whole site only when you need to.

## Examples

### One Listing Page

```python
import asyncio

from onecrawler import LinkExtractor, Settings


async def main():
    async with LinkExtractor(Settings()) as links:
        urls = await links.run(
            "https://example.com/latest",
            follow="page",
            max_pages=50,
            include_urls=["/articles/*"],
        )
    print(urls)


asyncio.run(main())
```

### A Whole Section

```python
async with LinkExtractor(Settings(concurrency=5)) as links:
    async for url in links.stream(
        "https://example.com/docs", max_pages=300, include_urls=["/docs/*"]
    ):
        print(url)
```

!!! warning "Site crawls need guardrails"
    Always give `max_pages`, and `include_urls` whenever you only care about one
    section, such as `/news/*` or `/docs/*`.

### Lazy-Loaded Links

```python
from onecrawler import Browser, Settings

settings = Settings(browser=Browser(human=True))
```

`human=True` pauses, scrolls to the bottom until the page stops growing, and moves
the mouse, which loads links that appear only after scrolling. It slows every page,
so keep it off for normal pages.

## Performance Considerations

- **Memory usage**: each concurrent worker holds a browser page.
- **Concurrency**: start with 3-5 workers, increase gradually.
- **Timeouts**: raise `Settings(timeout=...)` for slow pages.

!!! note "Filtering happens on URL paths"
    `include_urls` should look like `"/articles/*"` or `"/docs/*"`, not full
    absolute URLs.
