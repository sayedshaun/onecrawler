"""Find a site's pages with SiteMap, then read them with the Scraper.

Defaults to https://quotes.toscrape.com, a free site built for scraping practice.

Usage:
    uv run python scripts/run_scraper.py [--url <url>] [--limit N] [--concurrency N]

Needs Chromium for Playwright (uv run playwright install chromium); no API key.
"""

import argparse
import asyncio

from onecrawler import Scraper, Settings, SiteMap
from onecrawler.utils import writer

DEFAULT_URL = "https://quotes.toscrape.com"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="the site to read")
    parser.add_argument("--limit", type=int, default=100, help="pages to read, at most")
    parser.add_argument("--concurrency", type=int, default=5, help="pages at once")
    return parser.parse_args()


async def main():
    args = parse_args()
    settings = Settings(concurrency=args.concurrency, progress=True)

    urls = await SiteMap(settings).run(args.url, max_urls=args.limit)

    async with Scraper(settings) as scraper:
        pages = await scraper.run(urls)

    print(f"\nScraped {len(pages)} page(s):")
    for page in pages:
        note = page["error"] or page["title"] or ""
        print(f"  - {page['url']}  {note}")

    writer.dump_json(pages, "scraped_results.json")
    print("\nSaved results to scraped_results.json")


if __name__ == "__main__":
    asyncio.run(main())
