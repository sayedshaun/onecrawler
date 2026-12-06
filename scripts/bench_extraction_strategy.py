"""Compare content="article" with content="page" on the same live pages.

Finds a shared URL set once with SiteMap (falling back to the start page's links
when the site has no sitemap), reads the SAME pages both ways, and reports:

    - success rate (a result with text)
    - "likely-failed" rate: text shorter than --min-chars, the sign of an article
      extractor that kept only a cookie banner on a page with no article
    - how often "article" fell back to the whole page
    - average/median text length
    - wall-clock and throughput

Defaults to https://quotes.toscrape.com, a free site built for scraping practice.

Usage:
    uv run python scripts/bench_extraction_strategy.py [--url <url>] [--limit N]
        [--concurrency N] [--min-chars N]

Needs Chromium for Playwright (uv run playwright install chromium); no API key.
"""

import argparse
import asyncio
import statistics
import time

from onecrawler import LinkExtractor, Scraper, Settings, SiteMap

DEFAULT_URL = "https://quotes.toscrape.com"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default=DEFAULT_URL,
        help=f"Site URL to discover and scrape (default: {DEFAULT_URL})",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=20,
        help="maximum number of URLs to discover/scrape (default: 20)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=5,
        help="number of concurrent workers (default: 5)",
    )
    parser.add_argument(
        "--min-chars",
        type=int,
        default=80,
        help="extracted text shorter than this counts as 'likely failed' (default: 80)",
    )
    return parser.parse_args()


async def discover_urls(url, limit, concurrency):
    """Sitemap first; the start page's links when a site has no usable sitemap."""
    settings = Settings(concurrency=concurrency)

    urls = await SiteMap(settings).run(url, max_urls=limit)
    if urls:
        return urls, "sitemap"

    async with LinkExtractor(settings) as extractor:
        urls = await extractor.run(url, max_pages=limit, follow="page")
    return urls, "the start page's links"


async def run_content(content, urls, concurrency):
    settings = Settings(content=content, concurrency=concurrency)

    start = time.perf_counter()
    async with Scraper(settings) as scraper:
        pages = await scraper.run(urls)
    elapsed = time.perf_counter() - start

    per_url = [
        {
            "url": page["url"],
            "length": len(page["text"] or ""),
            "success": bool(page["text"]),
            "fell_back": content == "article" and page["content"] == "page",
        }
        for page in pages
    ]
    return per_url, elapsed


def report(label, per_url, elapsed, total_urls, min_chars):
    lengths = [r["length"] for r in per_url]
    successes = [r for r in per_url if r["success"]]
    likely_failed = [r for r in per_url if r["success"] and r["length"] < min_chars]

    success_rate = len(successes) / total_urls * 100 if total_urls else 0.0
    failed_rate = len(likely_failed) / total_urls * 100 if total_urls else 0.0
    avg_len = statistics.mean(lengths) if lengths else 0
    median_len = statistics.median(lengths) if lengths else 0
    rate = total_urls / elapsed if elapsed else 0.0
    fell_back = sum(r["fell_back"] for r in per_url)

    print(f"\n[{label}]")
    print(
        f"  success rate       : {success_rate:.0f}%  ({len(successes)}/{total_urls} non-empty)"
    )
    print(
        f"  likely-failed rate : {failed_rate:.0f}%  "
        f"({len(likely_failed)}/{total_urls} shorter than {min_chars} chars)"
    )
    print(f"  fell back to page  : {fell_back}/{total_urls}")
    print(f"  avg length         : {avg_len:.0f} chars")
    print(f"  median length      : {median_len:.0f} chars")
    print(f"  wall-clock         : {elapsed:.2f} s")
    print(f"  throughput         : {rate:.2f} pages/s")


async def main():
    args = parse_args()

    print(f"Discovering URLs from {args.url}  (limit={args.limit})")
    urls, method = await discover_urls(args.url, args.limit, args.concurrency)
    if not urls:
        print("No URLs discovered; nothing to benchmark.")
        return
    print(f"Discovered {len(urls)} URL(s) via {method}")

    for content in ("article", "page"):
        print(f"Reading {len(urls)} page(s) with content={content!r}...")
        per_url, elapsed = await run_content(content, urls, args.concurrency)
        report(content, per_url, elapsed, len(urls), args.min_chars)


if __name__ == "__main__":
    asyncio.run(main())
