"""Run SiteMap against a live site.

Defaults to https://quotes.toscrape.com, a free site built for scraping practice.

Usage:
    uv run python scripts/run_sitemap.py [--url <url>] [--limit N]

No browser needed: SiteMap reads sitemaps over HTTP.
"""

import argparse
import asyncio

from onecrawler import Settings, SiteMap

DEFAULT_URL = "https://quotes.toscrape.com"


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL, help="the site to map")
    parser.add_argument("--limit", type=int, default=100, help="URLs to find, at most")
    return parser.parse_args()


async def main():
    args = parse_args()
    print(f"Mapping {args.url}  (limit={args.limit})")

    urls = await SiteMap(Settings()).run(args.url, max_urls=args.limit)

    print(f"\nFound {len(urls)} URL(s):")
    for url in urls:
        print(f"  - {url}")


if __name__ == "__main__":
    asyncio.run(main())
