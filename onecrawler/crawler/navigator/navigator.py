"""Plans, from the model, for crawling each kind of listing page on a site.

The model is asked once per kind of page, not for every page: a section front page and
its page 2 share a plan, and the items a listing links to are kept without asking at
all. A page of the same shape the plan does not fit, such as an archive beside a section
front, gets a plan of its own. Every plan is checked on the live page before it is used,
including a real click on its "load more" control, and a part that fails is sent back to
the model once; a part that still fails is dropped, so the rest of the plan can be used.
The model then sees the links its item XPath found, with their text, and names any that
are not items, such as a site menu that shares the items' class; it may give a better
XPath, or the links it named are left out.
"""

import asyncio
import contextlib
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Set, Type
from urllib.parse import urlparse

from pydantic import BaseModel

from ..scraper.genai.calls import ask
from ..scraper.genai.model import ModelManager
from .dom import skeleton
from .load_more import counted, load_more
from .plan import (
    MIN_ITEMS,
    ItemReview,
    NavigationPlan,
    PageLinks,
    item_links_with_text,
    problems,
    read_links,
    without,
)
from .prompt import FIX_PROMPT, PAGE_PROMPT, REVIEW_PROMPT, SYSTEM_PROMPT
from .topic import TopicChooser

logger = logging.getLogger(__name__)

# Characters of skeleton the model reads.
PAGE_BUDGET = 20_000

# Kinds of page, per site, the model may be asked about, and failed plans after
# which it is not asked again.
MAX_PLANS = 10
MAX_FAILED = 3

# Item links, at most, the model reviews.
REVIEW_LINKS = 60

# Tries at one model call, for a server that times out or drops the connection.
ASK_ATTEMPTS = 2

SameSite = Callable[[str], bool]


@dataclass
class Visit:
    """What to do with a page: keep it as content, or follow its links.

    ``pages`` is the next page and the other listings; ``next_page`` is the next page
    alone. ``batches`` splits ``items`` by page of the list: the page as loaded, then
    what each "load more" click added.
    """

    kind: str
    items: List[str] = field(default_factory=list)
    pages: List[str] = field(default_factory=list)
    next_page: List[str] = field(default_factory=list)
    batches: List[List[str]] = field(default_factory=list)


class Navigator:
    """Asks the model how to crawl each kind of listing page, and follows its plan."""

    def __init__(
        self, llm: ModelManager, max_load_more: int = 20, topic: Optional[str] = None
    ):
        self.llm = llm
        self.max_load_more = max_load_more
        self.topic = topic
        self.calls = 0
        self._chooser = TopicChooser(topic, self._ask) if topic else None
        self._plans: dict[tuple, Optional[NavigationPlan]] = {}
        self._failed: Counter = Counter()
        # Links the model said its item XPath matches but are not items, by site and
        # XPath.
        self._not_items: dict[tuple, set] = {}
        self._locks: dict[tuple, asyncio.Lock] = defaultdict(asyncio.Lock)
        # One model call at a time: there are few, and a local server often has a
        # single slot, where a second call waits out the first and times out.
        self._asking = asyncio.Lock()

    async def visit(
        self,
        page,
        url: str,
        same_site: SameSite,
        wanted: int,
        max_clicks: Optional[int] = None,
        stop: Optional[asyncio.Event] = None,
    ) -> Optional[Visit]:
        """Plans the loaded ``page`` and returns what to keep and follow.

        "Load more" is clicked until ``wanted`` items are on the page, at most
        ``max_clicks`` times (``max_load_more`` when None). Returns None when no plan
        for this kind of page checks out. Links are read against the URL the page landed
        on, which a redirect may have changed.
        """
        url = getattr(page, "url", "") or url
        site = urlparse(url).netloc
        plan = await self._plan(page, url, same_site, (site, url_shape(url)))
        if plan is not None and plan.page_kind == "listing":
            found = self._read(plan, await page.content(), url, same_site)
            if len(found.items) < MIN_ITEMS:
                # Same URL shape, other layout: an archive beside a section front.
                # This page gets a plan of its own.
                logger.debug("The plan for %s does not fit %s", url_shape(url), url)
                path = urlparse(url).path or "/"
                plan = await self._plan(page, url, same_site, (site, path))
                if plan is not None and plan.page_kind == "listing":
                    found = self._read(plan, await page.content(), url, same_site)
                    if len(found.items) < MIN_ITEMS:
                        return None

        if plan is None:
            return None
        if plan.page_kind != "listing":
            return Visit(plan.page_kind)

        items, batches = found.items, [found.items]
        clicks = self.max_load_more if max_clicks is None else max_clicks

        count = None
        if self._chooser:

            async def count(shown):
                return len(await self._about_topic(page, plan, url, same_site, shown))

        if plan.load_more and clicks > 0 and await counted(items, count) < wanted:
            clicked = await load_more(
                page,
                url,
                plan.load_more,
                lambda html: self._read(plan, html, url, same_site).items,
                clicks,
                wanted,
                count,
                stop,
            )
            items, batches = clicked.items, clicked.batches
            logger.debug("Loaded more on %s %d times", url, clicked.clicks)
        if self._chooser:
            keep = await self._about_topic(page, plan, url, same_site, items)
            items = [u for u in items if u in keep]
            batches = [[u for u in batch if u in keep] for batch in batches]
        return Visit(
            "listing", items, found.next_page + found.listings, found.next_page, batches
        )

    async def _plan(
        self, page, url: str, same_site: SameSite, key: tuple
    ) -> Optional[NavigationPlan]:
        if key not in self._plans:
            async with self._locks[key]:
                if key not in self._plans:
                    plan = await self._learn(page, url, same_site)
                    if plan is _NO_ANSWER:
                        # The model could not be reached; the next page of this
                        # kind asks again.
                        return None
                    self._plans[key] = plan
        return self._plans[key]

    async def _learn(
        self, page, url: str, same_site: SameSite
    ) -> Optional[NavigationPlan]:
        site = urlparse(url).netloc
        if self._failed[site] >= MAX_FAILED or self._plan_count(site) >= MAX_PLANS:
            return None

        html = await page.content()
        prompt = PAGE_PROMPT.format(
            url=url, page=skeleton(html, PAGE_BUDGET).replace("</page>", "</ page>")
        )
        plan = await self._ask(prompt)
        if plan is None:
            self._failed[site] += 1
            return _NO_ANSWER
        issues = await self._check(page, url, plan, same_site)
        if issues:
            logger.debug("Plan for %s needs fixing: %s", url, "; ".join(issues))
            fixed = await self._ask(
                FIX_PROMPT.format(
                    prompt=prompt,
                    plan=plan.model_dump_json(),
                    problems="\n".join(f"- {issue}" for issue in issues),
                )
            )
            plan = await self._keep_what_works(page, url, fixed or plan, same_site)

        if plan is None:
            self._failed[site] += 1
            logger.info("No crawl plan for %s checked out", url)
            return None
        if plan.page_kind == "listing":
            plan = await self._review(page, url, prompt, plan, same_site)

        logger.debug("Plan for %s: %s", url, plan.model_dump_json())
        logger.info(
            "Crawl plan for %s: %s%s%s%s%s",
            url,
            plan.page_kind,
            ", items" if plan.item_links else "",
            ", next page" if plan.next_page else "",
            ", load more" if plan.load_more else "",
            ", more listings" if plan.listing_links else "",
        )
        return plan

    async def _check(
        self, page, url: str, plan: NavigationPlan, same_site: SameSite
    ) -> List[str]:
        found = read_links(plan, await page.content(), url, same_site)
        issues = problems(plan, found)
        if not issues and plan.load_more:
            issues.extend(await _check_load_more(page, url, plan, same_site, found))
        return issues

    async def _keep_what_works(
        self, page, url: str, plan: NavigationPlan, same_site: SameSite
    ) -> Optional[NavigationPlan]:
        # Drops the parts still failing; a listing whose items fail has nothing left.
        for part in ("next_page", "listing_links", "load_more"):
            issues = await self._check(page, url, plan, same_site)
            if not issues:
                return plan
            failing = [issue for issue in issues if issue.startswith(part)]
            if any(_LEFT_PAGE in issue for issue in failing) and not plan.next_page:
                # A "load more" that opens another page of the list is its next-page
                # link.
                plan = plan.model_copy(
                    update={"next_page": plan.load_more, "load_more": ""}
                )
            elif failing:
                plan = without(plan, [part])
        if await self._check(page, url, plan, same_site):
            return None
        return plan

    async def _review(
        self, page, url: str, prompt: str, plan: NavigationPlan, same_site: SameSite
    ) -> NavigationPlan:
        # A class the items share is often the site menu's too; only reading the
        # links tells them apart, and that is the model's call.
        html = await page.content()
        links = item_links_with_text(plan, html, url, same_site)[:REVIEW_LINKS]
        listed = "\n".join(
            f"{n}. {text or '(no text)'} | {link} | in: {place or 'the page'}"
            for n, (link, text, place) in enumerate(links, 1)
        )
        review = await self._ask(
            REVIEW_PROMPT.format(prompt=prompt, xpath=plan.item_links, links=listed),
            ItemReview,
        )
        if review is None:
            return plan
        wrong = {links[n - 1][0] for n in review.not_items if 1 <= n <= len(links)}
        if not wrong:
            return plan
        if review.item_links.strip():
            fixed = plan.model_copy(update={"item_links": review.item_links})
            corrected = read_links(fixed, html, url, same_site)
            if len(corrected.items) >= MIN_ITEMS and not wrong & set(corrected.items):
                if not fixed.load_more or not await _check_load_more(
                    page, url, fixed, same_site, corrected
                ):
                    logger.debug("Item links for %s corrected on review", url)
                    return fixed
                logger.debug(
                    "Corrected item links for %s miss what load more adds", url
                )
        logger.debug(
            "Leaving out %d links on %s that are not items: %s",
            len(wrong),
            url,
            sorted(wrong),
        )
        self._not_items[(urlparse(url).netloc, plan.item_links)] = wrong
        return plan

    def _read(
        self, plan: NavigationPlan, html: str, url: str, same_site: SameSite
    ) -> PageLinks:
        found = read_links(plan, html, url, same_site)
        wrong = self._not_items.get((urlparse(url).netloc, plan.item_links))
        if wrong:
            found.items = [u for u in found.items if u not in wrong]
        return found

    async def _about_topic(
        self, page, plan: NavigationPlan, url: str, same_site: SameSite, items
    ) -> Set[str]:
        """The ``items`` about the topic, judged by the headlines the page shows."""
        headlines = {
            link: text
            for link, text, _ in item_links_with_text(
                plan, await page.content(), url, same_site
            )
        }
        return await self._chooser.about(
            [(link, headlines.get(link, "")) for link in items], url
        )

    async def _ask(
        self,
        prompt: str,
        schema: Type[BaseModel] = NavigationPlan,
        system: str = SYSTEM_PROMPT,
    ) -> Optional[BaseModel]:
        # A busy or briefly unreachable server is asked once more.
        for _ in range(ASK_ATTEMPTS):
            self.calls += 1
            async with self._asking:
                answer = await ask(self.llm, prompt, schema, system)
            if answer is not None:
                return answer
        return None

    def _plan_count(self, site: str) -> int:
        return sum(1 for (s, _), p in self._plans.items() if s == site and p)

    def summary(self) -> str:
        learned = sum(1 for p in self._plans.values() if p)
        line = f"{self.calls} model calls planned {learned} kinds of page"
        if self._chooser:
            line += f"; {self._chooser.summary()}"
        return line


async def _check_load_more(
    page, url: str, plan: NavigationPlan, same_site: SameSite, found: PageLinks
) -> List[str]:
    clicked = await load_more(
        page,
        url,
        plan.load_more,
        lambda html: read_links(plan, html, url, same_site).items,
        max_clicks=1,
        wanted=len(found.items) + 1,
    )
    if clicked.clicks and not clicked.left_page:
        # The click loaded page 2 into this page; page numbers count from page 1.
        with contextlib.suppress(Exception):
            await page.goto(url)
    if clicked.left_page:
        return [
            f"load_more {plan.load_more!r} {_LEFT_PAGE} for {clicked.left_page}; a "
            "link to another page of the list belongs in next_page"
        ]
    if clicked.clicks == 0:
        return [f"load_more {plan.load_more!r} could not be clicked"]
    if clicked.added_nothing:
        return [f"load_more {plan.load_more!r} was clicked but added no item links"]
    return []


_LEFT_PAGE = "left the page"

# What _learn returns when the model gave no answer at all, as opposed to a plan that
# did not check out.
_NO_ANSWER = NavigationPlan(
    page_kind="other", item_links="", next_page="", load_more="", listing_links=""
)

_NUMBER = re.compile(r"^\d+$")


_DIGITS = re.compile(r"\d+")


def page_url(current: str, following: str, number: int, target: int) -> Optional[str]:
    """The URL of page ``target`` of a list, from page ``number``'s URL and the next
    page's, or None when they show no page number to change.

    ``/news`` and ``/news/page/2`` give ``/news/page/245``; so do ``/news?page=1`` and
    ``/news?page=2``. A list that only grows with "load more" has no such URLs.
    """
    found = None
    for match in _DIGITS.finditer(following):
        if int(match.group()) != number + 1:
            continue
        before, after = following[: match.start()], following[match.end() :]
        this_page = before + str(number) + after
        # A first page often has no number: the next page's URL is its own with the
        # page part added after it.
        added = number == 1 and match.start() >= len(current.rstrip("/"))
        if _same(this_page, current) or (
            added and following.startswith(current.rstrip("/"))
        ):
            if found is not None:
                return None  # two numbers fit: no telling which is the page
            found = before + str(target) + after
    return found


def _same(a: str, b: str) -> bool:
    return a.rstrip("/") == b.rstrip("/")


def url_shape(url: str) -> str:
    """The layout a URL's path suggests: words and numbers by position.

    ``/politics`` and ``/sports`` share a shape, as do ``/politics/bnp/419608`` and
    ``/sports/cricket/419356``; the query is ignored, so a list's page 2 shares its page
    1's shape.
    """
    segments = [s for s in urlparse(url).path.split("/") if s]
    return "/" + "/".join("n" if _NUMBER.match(s) else "w" for s in segments)
