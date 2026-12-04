"""Extracts pages with rules learned once per site, and the model only where they fail.

The first page of a site costs two model calls at once: one writes rules, one extracts
the page directly so the rules can be checked against it. Every later page built from
the same template costs none. A page the rules do not fit (another template, a redesign)
teaches a new set; a site whose pages never yield rules that check out goes back to per-
page extraction.
"""

import asyncio
import logging
from collections import Counter, defaultdict
from typing import Awaitable, Callable, Optional, Type
from urllib.parse import urlparse

from lxml import etree
from pydantic import BaseModel, ValidationError

from .learner import RuleLearner
from .rules import PageRules, apply
from .schema import SchemaPlan, build

logger = logging.getLogger(__name__)

# Rule sets kept per site, one per page template.
MAX_TEMPLATES = 5

# Failed attempts to learn rules before a site is left to per-page extraction.
MAX_FAILED_LEARNING = 3

PerPage = Callable[[str, str], Awaitable[Optional[BaseModel]]]


class RuleExtractor:
    """Extracts with rules learned per site, falling back to ``per_page``.

    ``per_page(url, html)`` extracts one page with the model; it is the fallback, and
    the reference learned rules are checked against.
    """

    def __init__(
        self,
        learner: RuleLearner,
        schema: Type[BaseModel],
        plan: SchemaPlan,
        per_page: PerPage,
    ):
        self.learner = learner
        self.schema = schema
        self.plan = plan
        self.per_page = per_page
        self.stats: Counter = Counter()
        self._rules: dict[str, list[PageRules]] = defaultdict(list)
        self._failed: Counter = Counter()
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def extract(self, url: str, html: str) -> Optional[BaseModel]:
        site = urlparse(url).netloc
        result = self._with_known_rules(site, url, html)
        if result is not None:
            return result

        if self._may_learn(site):
            # One learner per site at a time: workers that reach a new site together
            # wait for its rules rather than each paying to learn them.
            async with self._locks[site]:
                result = self._with_known_rules(site, url, html)
                if result is not None:
                    return result
                if self._may_learn(site):
                    return await self._learn(site, url, html)

        self.stats["by_model"] += 1
        return await self.per_page(url, html)

    def _may_learn(self, site: str) -> bool:
        return (
            len(self._rules[site]) < MAX_TEMPLATES
            and self._failed[site] < MAX_FAILED_LEARNING
        )

    def _with_known_rules(self, site: str, url: str, html: str) -> Optional[BaseModel]:
        for rules in self._rules[site]:
            result = self._run(rules, url, html)
            if result is not None:
                self.stats["by_rules"] += 1
                return result
        return None

    def _run(self, rules: PageRules, url: str, html: str) -> Optional[BaseModel]:
        """Returns what ``rules`` read from the page, or None when they do not fit
        it."""
        try:
            applied = apply(rules, self.plan, html, url)
            result, dropped = build(
                self.schema, self.plan, applied.fields, applied.lists
            )
        except (ValidationError, etree.LxmlError, ValueError) as exc:
            logger.debug("Rules do not fit %s: %s", url, exc)
            return None

        # A record page has no item count to go by: if most fields the rules cover
        # read nothing, the page is not the template they were learned on.
        covered = [r for r in rules.fields if r.xpath.strip()]
        found = [r for r in covered if applied.fields.get(r.name)]
        if covered and len(found) * 2 < len(covered):
            logger.debug("Rules do not fit %s: most fields read nothing", url)
            return None

        for list_field in self.plan.lists:
            items = getattr(result, list_field.name)
            read = len(applied.lists.get(list_field.name, []))
            # No items, or half of them unreadable, means another template; a page
            # that really lists nothing costs one model call to find that out.
            if not items or dropped * 2 > read:
                logger.debug("Rules do not fit %s: %s", url, list_field.name)
                return None
        return result

    async def _learn(self, site: str, url: str, html: str) -> Optional[BaseModel]:
        # The direct extraction is what the rules are checked against, and the page's
        # result if they fail. The two calls run one after the other: a local server
        # with one slot refuses a second request rather than queueing it.
        proposal = await self.learner.propose(html)
        expected = await self.per_page(url, html)

        if expected is None:
            logger.info(
                "Checking rules for %s against what they read alone; direct "
                "extraction of the page failed",
                url,
            )
        rules = await self.learner.refine(proposal, html, url, expected)
        if rules is None:
            self._failed[site] += 1
            logger.info("No reliable rules for %s; extracting it with the model", url)
            self.stats["by_model"] += 1
            return expected

        self._rules[site].append(rules)
        logger.info(
            "Learned extraction rules for %s (%d set%s for %s)",
            url,
            len(self._rules[site]),
            "" if len(self._rules[site]) == 1 else "s",
            site,
        )
        # The rules agreed with the model wherever both read a value, and they read
        # this page the way they will read the rest of the site.
        result = self._with_known_rules(site, url, html)
        if result is None:
            self.stats["by_model"] += 1
            return expected
        return result

    def summary(self) -> str:
        return (
            f"{self.stats['by_rules']} pages extracted by learned rules, "
            f"{self.stats['by_model']} by the model, "
            f"{self.learner.calls} model calls to learn rules"
        )
