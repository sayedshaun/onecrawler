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
onecrawler crawl https://quotes.toscrape.com -n 10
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
onecrawler scrape $(cat urls.txt) -x markdownify -o pages.json
```

## Options

| Option | Commands | Maps to | Default |
|--------|----------|---------|---------|
| `-n`, `--limit` | crawl, links, sitemap | `link_extraction_limit` (sitemap: `sitemap.max_pages`) | 50 (sitemap: 500) |
| `-c`, `--concurrency` | crawl, links, scrape | `concurrency` | 10 |
| `-s`, `--strategy deep\|shallow` | crawl, links | `link_extraction_strategy` | `deep` |
| `-i`, `--include PATTERN` | crawl, links | `include_link_patterns` | none |
| `-e`, `--exclude PATTERN` | crawl, links | `exclude_link_patterns` | none |
| `-x`, `--extractor heuristic\|markdownify` | crawl, scrape | `scraping_strategy` | `heuristic` |
| `-f`, `--format json\|markdown\|xml\|xmltei` | crawl, scrape | `scraping_output_format` | `json` |
| `--exclude-selector CSS` | crawl, scrape | `exclude_selectors` | none |
| `-t`, `--timeout SECONDS` | crawl, links, scrape | `browser_settings.timeout` | 30 |
| `--show-browser` | crawl, links, scrape | `browser_settings.headless = False` | off |
| `--html` | crawl, scrape | `keep_html` | off |
| `-o`, `--output FILE` | all but install-browser | | stdout |
| `--json` | all but install-browser | | off |
| `-v` | all but install-browser | | latest results only |
| `-vv`, `-vvv` | all but install-browser | `logging_level` INFO, DEBUG | warnings |
| `-q`, `--quiet` | all but install-browser | `logging_level` ERROR | |

`--include` and `--exclude` take wildcards matched against the URL path and can
be given more than once.

!!! note "Library-first, CLI for the common case"
    Proxies and human-behavior simulation need the Python API.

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

Each page gives one line: `{"url": ..., "result": {...}}`, or `{"url": ..., "error":
...}` for a page the model failed on, so no page goes missing without a reason. A
crawl that ran without `--html` works too; the model then reads the page's text.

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
| `-t`, `--timeout` | Seconds to wait for one reply | the provider's |
| `-c`, `--concurrency` | Pages sent to the model at once; `1` for a local server with one slot | 2 |
| `--retries` | Model calls per page before it counts as failed | 2 |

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
