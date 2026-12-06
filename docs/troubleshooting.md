---
title: Troubleshooting
---

# Troubleshooting

This page lists common failure modes and the first things to check. Most crawler
issues come from scope, browser setup, target-site behavior, or overly aggressive
concurrency.

!!! tip "Debug in stages"
    Separate discovery from scraping while troubleshooting. First confirm the URL
    list, then scrape one URL, then scale to batches.

## Sitemap Discovery Returns No URLs

Check whether the site publishes a sitemap:

```text
https://example.com/robots.txt
https://example.com/sitemap.xml
```

Then try:

- remove or loosen `include_urls`
- increase `Settings(timeout=...)`
- keep `SiteMap(settings, html_fallback=True)`
- lower `concurrency` if the site is rejecting bursts
- start from the canonical origin, such as `https://www.example.com`

Some sites put sitemaps on a different host or subdomain. If `robots.txt` points
there, use the main site URL and let `SiteMap` follow the sitemap directive.

!!! note "Try the canonical host"
    `https://example.com`, `https://www.example.com`, and regional subdomains can
    publish different `robots.txt` and sitemap files. Start from the public URL users
    actually visit.

## Link Extraction Finds Too Few Links

Common causes:

- the links are outside the starting URL's host
- the links appear only after scrolling or JavaScript interaction
- `include_urls` is too restrictive
- the page uses buttons or client-side routes instead of anchor tags
- the section requires authentication

Try `follow="page"` first on the exact page where you can see the links. If that
works, follow the whole site with the same filters.

For lazy-loaded pages, let the browser scroll like a person:

```python
from onecrawler import Browser, Settings

settings = Settings(browser=Browser(human=True))
```

!!! warning "Some links are not real anchors"
    Pages that navigate with buttons, forms, or client-side router state may not
    expose normal `<a href>` links. Those pages may need custom handling outside
    generic link extraction.

## Playwright Browser Errors

Install browser binaries:

```bash
python -m playwright install chromium
```

In containers:

```bash
python -m playwright install --with-deps chromium
```

If browser launch fails in CI, check sandbox restrictions and system libraries. The
default launch args include `--no-sandbox`, but some environments still need
Playwright's dependency installer.

!!! tip "Verify Playwright separately"
    Before debugging crawler code, run a tiny Playwright script or browser install
    check in the same environment. That isolates dependency problems from crawler
    configuration problems.

## A Result Has `error` Set

Every page gives a result; one that failed says why under `error`:

| `error` begins with | Means |
| --- | --- |
| `Could not load the page: The server answered 404` | The server answered with an error status; a 4xx other than 408 and 429 is not tried again. For many `429` answers, lower `concurrency` |
| `Could not load the page: ...` | The load timed out or failed after every retry |
| `Could not read the page: ...` | The page loaded but reading it failed |
| `The page has no text` | The page loaded but had nothing to read |
| `The LLM gave no answer that fits the schema` | Every reply failed the schema; the log says why |

Try:

- open the URL in a browser and confirm it returns content
- increase `Settings(timeout=...)` or `retries`
- lower `concurrency`
- raise `Browser(settle=...)` for pages that fill in with JavaScript
- try `Settings(content="page")` for pages with no article text
- inspect whether the target blocks automated requests

To retry only the failures, collect them: `[p["url"] for p in pages if p["error"]]`.

!!! note "Check page type"
    Search pages, login pages, image galleries, and policy pages often return little
    or no article-like content. Filter them out with `include_urls`.

## LLM Configuration Errors

A `schema` needs an `llm`:

```python
from onecrawler import LLM, Settings

settings = Settings(llm=LLM("gpt-4o-mini"), schema=MySchema)
```

A key, model or URL the provider refuses raises `LLMConfigurationError` and stops the
run. Check `LLM(api_key=...)` or `ONECRAWLER_API_KEY`, the model name, and
`base_url`. Use low concurrency to avoid provider rate limits.

!!! warning "LLM failures may be provider-side"
    Rate limits, model availability, schema validation, and network failures can all
    look similar in batch logs. Capture failed URLs and error messages for retry.

## Slow Crawls

Slow crawls usually come from browser overhead, target latency, retries, or simulated
human behavior.

Improve throughput in this order:

1. Prefer sitemap discovery over browser crawling.
2. Narrow `include_urls`.
3. Keep `Browser(human=False)` unless needed, and try `Browser(settle=0)` on static sites.
4. Increase `concurrency` gradually.
5. Reduce `max_pages` to the batch size you actually need.
6. Save discovered URLs and scrape them in separate batches.

If failures rise as speed increases, back off. A slightly slower crawl with stable
results is better than a fast crawl full of retries and missing pages.

!!! tip "Tune from narrow to broad"
    Start with one section, a small limit, and low concurrency. Increase scope only
    after results and error rates look healthy.

## Rate Limits And Blocking

Symptoms include `403`, `429`, timeouts, or many empty pages.

Recommended response:

- lower `concurrency`
- use a clear user agent
- respect robots.txt and site terms
- crawl narrower sections
- run jobs during quieter periods

Avoid treating blocking as only a technical problem. Production crawling should be
predictable and respectful.

!!! warning "Respect target sites"
    Proxies, retries, and delays are operational tools, not permission to ignore
    robots.txt, terms, or rate limits.

## GitHub Pages Markdown Does Not Render

Make sure the page is inside the published `docs/` directory and has YAML front
matter:

```markdown
---
title: My Page
---
```

For a project site, set GitHub Pages to publish from the `main` branch and the
`/docs` folder.
