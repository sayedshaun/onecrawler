---
title: Sitemap Discovery
---

# Sitemap Discovery Package

`SiteMap` finds a site's URLs from its sitemaps, without a browser and without
loading the pages.

!!! tip "Prefer sitemap discovery first"
    Sitemaps are usually faster, cheaper, and more stable than browser crawling.
    Start here before reaching for `LinkExtractor`.

## SiteMap

```python
from onecrawler import Settings, SiteMap

urls = await SiteMap(Settings()).run("https://example.com", max_urls=1000)
```

`concurrency`, `timeout`, `retries`, `proxies` and `progress` come from `settings`.
How to look for URLs is given to the constructor; which URLs to keep is given to
`run()`.

### Constructor

| Argument | Default | Use it for |
| --- | --- | --- |
| `settings` | required | The shared `Settings` |
| `follow_index` | `True` | Follow sitemap index files to their sitemaps |
| `html_fallback` | `True` | Crawl the site's HTML when it has no sitemap |
| `max_depth` | `3` | Links deep, at most, that HTML crawl follows |
| `respect_robots` | `True` | Leave out URLs `robots.txt` disallows |
| `deduplicate` | `True` | Drop URLs that differ only in form |
| `user_agent` | OneCrawler's | The user agent sitemap requests send |

### run()

| Argument | Default | Use it for |
| --- | --- | --- |
| `max_urls` | `500` | URLs to return, at most. A site with no sitemap is crawled until this many are found |
| `include_urls` | `None` | Keep only URLs whose path matches one of these wildcards, such as `["/news/*"]` |
| `start_date` | `None` | Keep only URLs a sitemap dates on or after this `datetime.date` |
| `end_date` | `None` | Keep only URLs a sitemap dates on or before this day |
| `strict_dates` | `False` | With a date range, also leave out URLs a sitemap gives no date |

```python
from datetime import date

from onecrawler import Settings, SiteMap

sitemap = SiteMap(Settings(concurrency=5), html_fallback=False)
urls = await sitemap.run(
    "https://example.com",
    max_urls=2000,
    include_urls=["/articles/*"],
    start_date=date(2025, 1, 1),
)
```

!!! warning "HTML fallback can broaden scope"
    `html_fallback=True` is useful during exploration, but it crawls same-origin
    pages when XML sitemaps are missing. Pair it with `max_urls` and `include_urls`.

## Discovery Process

1. **robots.txt**: check for `Sitemap:` directives.
2. **Common paths**: try `/sitemap.xml`, `/sitemap_index.xml`, `/wp-sitemap.xml`,
   `/sitemap.xml.gz`, `/index-sitemap.xml` and `/sitemap/sitemap.xml`.
3. **Nested indexes**: parse sitemap index files recursively.
4. **HTML fallback**: crawl pages if no sitemaps are found.

## Sitemap Formats Supported

### Standard XML Sitemap

```xml
<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url>
    <loc>https://example.com/page1</loc>
    <lastmod>2024-01-01</lastmod>
  </url>
</urlset>
```

### Sitemap Index

```xml
<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap>
    <loc>https://example.com/sitemap1.xml</loc>
  </sitemap>
</sitemapindex>
```

### Compressed Sitemaps

`.xml.gz` sitemaps are read as well.

!!! note "Metadata availability varies"
    Sitemap fields such as `lastmod` are optional. Treat them as hints from the
    publisher, not guaranteed freshness signals.

## Error Handling

A request that fails is tried again `retries` more times, through the next proxy when
there are several; malformed XML is skipped, and a site with no sitemap falls back to
HTML discovery.

!!! warning "Respect crawl policies"
    Even sitemap discovery can produce a large URL list. Keep limits reasonable,
    identify your crawler with a user agent when appropriate, and follow the target
    site's crawling policies.
