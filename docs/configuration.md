---
title: Settings
---

# Settings

`Settings` is the shared configuration object used by sitemap discovery,
link extraction, and scraping. In production, treat it as the contract for a crawl:
it defines scope, speed, retry behavior, browser behavior, and output shape.

```python
from onecrawler import Settings


settings = Settings(
    link_extraction_limit=500,
    include_link_patterns=["/docs/*"],
    concurrency=8,
    request_timeout=15,
    max_retries=3,
)
```

!!! tip "Make scope explicit"
    Set `link_extraction_limit` and `include_link_patterns` before running broad
    discovery. These two fields are the easiest way to keep crawls predictable.

## Core Settings

| Field | Default | Use it for |
| --- | --- | --- |
| `link_extraction_strategy` | `"deep"` | Browser link discovery mode: `deep` or `shallow` |
| `link_extraction_limit` | `None` | Hard cap on collected pages. `None` means 50, or no cap when `listing_pages` is set |
| `include_link_patterns` | `None` | Allow-list URL paths such as `["/news/*"]` |
| `exclude_link_patterns` | `None` | Deny-list URL paths such as `["/admin/*"]` |
| `scraping_strategy` | `"heuristic"` | `heuristic`, `genai`, or `markdownify` extraction |
| `scraping_output_format` | `"json"` | `markdown` or `json` (ignored by `markdownify`, which always returns markdown) |
| `exclude_selectors` | `None` | CSS selectors (e.g. `["nav", "footer"]`) to strip before HTML-to-Markdown conversion; used by `markdownify` and `genai` |
| `strip_links` | `False` | Leave link URLs (keeping their text) and images out of results, with any `scraping_strategy`; `genai` and `markdownify` also drop page chrome such as menus and share buttons. Cuts what a `genai` model reads several-fold. The `navigator` still reads every link |
| `navigator` | `None` | An `LLMSettings` model that plans the crawl: once per kind of listing page it names the item links to keep, the next page, the "load more" control and the links to more of the list. `None` follows every link |
| `listing_pages` | `None` | With `navigator`, keep only the items on these pages of the start listing, e.g. `(10, 15)`; each "load more" click counts as a page |
| `max_load_more` | `20` | Clicks, at most, on a listing page's "load more" control when `navigator` is set |
| `keep_html` | `False` | Add each page's rendered HTML to its result under `"html"`, for `Extractor` to read later |
| `concurrency` | `10` | Number of async workers |
| `max_retries` | `2` | Attempts, in all, at loading a page (each one with twice the previous one's time) and at a GenAI call |
| `request_timeout` | `10` | Per-request timeout in seconds |
| `retry_delay` | `1` | Base delay between retries |
| `logging_level` | `None` | Log level (e.g. `"INFO"`); `None` leaves logging unconfigured |

## Sitemap Settings

| Field | Default | Use it for |
| --- | --- | --- |
| `sitemap.follow_index` | `True` | Traverse sitemap indexes and nested XML sitemaps |
| `sitemap.html_fallback` | `True` | Crawl same-origin HTML pages when no sitemap records are found |
| `sitemap.max_depth` | `3` | Depth limit for HTML fallback |
| `sitemap.max_pages` | `500` | Page cap for HTML fallback |
| `sitemap.user_agent` | OneCrawler UA | User agent for sitemap HTTP requests |
| `sitemap.respect_robots` | `True` | Enforce `robots.txt` during `SiteMap` discovery (filters URLs and gates HTML fallback) |
| `sitemap.deduplicate` | `True` | Normalize and remove duplicate sitemap URLs |

Best practice: keep `sitemap.html_fallback=True` during exploration, then turn it
off for predictable production jobs if you only trust XML sitemap sources.

!!! note "HTML fallback is discovery, not scraping"
    Sitemap HTML fallback is only for finding URLs when XML sources are missing. Use
    `Scraper` or `Crawler` to extract page content after URLs are
    discovered.

## Browser Settings

`browser_settings` controls Playwright launch, context, proxy, and timeout behavior.
Use it when the target site needs JavaScript rendering, a custom user agent, proxy
routing, a stored session, or a different viewport.

```python
from onecrawler import BrowserSettings, Settings


settings = Settings(
    browser_settings=BrowserSettings(
        viewport={"width": 1440, "height": 900},
        locale="en-US",
        timezone_id="UTC",
    )
)
```

For authenticated crawling, use Playwright storage state:

```python
from onecrawler import BrowserSettings, Settings


settings = Settings(
    browser_settings=BrowserSettings(storage_state="auth-state.json")
)
```

!!! warning "Do not commit storage state"
    Playwright storage state can contain cookies or authenticated session data. Keep
    those files out of version control and rotate them like credentials.

## Proxy Settings

Use `proxies` for one or more proxies. A single proxy is just a one-element list;
multiple proxies rotate per `proxy_rotation_method`. These top-level settings are
shared across sitemap discovery and browser-backed workflows.

```python
from onecrawler import Settings, ProxySettings


settings = Settings(
    proxies=[
        ProxySettings(
            server="http://proxy.example:8080",
            username="user",
            password="pass",
        )
    ]
)
```

Multiple proxies rotate with `round_robin` or `random`:

```python
settings = Settings(
    proxies=[
        ProxySettings(server="http://proxy-1.example:8080"),
        ProxySettings(server="http://proxy-2.example:8080"),
    ],
    proxy_rotation_method="round_robin",
)
```

With several proxies, each browser page opens in a context of its own on the next
proxy, so cookies are not carried from one page to the next. A page that fails to
load is tried again through the next proxy. A proxy that fails 3 times in a row
(a load that times out or errors, or a 403 or 429 on a sitemap request) is left out
for 60 seconds, then tried again; if every proxy is left out, the one due back first
is used rather than none.

## Human Behavior Settings

Passing `human_behavior_settings` adds delay, scroll, and mouse-move simulation
during deep browser link extraction. Leaving it as `None` (the default) disables
simulation. With `navigator` and `listing_pages`, listing pages are not scrolled:
scrolling an infinite list would load its later pages into the first.

```python
from onecrawler import Settings, HumanBehaviorSettings


settings = Settings(
    human_behavior_settings=HumanBehaviorSettings(
        min_delay=0.5,
        max_delay=2.0,
        max_scrolls=20,
        min_mouse_moves=2,
        max_mouse_moves=8,
    ),
)
```

Use this sparingly. It can help pages that lazy-load links after scroll, but it also
slows crawls significantly. For high-volume discovery, prefer sitemaps first, then
plain deep crawling, then human behavior simulation only where needed.

!!! tip "Use human behavior for lazy-loaded links"
    Enable human behavior simulation when links appear after scrolling. Keep it off
    for static pages because it deliberately slows every page.

## GenAI Settings

`LLMSettings` is required when `scraping_strategy="genai"`. GenAI output is
restricted to JSON because structured model responses should be explicit and
machine-readable.

### Basic Configuration

```python
from pydantic import BaseModel
from onecrawler import Settings, LLMSettings

class Product(BaseModel):
    name: str
    price: str | None = None
    availability: str | None = None

settings = Settings(
    scraping_strategy="genai",  # Required for GenAI extraction
    scraping_output_format="json",  # GenAI only supports JSON
    genai=LLMSettings(
        provider="openai",  # Options: "openai", "google", "ollama"
        model_name="gpt-4o-mini",
        api_key="YOUR_API_KEY",  # Required for OpenAI/Google, optional for Ollama
        output_schema=Product,  # Pydantic model for structured output
    ),
    concurrency=2,  # Lower concurrency recommended for GenAI
)
```

### Provider-Specific Configuration

#### OpenAI
```python
genai=LLMSettings(
    provider="openai",
    model_name="gpt-4o-mini",
    api_key="sk-...",  # Your OpenAI API key
    output_schema=Product,
)
```

#### Google
```python
genai=LLMSettings(
    provider="google",
    model_name="gemini-1.5-pro",
    api_key="AIza...",  # Your Google API key
    output_schema=Product,
)
```

#### Ollama
```python
genai=LLMSettings(
    provider="ollama",
    model_name="llama3:8b",
    base_url="http://localhost:11434/",  # Your Ollama instance
    output_schema=Product,
    # api_key optional for Ollama
)
```

### All Available Fields

| Field | Type | Required | Default | Description |
| --- | --- | --- | --- | --- |
| `provider` | `str` | Yes | - | Model provider: `"openai"`, `"google"`, or `"ollama"` |
| `model_name` | `str` | Yes | - | Model identifier |
| `api_key` | `str` | Conditional | `None` | API key for OpenAI/Google, optional for Ollama |
| `output_schema` | `BaseModel` | Conditional | `None` | Pydantic model for structured output |
| `base_url` | `str` | Optional | `None` | Custom endpoint URL (required for Ollama) |
| `timeout` | `float` | No | `None` | Seconds for one model call, retries included; none when unset |
| `provider_kwargs` | `dict[str, Any]` | No | `None` | `temperature` and `reasoning_effort` (`"low"`, `"medium"` or `"high"`); other keys are not sent |
| `think` | `bool` | No | `False` | Ask a reasoning model to think first: `reasoning_effort="medium"` unless `provider_kwargs` sets one |

### Usage Tips

- **Lower concurrency**: GenAI calls are slower and more expensive. Use `concurrency=1-3`.
- **Model timeout**: Model responses can take 10-30+ seconds. They are bounded by `LLMSettings.timeout`, not by `request_timeout`, which covers loading the page.
- **Deterministic output**: Pass `provider_kwargs={"temperature": 0}` for the same answer on every run (not for OpenAI reasoning models, which reject it).
- **Structured schemas**: Define clear Pydantic models for reliable extraction. The schema goes to the provider with the request, as `response_format` for OpenAI and OpenAI-compatible servers (llama.cpp, vLLM, Ollama) and as `responseJsonSchema` for Gemini, so a server that supports it keeps the reply to the schema; it is also written into the prompt for servers that ignore it. Field descriptions are read by the model: say what a field holds, such as "the headline, without the site name" or "the date the page was published, not a date it mentions".
- **Rate limits**: A call answered with 429 or a 5xx error is tried again up to 3 times, waiting longer each time and honouring the server's `Retry-After`. Calls go through [deepharness](https://github.com/sayedshaun/deepharness).
- **Ollama context**: Ollama is reached through its OpenAI-compatible endpoint, which ignores `num_ctx`; set a larger context on the Ollama model or server, or long pages are cut off.

Use GenAI when you need typed fields, normalization, summaries, or extraction that
requires interpretation. Avoid it for simple bulk text extraction where heuristic
strategy is faster, cheaper, and easier to reproduce.

!!! warning "GenAI requires JSON output"
    When `scraping_strategy="genai"`, keep `scraping_output_format="json"` and
    provide `LLMSettings`. Other output formats are rejected during
    settings validation.

## Crawler Configuration

`Crawler` uses the same `Settings` object but emphasizes specific fields for its orchestrated workflow:

### Required for Production

!!! warning "Proxy configuration is required for production"
    `Crawler` combines browser navigation and extraction across multiple
    pages. Use a proxy or proxy pool for production jobs to reduce blocking and keep
    traffic routing explicit.

**Proxy Configuration:**
```python
settings = Settings(
    proxies=[
        ProxySettings(server="http://proxy1.example.com:8080"),
        ProxySettings(server="http://proxy2.example.com:8080"),
    ],
    proxy_rotation_method="round_robin",
)
```

### Key Crawler Settings

| Field | Recommended for Crawler | Purpose |
| --- | --- | --- |
| `link_extraction_limit` | `50-200` | Controls total pages crawled in Crawler |
| `include_link_patterns` | Strongly recommended | Scope crawling to relevant sections |
| `concurrency` | `3-8` | Browser workers for link discovery |
| `human_behavior_settings` | `None` (off) or a `HumanBehaviorSettings` | Simulate human browsing (delays, scrolls, mouse); presence enables it |
| `navigator` | An `LLMSettings` | Keep to one section's items, through its next pages and "load more" |

### AI Navigation

With `navigator` set, a model plans the crawl instead of the crawler following every
link. It is asked once per kind of listing page (pages sharing a URL shape, such as
`/politics` and `/sports?page=2`) which links are the items, which is the next page,
which control loads more, and which links lead to more of the list. Each answer is
checked on the live page, including one real click on "load more"; a part that fails,
including an XPath that matches nothing, is sent back once, then dropped. The model
then reviews the item links found, with their text, page region and the heading over
their block, and names any that are not items (a menu, a "most popular" box), which
are left out; that is one more call per kind of page. Item pages are kept with no
model call. If no plan checks out on the start page, the crawl follows every link as
usual.

```python
from onecrawler import Crawler, LLMSettings, Settings

settings = Settings(
    link_extraction_limit=200,
    navigator=LLMSettings(
        provider="openai",
        model_name="gpt-4o-mini",
        provider_kwargs={"temperature": 0},
    ),
    max_load_more=20,
)

async with Crawler(settings) as crawler:
    pages = await crawler.run("https://example.com/politics")
```

`include_link_patterns` and `exclude_link_patterns` then filter the items kept, not
the listing pages that lead to them. `output_schema` is not used.

### Content Filtering

Crawler supports composable content filtering via the `filters` parameter on
`.run()` and `.stream()`. Filters are applied after content extraction.

```python
from onecrawler.filters import AND, by_date, by_keywords

content_filter = AND(
    by_date(start="2024-01-01", end="2024-12-31"),
    by_keywords(["python", "async"]),
)

async with Crawler(settings) as engine:
    results = await engine.run("https://example.com/news", filters=content_filter)
```

**Available filters:**

| Filter | Purpose |
| --- | --- |
| `by_date(start, end)` | Keep items within a `YYYY-MM-DD` date range |
| `by_keywords(keywords)` | Keep items whose text contains any keyword |
| `by_files(types)` | Keep items by logical file type (`pdf`, `image`, `docx`, `text`) |
| `by_extension(extensions)` | Keep items by URL file extension |
| `by_cosine_similarity(query, threshold)` | Keep items semantically similar to a query |

**Composing filters:**

Use `AND`, `OR`, and `NOT` from `onecrawler.filters`:

```python
from onecrawler.filters import AND, OR, NOT

f = AND(by_date(start="2024-01-01"), NOT(by_files(["pdf"])))
```

!!! note "Filters run post-extraction"
    Content must be extracted before filters can evaluate it. Date filters read
    the `date` or `filedate` field; pages without a parseable date are excluded.

### Human Behavior Settings

Pass `human_behavior_settings` to enable and configure realistic browsing:

```python
settings = Settings(
    human_behavior_settings=HumanBehaviorSettings(
        min_delay=1.0,        # Minimum delay between actions (seconds)
        max_delay=3.0,        # Maximum delay between actions (seconds)
        max_scrolls=5,        # Maximum scroll gestures per page
        min_mouse_moves=2,    # Minimum mouse movements
        max_mouse_moves=5,    # Maximum mouse movements
        mouse_width=100,      # Mouse movement area width
        mouse_height=100,     # Mouse movement area height
        min_mouse_steps=5,    # Minimum steps per movement
        max_mouse_steps=15,   # Maximum steps per movement
        min_mouse_sleep=0.1,  # Minimum sleep between steps
        max_mouse_sleep=0.3,  # Maximum sleep between steps
    ),
)
```

### Crawler Performance Profiles

| Use Case | Recommended Settings |
| --- | --- |
| **Small blog** | `link_extraction_limit=50`, `concurrency=3`, no human behaviors |
| **News site** | `link_extraction_limit=200`, `concurrency=5`, focused path filters |
| **JavaScript-heavy** | `link_extraction_limit=100`, `concurrency=3`, enable human behaviors |
| **Production crawling** | `link_extraction_limit=150`, `concurrency=4`, proxy pool required |

## Performance Tuning

Tune in this order:

1. Narrow `include_link_patterns`.
2. Set a realistic `link_extraction_limit`.
3. Start with moderate `concurrency`.
4. Increase `request_timeout` only for slow sites.
5. Add retries for flaky targets.

Good starting profiles:

| Scenario | Settings |
| --- | --- |
| Small docs site | `concurrency=5`, `link_extraction_limit=100` |
| News section sitemap | `concurrency=10`, `link_extraction_limit=500`, path filter |
| JavaScript-heavy site | `concurrency=3`, browser extraction, longer timeout |
| GenAI extraction | `concurrency=2`, schema required |

## Caveats

High concurrency is not always faster. Browser pages, network limits, target rate
limits, and model APIs can all become bottlenecks. Increase concurrency gradually and
watch error rates.

`include_link_patterns` are matched against URL paths. Prefer patterns like
`"/news/*"` or `"/docs/*"` instead of full URLs.

`Settings` validates GenAI output format at initialization. If you choose
`scraping_strategy="genai"`, keep `scraping_output_format="json"`.

!!! tip "Tune one variable at a time"
    When performance changes, adjust filters, limits, concurrency, timeout, and
    retries separately. Changing them together makes failures much harder to
    diagnose.
