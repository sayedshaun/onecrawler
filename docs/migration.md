---
title: Migration guide
---

# Migrating to the New Settings

The settings were redesigned once, to be small and to stay that way. There is no
compatibility layer: an old name raises a `TypeError` at once, so a script cannot
run half on the old meaning. This page lists every old name and what replaces it.

## In Short

```python
# Before
from onecrawler import Crawler, LLMSettings, ProxySettings, Settings

settings = Settings(
    link_extraction_limit=100,
    include_link_patterns=["/news/*"],
    scraping_strategy="genai",
    genai=LLMSettings(
        provider="openai", model_name="gpt-4o-mini", output_schema=Article
    ),
    proxies=[ProxySettings(server="http://proxy.example:8080")],
    max_retries=3,
)
async with Crawler(settings) as crawler:
    pages = await crawler.run("https://example.com/news")
for page in pages:
    print(page["result"])

# After
from onecrawler import LLM, Crawler, Settings

settings = Settings(
    llm=LLM("gpt-4o-mini"),
    schema=Article,
    proxies=["http://proxy.example:8080"],
    retries=2,
)
async with Crawler(settings) as crawler:
    pages = await crawler.run(
        "https://example.com/news", max_pages=100, include_urls=["/news/*"]
    )
for page in pages:
    print(page["data"] or page["error"])
```

Four ideas carry the change:

1. **Which pages to visit is an argument of the crawl**, not a setting:
   `crawler.run(url, max_pages=..., include_urls=...)`.
2. **Every result has the same keys**, and failed pages are in the results with
   `error` set.
3. **One `LLM`** serves both the `schema` and the `Navigator`.
4. **Times are in seconds** everywhere.

## Settings

| Before | After |
| --- | --- |
| `link_extraction_limit` | `run(max_pages=...)` on `Crawler` and `LinkExtractor`; `SiteMap(...).run(max_urls=...)` |
| `link_extraction_strategy="deep"` | `run(follow="site")`, the default |
| `link_extraction_strategy="shallow"` | `run(follow="page")` |
| `include_link_patterns` | `run(include_urls=...)` |
| `exclude_link_patterns` | `run(exclude_urls=...)` |
| `scraping_strategy="heuristic"` | `content="article"`, the default |
| `scraping_strategy="markdownify"` | `content="page"` |
| `scraping_strategy="genai"` + `genai=LLMSettings(...)` | `llm=LLM(...)` + `schema=...` |
| `scraping_output_format` | Removed: text is always Markdown, under `"text"` |
| `navigator=LLMSettings(...)` | `run(navigator=Navigator(llm=LLM(...)))` |
| `listing_pages=(10, 15)` | `Navigator(pages=(10, 15))` |
| `max_load_more` | `Navigator(max_load_more=...)` |
| `max_retries=2` (attempts in all) | `retries=1` (attempts after the first) |
| `request_timeout` (seconds) | `timeout` (seconds) |
| `retry_delay` | Removed: a failed load is tried again with twice the time instead |
| `proxies=[ProxySettings(server=..., username=..., password=...)]` | `proxies=["http://user:pass@host:8080"]` |
| `proxy_rotation_method` | Removed: proxies are used in turn |
| `browser_settings=BrowserSettings(...)` | `browser=Browser(...)` |
| `human_behavior_settings=HumanBehaviorSettings(...)` | `browser=Browser(human=True)` |
| `show_progress=True` | `progress=False`; progress bars are now off by default |
| `logging_level` | Removed: configure Python's `logging` yourself |
| `sitemap=SitemapSettings(...)` | Arguments of `SiteMap(...)` and `SiteMap(...).run(...)`, below |

`content`, `strip_links`, `exclude_selectors`, `keep_html` and `concurrency` keep
their names. `exclude_selectors` and `strip_links` now apply to either `content`.

## LLMSettings → LLM

| Before | After |
| --- | --- |
| `model_name` | `name`, the first positional argument: `LLM("gpt-4o-mini")` |
| `provider` (required) | `provider`, default `"openai"` |
| `api_key` | `api_key`, falling back to `ONECRAWLER_API_KEY` |
| `base_url` | `base_url` |
| `output_schema` | `Settings(schema=...)` |
| `provider_kwargs` | `options` |
| `timeout` (default none) | `timeout`, default `120` |
| `think` | `think` |

## BrowserSettings → Browser

| Before | After |
| --- | --- |
| `timeout=30000` (ms) | `Settings(timeout=30)` (seconds) |
| `settle_delay=1500` (ms) | `settle=1.5` (seconds) |
| `timezone_id="Asia/Dhaka"` | `timezone=None`: the machine's own |
| `extra_http_headers` | `headers` |
| `proxy` | `Settings(proxies=[...])` |
| `headless`, `wait_until`, `user_agent`, `locale`, `viewport`, `args`, `channel`, `executable_path`, `storage_state` | Same names |
| `screen`, `no_viewport`, `geolocation`, `permissions`, `java_script_enabled`, `bypass_csp`, `ignore_https_errors`, `offline`, `base_url`, `slow_mo`, `env` | Removed |

## HumanBehaviorSettings

Removed. `Browser(human=True)` turns human-like browsing on, with fixed delays,
scrolls and mouse moves that pass for a person without stalling a crawl.

## SitemapSettings → SiteMap

| Before | After |
| --- | --- |
| `sitemap.max_pages` | `run(max_urls=...)`, default 500 |
| `include_link_patterns` | `run(include_urls=...)` |
| `sitemap.start_date`, `sitemap.end_date` | `run(start_date=..., end_date=...)` |
| `sitemap.strict_date_filter` | `run(strict_dates=...)` |
| `sitemap.follow_index`, `html_fallback`, `max_depth`, `respect_robots`, `deduplicate`, `user_agent` | `SiteMap(settings, follow_index=..., ...)`, same names |

## Results

| Before | After |
| --- | --- |
| `{"url": ..., "result": ...}` | `{"url", "title", "author", "date", "content", "text", "data", "error"}`, plus `"html"` with `keep_html` |
| A GenAI instance under `"result"` | Under `"data"` |
| A failed page left out | In the results, with `"error"` saying why |
| `Scraper.run(url)` returned one dict | Returns a list of one; `[page] = await scraper.run(url)` |
| `Scraper.run(urls)` in completion order | In the order of `urls`; `stream()` yields in completion order |

## Extractor

| Before | After |
| --- | --- |
| `Extractor(llm, concurrency=2, max_retries=2, exclude_selectors=..., strip_links=...)` | `Extractor(Settings(llm=..., schema=..., concurrency=2, retries=1, ...))` |
| `{"url", "result"}` or `{"url", "error"}` | The same keys as any result |

## Other Names

| Before | After |
| --- | --- |
| `onecrawler.utils.writter` | `onecrawler.utils.writer` |
| `from onecrawler.settings import ...Settings` | `from onecrawler import Browser, LLM, Navigator, Settings` |

## Command Line

| Before | After |
| --- | --- |
| `-s`, `--strategy deep\|shallow` | `--follow site\|page` |
| `-x`, `--extractor heuristic\|markdownify` | `--content article\|page` |
| `-f`, `--format` | Removed |
| `onecrawler install-browser` | Removed: run `python -m playwright install chromium` |
| `--ai-model`, `--ai-base-url`, `--ai-api-key` | `--llm`, `--llm-base-url`, `--llm-api-key` |
| `extract --retries 2` (calls in all) | `extract --retries 1` (asks again after the first) |
