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
| `install-browser` | Downloads the Chromium build OneCrawler drives | no |

Run `onecrawler COMMAND --help` for every option of a command.

## Where Results Go

The CLI decides by who is reading:

- **In a terminal**, you see a tqdm-style progress bar with the latest few results under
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
| `-o`, `--output FILE` | all but install-browser | | stdout |
| `--json` | all but install-browser | | off |
| `-v` | all but install-browser | | latest results only |
| `-vv`, `-vvv` | all but install-browser | `logging_level` INFO, DEBUG | warnings |
| `-q`, `--quiet` | all but install-browser | `logging_level` ERROR | |

`--include` and `--exclude` take wildcards matched against the URL path and can
be given more than once.

!!! note "Library-first, CLI for the common case"
    Proxies, GenAI extraction and human-behavior simulation need the Python API.

## Exit Status

| Status | Meaning |
|--------|---------|
| 0 | Results were produced |
| 1 | Nothing was found (an unreachable URL, say), or Chromium is missing |
| 2 | An option or URL was invalid |
| 130 | Interrupted with Ctrl-C |

A crawl that finds nothing exits with 1, so a script can tell an unreachable site
from a successful run.
