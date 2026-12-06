"""Run the LinkExtractor against a live site.

Defaults to https://quotes.toscrape.com, a free site built for scraping practice.

Usage:
    uv run python scripts/run_link_extractor.py [--url <url>] [--limit N]
        [--concurrency N] [--follow site|page]

Needs Chromium for Playwright (uv run playwright install chromium).
"""

import argparse
import asyncio

from onecrawler import LinkExtractor, Settings

DEFAULT_URL = "https://quotes.toscrape.com"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="where to start")
    parser.add_argument("--limit", type=int, default=100, help="links to find, at most")
    parser.add_argument("--concurrency", type=int, default=5, help="pages at once")
    parser.add_argument(
        "--follow",
        choices=["site", "page"],
        default="site",
        help="follow links across the site, or take only the start page's links",
    )
    return parser.parse_args()


async def main():
    args = parse_args()
    settings = Settings(concurrency=args.concurrency, progress=True)

    print(
        f"Finding links on {args.url}  (follow={args.follow}, "
        f"limit={args.limit}, concurrency={args.concurrency})"
    )
    async with LinkExtractor(settings) as extractor:
        links = await extractor.run(args.url, max_pages=args.limit, follow=args.follow)

    print(f"\nFound {len(links)} link(s):")
    for link in links:
        print(f"  - {link}")


if __name__ == "__main__":
    asyncio.run(main())
