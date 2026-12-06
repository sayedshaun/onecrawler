---
title: Settings
---

# Settings

`Settings` holds what every engine shares: what to keep from each page, the LLM, and
how to fetch. `Crawler`, `Scraper`, `LinkExtractor`, `SiteMap` and `Extractor` all
take the same one. Which pages a crawl visits is not a setting: it is an argument of
the crawl, such as `crawler.run(url, max_pages=100)`.

```python
from onecrawler import Settings

settings = Settings(concurrency=8, timeout=15, retries=2)
```

Every class takes keyword arguments only (`LLM`'s model name excepted), and checks
them when it is built, so a wrong value fails before a long crawl begins.

## Settings

| Field | Default | Use it for |
| --- | --- | --- |
| `content` | `"article"` | Which text each result holds. `"article"` is the page's main text, found by trafilatura; a page with none, such as a product page or a listing, falls back to the whole page, and its result says `"page"`. `"page"` is the whole page as Markdown |
| `strip_links` | `False` | Leave out link URLs (keeping their text), images and page chrome (menus, share buttons, boxes of more stories). Cuts what an LLM reads several-fold on a news page |
| `exclude_selectors` | `None` | CSS selectors removed before the page is read, such as `["nav", ".cookie-banner"]` |
| `schema` | `None` | A Pydantic model the LLM fills in from each page's text; the instance comes back under `"data"`. Needs `llm` |
| `keep_html` | `False` | Add each page's rendered HTML to its result under `"html"`, for `Extractor` to read later |
| `llm` | `None` | The `LLM`, used by `schema` and by a crawl's `Navigator` |
| `concurrency` | `10` | Pages loaded at once |
| `timeout` | `30` | Seconds a page may take to load; each retry doubles it. Over 600 is refused, as it is most likely milliseconds |
| `retries` | `1` | Attempts after the first, at loading a page and at getting an answer from the LLM that fits the schema |
| `proxies` | `None` | Proxy URLs, such as `"http://user:pass@host:8080"`, used in turn |
| `browser` | `Browser()` | How the browser loads a page |
| `progress` | `False` | Show progress bars |

A page answered with a 4xx status, such as 404, is not tried again; a 5xx answer or a
load that times out is, through the next proxy when there are several. A 429 (too many
requests) or 408 answer is tried again after the wait the server's `Retry-After`
names, 5 seconds when it names none; a wait over a minute leaves the page out.

## Crawl Arguments

`Crawler.run()` and `Crawler.stream()` take the crawl's scope; `LinkExtractor` takes
the same, without `navigator` and `filters`.

```python
async with Crawler(settings) as crawler:
    pages = await crawler.run(
        "https://example.com/news",
        max_pages=50,            # None: 50, or every page of navigator.pages
        follow="site",           # "site": follow links across the site; "page": only the start page's links
        include_urls=["/news/*"],
        exclude_urls=["/tag/*"],
        navigator=None,          # Navigator(llm=...): its LLM plans listing pages
        filters=None,            # keep only results this returns True for
    )
```

| Argument | Default | Use it for |
| --- | --- | --- |
| `max_pages` | `None` | Pages to keep, at most. `None` means 50, or no cap when `navigator` names a page range. Failed pages do not count |
| `follow` | `"site"` | `"site"` follows same-site links; `"page"` reads only the start page's links |
| `include_urls` | `None` | Keep only pages whose path matches one of these wildcards, such as `["/news/*"]` |
| `exclude_urls` | `None` | Leave out pages whose path matches one of these |
| `navigator` | `None` | A `Navigator`, to let the LLM plan the listing pages. Cannot go with `follow="page"` |
| `filters` | `None` | A predicate over each result; see [Filters](packages/filters.md). A failed page is kept whatever it says |

Patterns are matched against the URL path, so write `"/news/*"`, not a full URL.

## Browser

`Browser` controls how Playwright loads a page.

```python
from onecrawler import Browser, Settings

settings = Settings(
    browser=Browser(
        human=True,
        settle=0,
        viewport={"width": 1440, "height": 900},
        timezone="UTC",
    )
)
```

| Field | Default | Use it for |
| --- | --- | --- |
| `headless` | `True` | Hide the browser window |
| `human` | `False` | Pause, scroll to the bottom and move the mouse like a person, which loads lazy and infinite lists. Slows every page |
| `wait_until` | `"domcontentloaded"` | The load event to wait for: `"commit"`, `"domcontentloaded"`, `"load"` or `"networkidle"` |
| `settle` | `1.5` | Seconds to wait after the load for scripts to fill the page in (prices, listings). `0` is faster on static sites |
| `user_agent` | A desktop Chrome | The user agent string |
| `locale` | `"en-US"` | The browser's locale |
| `timezone` | `None` | Such as `"Europe/Berlin"`; `None` uses the machine's own |
| `headers` | `None` | HTTP headers sent with every request |
| `viewport` | `{"width": 1366, "height": 768}` | The page size in pixels |
| `args` | Chromium flags | Command-line arguments for Chromium; the default includes `--no-sandbox` |
| `channel` | `None` | A browser channel instead of the bundled Chromium, such as `"chrome"` |
| `executable_path` | `None` | A browser executable instead of the bundled Chromium |
| `storage_state` | `None` | A Playwright storage-state file, for pages behind a login |

!!! warning "Do not commit storage state"
    A storage-state file holds cookies and session data. Keep it out of version
    control and rotate it like a credential.

With `navigator` and a page range, listing pages are not scrolled even with
`human=True`: scrolling an infinite list would load its later pages into the first.

## LLM

`LLM` names a model once; `schema` and `Navigator` both use it.

```python
from onecrawler import LLM

llm = LLM("gpt-4o-mini")                                    # OpenAI, key from ONECRAWLER_API_KEY
llm = LLM("my-model", base_url="http://localhost:8080/v1")  # any OpenAI-compatible server
llm = LLM("gemini-2.5-flash", provider="google", api_key="...")
llm = LLM("llama3:8b", provider="ollama", base_url="http://localhost:11434/")
llm = LLM("claude-haiku-5-5", provider="anthropic", api_key="...")
```

| Field | Default | Use it for |
| --- | --- | --- |
| `name` | required | The model name the server knows; the one positional argument |
| `base_url` | `None` | The server. Any OpenAI-compatible URL works with `"openai"`: llama.cpp, vLLM, LM Studio and others |
| `api_key` | `None` | The key; falls back to the `ONECRAWLER_API_KEY` environment variable. A keyless server needs none |
| `provider` | `"openai"` | `"openai"`, `"google"`, `"ollama"` or `"anthropic"`. `"openai"` also covers any OpenAI-compatible service, such as Groq, DeepSeek, Mistral, OpenRouter or Together, through `base_url` |
| `timeout` | `120` | Seconds for one call, retries on 429 and 5xx included. `None` sets no limit; `Settings.timeout` covers only page loads |
| `think` | `False` | Ask a reasoning model to think first |
| `options` | `None` | Sent with every call: `temperature` and `reasoning_effort` |

- **Deterministic output:** `options={"temperature": 0}` gives the same answer on
  every run (OpenAI's reasoning models reject it, so it is not the default).
- **Schemas:** the schema goes to the provider with the request, as `response_format`
  for OpenAI-compatible servers, `responseJsonSchema` for Gemini and a JSON-schema
  output format for Anthropic, and is also
  written into the prompt. Field descriptions are read by the model: say what a field
  holds, such as "the date the page was published, not a date it mentions".
- **Rate limits:** a call answered with 429 or a 5xx error is tried again up to 3
  times, honouring the server's `Retry-After`. Calls go through
  [deepharness](https://github.com/sayedshaun/deepharness).
- **Gemini and Anthropic** take no `base_url` or `temperature`; either is left out
  with a warning.
- **Ollama context:** Ollama's OpenAI-compatible endpoint ignores `num_ctx`; set a
  larger context on the model or server, or long pages are cut off.
- A key, model or URL the provider refuses (401, 403, 404) raises
  `onecrawler.LLMConfigurationError` and stops the run, since every page would fail
  alike.

!!! warning "Keep API keys out of source"
    Prefer `ONECRAWLER_API_KEY` or your secret manager to a key written in code.

## Navigator

With a `Navigator`, a model plans the crawl instead of the crawler following every
link. It is asked once per kind of listing page (pages sharing a URL shape, such as
`/politics` and `/sports?page=2`) which links are the items, which is the next page,
which control loads more, and which links lead to more of the list. Each answer is
checked on the live page, including one real click on "load more"; a part that fails
is sent back once, then dropped. The model then reviews the item links found and
names any that are not items (a menu, a "most popular" box), which are left out.
Item pages are kept with no model call. If no plan checks out on the start page, the
crawl follows every link as usual.

```python
from onecrawler import LLM, Crawler, Navigator, Settings

llm = LLM("gpt-4o-mini", options={"temperature": 0})

async with Crawler(Settings()) as crawler:
    pages = await crawler.run(
        "https://example.com/news",
        max_pages=200,
        navigator=Navigator(llm=llm, max_load_more=20),
    )
```

| Field | Default | Use it for |
| --- | --- | --- |
| `llm` | required | The model that plans. It may differ from `Settings.llm`: a small model plans well, while filling a schema may want a larger one; pass the same `LLM` to use one model for both |
| `goal` | `None` | What to keep, in words: `"COVID-19 news from 2020"`, `"pages 5 to 20"`. The model reads it once, before any page loads, and the log says what it understood |
| `pages` | `None` | Keep only the items on these pages of the start list, first and last included: `(10, 15)`. Pages are counted along the next-page link and "load more" clicks; the crawl stops at the last one |
| `max_load_more` | `20` | Clicks, at most, on a list's "load more" control; a scroll to the bottom that loads more items, where the control has gone or a click added nothing, counts as one |

### Saying what to keep in words

```python
navigator = Navigator(llm=llm, goal="COVID-19 news from March 2020, pages 5 to 20")
```

```
INFO Goal 'COVID-19 news from March 2020, pages 5 to 20' understood as: topic='COVID-19', dates=2020-03-01 to 2020-03-31, pages=5-20
```

A goal can name a topic, dates and pages, in any mix.

Pages the goal names work like `pages=`, and `pages=` given too wins over them, so
`Navigator(llm=llm, goal="...", pages=(1, 3))` always keeps pages 1 to 3. Dates the
goal names work like `filters.by_date`, added to any `filters` you pass. A part of the
goal that does not read, such as a range running backwards, is left out with a
warning. If the model gives no reading at all, the crawl stops with `GoalError` before
any page loads, rather than keep the wrong pages.

A topic is matched by headline: on each listing page the model reads the items'
headlines and URL paths, in one call, and only items about the topic are queued, so
off-topic stories are never opened. An item listed again on another page is not asked
about twice. Pages of the list with nothing on the topic are still followed, as the
topic may come up further on. A headline that does not show its topic ("Hospitals
under pressure") may be left out; add `filters` such as `by_keywords` for a check on
the text as well. With a topic, a start page that no plan fits stops the crawl, since
following every link would keep every topic.

Dates are checked on each item page after it is read, against the publication date
found on it: items outside the range, or with no date found, are not kept and do not
count toward `max_pages`, but the crawl still opens them. On a list that runs newest first, a range
far back is reached only after the newer items.

`include_urls` and `exclude_urls` then filter the items kept, not the listing pages
that lead to them. A `schema`, if set, is still used to read each item page. See the
[CLI guide](cli.md#crawling-a-section-with-a-model) for how page ranges are reached.

## Proxies

Give `proxies` a list of URLs; one is a single proxy, more are used in turn. They are
shared by `SiteMap` and the browser.

```python
settings = Settings(
    proxies=[
        "http://proxy-1.example:8080",
        "http://user:pass@proxy-2.example:8080",
    ]
)
```

With several proxies, each browser page opens in a context of its own on the next
proxy, so cookies are not carried from one page to the next. A page that fails to
load is tried again through the next proxy. A proxy that fails 3 times in a row (a
load that times out or errors, or a 403 or 429 on a sitemap request) is left out for
60 seconds, then tried again; if every proxy is left out, the one due back first is
used rather than none.

## Logging

OneCrawler logs through Python's `logging` module and configures nothing itself.
To see what a crawl does, configure logging in your script:

```python
import logging

logging.basicConfig(level=logging.INFO)
```

Every logger sits under `onecrawler`, so `logging.getLogger("onecrawler").setLevel(logging.DEBUG)` turns on detail for the library alone.

## Performance Tuning

Tune in this order:

1. Narrow `include_urls`.
2. Set a realistic `max_pages`.
3. Start with moderate `concurrency`.
4. Raise `timeout` only for slow sites.
5. Add `retries` for flaky targets.

| Scenario | Settings |
| --- | --- |
| Small docs site | `concurrency=5`, `max_pages=100` |
| News section | `concurrency=10`, `max_pages=500`, `include_urls` |
| JavaScript-heavy site | `concurrency=3`, `Browser(human=True)`, longer `timeout` |
| LLM schema | `concurrency=2`, `LLM(options={"temperature": 0})` |

!!! tip "Tune one variable at a time"
    When performance changes, adjust filters, limits, concurrency, timeout, and
    retries separately. Changing them together makes failures much harder to
    diagnose.
