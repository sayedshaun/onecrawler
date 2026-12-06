---
title: Command-line interface
---

# Command-Line Interface

`pip install onecrawler` installs an `onecrawler` command for crawling without
writing a script. It drives the same `Crawler`, `LinkExtractor`, `Scraper` and
`SiteMap` you use from Python.

```bash
pip install onecrawler
onecrawler install-browser          # once per machine: downloads Chromium
onecrawler crawl https://example.com -n 10
```

`python -m onecrawler` works the same wherever the `onecrawler` command is not
on your `PATH`.

## Commands

| Command | What it does | Needs a browser |
|---------|--------------|-----------------|
| `crawl URL` | Follows links from `URL` and extracts each page's content | yes |
| `links URL` | Lists a site's links without extracting content | yes |
| `scrape URL...` | Extracts the given pages only, following no links | yes |
| `sitemap URL` | Lists URLs from `robots.txt` and the XML sitemaps | no |
| `extract FILE` | Extracts structured data from saved pages with a model | no |
| `install-browser` | Downloads the Chromium build OneCrawler drives | no |

Run `onecrawler COMMAND --help` for every option of a command.

## Where Results Go

The CLI decides by who is reading:

- **In a terminal**, you see a progress bar with the latest few results under
  it, and a summary at the end; `-v` lists every result instead. Nothing is
  saved; add `-o FILE` to keep the results, or `--json` to print them.
- **Piped or redirected**, results go to stdout: pages as JSON lines, URLs from
  `links` and `sitemap` one per line. Progress and the summary go to stderr, so
  stdout holds only results.
- **With `-o FILE`**, results go to the file: a `.json` file gets one JSON
  array, any other name gets one result per line. If you stop the run with
  Ctrl-C, the file keeps what was crawled so far and stays valid.

```bash
# Save pages while watching progress
onecrawler crawl https://example.com -n 50 -o pages.jsonl

# Feed another tool
onecrawler crawl https://example.com -n 50 | jq -r '.title'
onecrawler links https://example.com -i '/blog/*' > urls.txt

# Re-extract a list of pages
onecrawler scrape $(cat urls.txt) --content page -o pages.json
```

## Options

| Option | Commands | Maps to | Default |
|--------|----------|---------|---------|
| `-n`, `--limit` | crawl, links, sitemap | `run(max_pages=...)` (sitemap: `run(max_urls=...)`) | 50; none for crawl with `--pages` (sitemap: 500) |
| `-c`, `--concurrency` | crawl, links, scrape | `Settings(concurrency=...)` | 10 |
| `--follow site\|page` | crawl, links | `run(follow=...)` | `site` |
| `-i`, `--include PATTERN` | crawl, links, sitemap | `run(include_urls=...)` | none |
| `-e`, `--exclude PATTERN` | crawl, links | `run(exclude_urls=...)` | none |
| `--content article\|page` | crawl, scrape | `Settings(content=...)` | `article` |
| `--exclude-selector CSS` | crawl, scrape | `Settings(exclude_selectors=...)` | none |
| `--strip-links` | crawl, scrape | `Settings(strip_links=True)` | off |
| `-t`, `--timeout SECONDS` | crawl, links, scrape | `Settings(timeout=...)` | 30 |
| `--show-browser` | crawl, links, scrape | `Browser(headless=False)` | off |
| `--html` | crawl, scrape | `Settings(keep_html=True)` | off |
| `--llm MODEL` | crawl | `run(navigator=Navigator(llm=LLM(MODEL)))` | none: follow every link |
| `--llm-base-url`, `--llm-api-key` | crawl | `LLM(base_url=..., api_key=...)` | OpenAI's API |
| `--load-more CLICKS` | crawl | `Navigator(max_load_more=...)` | 20 |
| `--pages FIRST-LAST` | crawl | `Navigator(pages=(FIRST, LAST))` | every page |
| `--goal WORDS` | crawl | `Navigator(goal=WORDS)` | none |
| `-o`, `--output FILE` | all but install-browser | | stdout |
| `--json` | all but install-browser | | off |
| `-v` | all but install-browser | | latest results only |
| `-vv`, `-vvv` | all but install-browser | library logs at INFO, DEBUG | warnings |
| `-q`, `--quiet` | all but install-browser | library logs at ERROR | |

`--include` and `--exclude` take wildcards matched against the URL path and can
be given more than once.

A page that fails is listed with ✗ and why, and saved with its `error` set; the
summary counts the pages read and warns about the ones that failed.

!!! note "Library-first, CLI for the common case"
    Proxies, `Browser(human=True)` and a `schema` during the crawl need the Python
    API.

## Crawling a Section with a Model

Without a model, a crawl follows every same-site link: menus, sidebars and "most
read" boxes lead it out of the section you started in. With `--llm`, a model
plans the crawl instead:

```bash
onecrawler crawl https://example.com/politics -n 200 --llm gpt-4o-mini -o pages.jsonl
```

For each kind of listing page (a section front, its page 2, a sub-section), the model
reads the page once and names, as XPath:

- the links to the list's **items**, which are kept;
- the **next page** of the list;
- the **load more** control, which is clicked until it brings no new items. When a
  click adds nothing, or the control has gone, the page is scrolled to the bottom, as
  many lists load the rest as they scroll; a scroll that adds items counts as a click.
  Clicking stops once the crawl has all the pages it wants;
- **links to more of the list**: its sub-sections and archive.

Each answer is checked on the live page before it is used: the items must be links on
the site, the next page must be one, and "load more" is clicked once and must add
items. A part that fails, including an XPath that matches nothing, is sent back to the
model once, then dropped.

The model then reviews the item links its plan found, each with its text and where it
sits on the page: its region (header, nav, main, aside, footer) and the heading over
its block. It names the ones that are not items, such as a menu or a "most popular"
box that shares the items' class, and those are left out, or a corrected XPath it gives
is used. That is one more call per kind of page.

Pages of the same layout share the plan, and the item pages themselves are kept with
no model call, so a crawl of hundreds of pages costs a handful of calls. If no plan
checks out on the start page, the crawl falls back to following every link.

To keep only some pages of the list, give `--pages`:

```bash
onecrawler crawl https://example.com/politics --llm gpt-4o-mini --pages 10-15
```

Pages are counted from the URL you start at, along its next-page link; on a list that
grows with "load more", each click counts as a page. When the next page's URL carries
its number (`/page/2`, `?page=2`), the crawl goes straight to page 10's URL. Otherwise
pages 1 to 9 are opened to reach it, and their stories are not kept; a "load more" list
is clicked through. The list's sub-sections are not followed. With `--pages`, there is
no limit on the pages kept unless you give `-n`.

Or say what to keep in words, with `--goal`. The model reads it once, before the crawl,
and the log says what it understood:

```bash
onecrawler crawl https://example.com/news --llm gpt-4o-mini --goal 'COVID-19 news from 2020'
```

`--pages`, when given too, wins over the pages the goal names. A topic is matched by
each story's headline on the list, so off-topic stories are never opened; dates are
checked on each story after it is read. See [Navigator](configuration.md#navigator).

A range far into a list, such as `--pages 200-300`, is practical when the page number
is in the URL: the crawl starts at page 200. With a next link alone, pages 1 to 199
are opened one by one first. On a "load more" list every page is a click on one
growing page, so a far range is slow and often stopped by the site, and a list that
loads as you scroll has no pages to count.

`--include` and `--exclude` filter the items kept, not the listing pages that lead
to them. The model is called through an OpenAI-compatible API: OpenAI's own, or
any server that offers one:

```bash
onecrawler crawl https://example.com/politics --llm my-model \
    --llm-base-url http://localhost:8080/v1 -c 1
```

The model is called with temperature 0. The key is read from `--llm-api-key` or
`ONECRAWLER_API_KEY`; a server that needs none takes none. How well the plan fits
depends on the model: a small one may miss part of a list's layout.

## Structured Data with a Model

Crawl first, with no model, and keep each page's HTML; then run a model over the
saved pages:

```bash
onecrawler crawl https://example.com/news -n 50 --html -o pages.jsonl
onecrawler extract pages.jsonl --schema schema.py:Section -m gpt-4o-mini -o stories.jsonl
```

`--schema` names a pydantic model in a Python file (or an importable module):

```python
# schema.py
from pydantic import BaseModel

class Story(BaseModel):
    title: str
    link: str | None = None

class Section(BaseModel):
    stories: list[Story]
```

Each page gives one line with the same keys as a crawl result: the extracted fields
under `data`, or under `error` why the model gave none, so no page goes missing
without a reason. A page saved with `--html` is read as `--content` says; a crawl
that ran without `--html` works too, and the model then reads the page's text.

The crawl stays as fast as without a model, and saved pages can be extracted again,
with a better model or another schema, without crawling the site again.

| Option | Meaning | Default |
|--------|---------|---------|
| `--schema FILE.py:CLASS` | The pydantic model to extract | required |
| `-m`, `--model` | Model name | required |
| `-p`, `--provider` | `openai`, `google` or `ollama` | `openai` |
| `--base-url` | Your own server: llama.cpp, vLLM or another OpenAI-compatible one, or Ollama | |
| `--api-key` | The provider's key; also read from `ONECRAWLER_API_KEY` | |
| `--temperature` | `0` for the same answer every run | the model's |
| `-t`, `--timeout` | Seconds to wait for one reply | 120 |
| `-c`, `--concurrency` | Pages sent to the model at once; `1` for a local server with one slot | 2 |
| `--retries` | Times to ask again after a reply that does not fit | 1 |
| `--content article\|page` | Which text of a page saved with `--html` the model reads | `article` |

A local model, keyless:

```bash
onecrawler extract pages.jsonl --schema schema.py:Section -m my-model \
    --base-url http://localhost:8080/v1 -c 1 --temperature 0
```

It exits with 1 when no page could be extracted, or when the provider refuses the key,
model or URL; some pages failing is a warning.

## Exit Status

| Status | Meaning |
|--------|---------|
| 0 | Results were produced |
| 1 | Nothing was found (an unreachable URL, say), or Chromium is missing |
| 2 | An option or URL was invalid |
| 130 | Interrupted with Ctrl-C |

A crawl that finds nothing exits with 1, so a script can tell an unreachable site
from a successful run.
