"""The model's plan for crawling one kind of page, and what it finds on a page.

A page with fewer than ``MIN_ITEMS`` item links is not the listing a plan was made for.
"""

from dataclasses import dataclass, field
from typing import Literal
from collections.abc import Callable

from pydantic import BaseModel

from .dom import find, link_urls, parse, place_of, text_of

_REL_NEXT = "//link[@rel='next'] | //a[@rel='next']"

MIN_ITEMS = 2


class NavigationPlan(BaseModel):
    """How to crawl pages of one layout, as the model returns it.

    Each XPath is empty when the page has no such element.
    """

    page_kind: Literal["listing", "content", "other"]
    item_links: str
    next_page: str
    load_more: str
    listing_links: str


class ItemReview(BaseModel):
    """The model's look at the links its plan's item_links found."""

    not_items: list[int]
    item_links: str


@dataclass
class PageLinks:
    """What a plan found on one page, same-site links only."""

    items: list[str] = field(default_factory=list)
    next_page: list[str] = field(default_factory=list)
    listings: list[str] = field(default_factory=list)
    has_load_more: bool = False


def read_links(
    plan: NavigationPlan, html: str, url: str, same_site: Callable[[str], bool]
) -> PageLinks:
    """Runs ``plan``'s XPath on ``html``, keeping links ``same_site`` accepts.

    Without a next-page XPath, the page's own rel="next" is used, where CMSs name the
    next page of a list.
    """
    tree = parse(html)

    def links(xpath: str) -> list[str]:
        return [
            u for u in link_urls(find(tree, xpath), url) if same_site(u) and u != url
        ]

    items = links(plan.item_links)
    item_set = set(items)
    next_page = links(plan.next_page) if plan.next_page.strip() else links(_REL_NEXT)
    return PageLinks(
        items=items,
        next_page=[u for u in next_page if u not in item_set][:1],
        listings=[u for u in links(plan.listing_links) if u not in item_set],
        has_load_more=bool(find(tree, plan.load_more)),
    )


def item_links_with_text(
    plan: NavigationPlan, html: str, url: str, same_site: Callable[[str], bool]
) -> list[tuple[str, str, str]]:
    """Each item link ``plan`` finds on ``html``, once each, with the text it shows and
    where it sits on the page (see ``place_of``)."""
    seen: dict[str, tuple[str, str, str]] = {}
    for match in find(parse(html), plan.item_links):
        for link in link_urls([match], url):
            if same_site(link) and link != url:
                seen.setdefault(link, (link, text_of(match), place_of(match)))
    return list(seen.values())


def problems(plan: NavigationPlan, found: PageLinks) -> list[str]:
    """Lists what the plan claims but the page does not bear out."""
    if plan.page_kind != "listing":
        return []

    issues = []
    if len(found.items) < MIN_ITEMS:
        issues.append(
            f"item_links {plan.item_links!r} found {len(found.items)} links to pages "
            "on this site; a listing has many"
        )
    if plan.next_page.strip() and not found.next_page:
        issues.append(
            f"next_page {plan.next_page!r} found no link to another page on this site"
        )
    if plan.listing_links.strip() and not found.listings:
        issues.append(
            f"listing_links {plan.listing_links!r} found no links to pages on this "
            "site other than the items"
        )
    if plan.load_more.strip() and not found.has_load_more:
        issues.append(f"load_more {plan.load_more!r} matched nothing")
    return issues


def without(plan: NavigationPlan, parts: list[str]) -> NavigationPlan:
    """Returns ``plan`` with the named parts emptied, to keep what checked out."""
    return plan.model_copy(update={part: "" for part in parts})
