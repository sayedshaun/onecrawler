---
title: API reference
---

# API Reference

This page is generated directly from the source docstrings, so it always matches the
installed version. The guide pages explain *when* and *why* to use each object; this
page is the authoritative *what*.

!!! note "Public imports"
    User-facing code should prefer `from onecrawler import ...`. Internal runtime
    helpers should be imported from their concrete modules only when you are extending
    OneCrawler itself.

```python
from onecrawler import (
    LLM,
    Browser,
    Crawler,
    Extractor,
    LinkExtractor,
    Navigator,
    Scraper,
    Settings,
    SiteMap,
)
```

## Engines

::: onecrawler.Crawler

::: onecrawler.LinkExtractor

::: onecrawler.Scraper

::: onecrawler.Extractor

## Sitemap discovery

::: onecrawler.SiteMap

## Settings

::: onecrawler.Settings

::: onecrawler.Browser

::: onecrawler.LLM

::: onecrawler.Navigator

## Errors

::: onecrawler.LLMConfigurationError

## Filters

Composable predicates over extracted content dicts. Build a filter, then pass it to
`Crawler.run()` / `Crawler.stream()` as the `filters` argument.

::: onecrawler.filters.by_date

::: onecrawler.filters.by_keywords

::: onecrawler.filters.by_files

::: onecrawler.filters.by_extension

::: onecrawler.filters.by_cosine_similarity

### Composition

Combine filters with boolean logic.

::: onecrawler.filters.AND

::: onecrawler.filters.OR

::: onecrawler.filters.NOT

## Output writers

Helpers for persisting results, exported from `onecrawler.utils.writer`.

::: onecrawler.utils.writer.dump_json

::: onecrawler.utils.writer.dump_jsonl

::: onecrawler.utils.writer.dump_txt

::: onecrawler.utils.writer.dump_csv
