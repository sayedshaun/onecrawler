import logging
from typing import List, Optional
from urllib.parse import urlparse

from ...browser import close_quietly
from .helper import wildcard_link_match

logger = logging.getLogger(__name__)


async def extract_url_from_current_page(
    url: str,
    browser,
    include_link_patterns: Optional[List[str]] = None,
    exclude_link_patterns: Optional[List[str]] = None,
    max_links: Optional[int] = None,
) -> List[str]:
    """Extracts internal links from a single page.

    Navigates to the specified URL using a browser, extracts all anchor tags,
    filters them based on domain and patterns, and optionally uses AI
    classification.

    Args:
        url (str): The URL of the page to parse.
        browser (GoogleChrome): The browser instance to use.
        include_link_patterns (Optional[List[str]]): Glob patterns for path filtering.
        exclude_link_patterns (Optional[List[str]]): Glob patterns for path filtering.
        max_links (Optional[int]): Maximum number of links to extract.

    Returns:
        List[str]: A list of absolute internal URLs found on the page.
    """
    logger.info(f"Starting shallow link extraction from {url}")

    if max_links == 0:
        logger.info("max_links is 0, skipping link extraction")
        return []

    links = set()
    page = await browser.new_page()
    browser_settings = browser.settings

    try:
        logger.debug(f"Navigating to {url}")

        await page.goto(
            url,
            wait_until=browser_settings.wait_until,
            timeout=browser_settings.timeout,
        )

        hrefs = await page.eval_on_selector_all(
            "a", "els => els.map(e => e.href).filter(h => h)"
        )

        logger.debug(f"Found {len(hrefs)} anchor elements")

        # The page may have landed somewhere else (a bare domain redirecting to
        # www, http to https); its links belong to where it landed, not to where
        # the navigation was aimed.
        landed_url = page.url or url
        parsed_base = urlparse(landed_url)
        base_domain = parsed_base.netloc
        base_prefix = f"{parsed_base.scheme}://{parsed_base.netloc}"

        for href in hrefs:
            if not isinstance(href, str) or not href:
                continue

            if href.startswith(("javascript:", "mailto:")):
                continue

            parsed = urlparse(href)

            if parsed.netloc != base_domain:
                continue

            if href.rstrip("/") == landed_url.rstrip("/"):
                continue

            logger.debug(f"Considering URL: {href}")

            if include_link_patterns:
                if not wildcard_link_match(
                    href,
                    base_prefix,
                    include_link_patterns,
                ):
                    continue

            if exclude_link_patterns:
                if wildcard_link_match(
                    href,
                    base_prefix,
                    exclude_link_patterns,
                ):
                    logger.debug(f"Excluded URL: {href}")
                    continue

            links.add(href)

            if max_links is not None and len(links) >= max_links:
                logger.info("Reached max_links limit, stopping early")
                break

        logger.info(f"Extracted {len(links)} internal links")

    finally:
        await close_quietly(page)

    return list(links)
