"""Run the Crawler against a live site.

Defaults to https://quotes.toscrape.com, a free site built for scraping practice.

Usage:
    uv run python scripts/run_crawler.py [--url <url>] [--limit N] [--concurrency N]

Needs Chromium for Playwright (uv run playwright install chromium); no API key.
"""

import argparse
import asyncio

from onecrawler import Crawler, Settings
from onecrawler.utils import writer

DEFAULT_URL = "https://quotes.toscrape.com"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="where to start")
    parser.add_argument("--limit", type=int, default=100, help="pages to read, at most")
    parser.add_argument("--concurrency", type=int, default=5, help="pages at once")
    return parser.parse_args()


async def main():
    args = parse_args()
    settings = Settings(concurrency=args.concurrency, progress=True)

    print(f"Crawling {args.url}  (limit={args.limit}, concurrency={args.concurrency})")
    async with Crawler(settings) as crawler:
        pages = await crawler.run(args.url, max_pages=args.limit)

    print(f"\nCrawled {len(pages)} page(s):")
    for page in pages:
        note = page["error"] or page["title"] or ""
        print(f"  - {page['url']}  {note}")

    writer.dump_json(pages, "crawled_results.json")
    print("\nSaved results to crawled_results.json")


if __name__ == "__main__":
    asyncio.run(main())
