"""Has the model write extraction rules for a page, and fix them until they check
out."""

import json
import logging
from typing import Optional, Type

from pydantic import BaseModel, ValidationError

from ..calls import ask
from ..model import ModelManager
from ..prompt import RULES_FIX_PROMPT, RULES_PROMPT, RULES_SYSTEM_PROMPT
from .check import disagreements, structural_problems
from .rules import PageRules, apply
from .schema import SchemaPlan, build
from .skeleton import skeleton

logger = logging.getLogger(__name__)

# Characters of skeleton the model sees. Past the chrome, a listing's first screens
# show every layout it uses; more would only slow a small model down, and text in
# some scripts costs several tokens a character.
PAGE_BUDGET = 20_000

# Times the model may correct its rules after the first attempt.
MAX_FIXES = 2


class RuleLearner:
    """Learns rules for ``schema`` from one page; counts the model calls it makes."""

    def __init__(self, llm: ModelManager, schema: Type[BaseModel], plan: SchemaPlan):
        self.llm = llm
        self.schema = schema
        self.plan = plan
        self.calls = 0

    def prompt(self, html: str) -> str:
        page = skeleton(html, PAGE_BUDGET).replace("</page>", "</ page>")
        schema = json.dumps(self.schema.model_json_schema(), ensure_ascii=False)
        return RULES_PROMPT.format(schema=schema, page=page)

    async def propose(self, html: str) -> Optional[PageRules]:
        """Asks for a first set of rules."""
        return await self._ask(self.prompt(html))

    async def refine(
        self,
        rules: Optional[PageRules],
        html: str,
        url: str,
        expected: Optional[BaseModel],
    ) -> Optional[PageRules]:
        """Returns ``rules``, corrected until they check out, or None if they never do.

        ``expected`` is what the model extracted from the page directly; without it the
        rules are checked only for finding something.
        """
        prompt = self.prompt(html)
        for attempt in range(MAX_FIXES + 1):
            if rules is None:
                return None

            problems = self.problems(rules, html, url, expected)
            if not problems:
                return rules
            if attempt == MAX_FIXES:
                logger.info(
                    "Gave up on rules for %s after %d corrections: %s",
                    url,
                    MAX_FIXES,
                    "; ".join(problems),
                )
                return None

            logger.debug("Rules for %s need fixing: %s", url, "; ".join(problems))
            rules = await self._ask(
                RULES_FIX_PROMPT.format(
                    prompt=prompt,
                    rules=rules.model_dump_json(),
                    problems="\n".join(f"- {p}" for p in problems),
                )
            )
        return None

    def problems(
        self,
        rules: PageRules,
        html: str,
        url: str,
        expected: Optional[BaseModel],
    ) -> list[str]:
        applied = apply(rules, self.plan, html, url)
        problems = structural_problems(self.plan, applied)
        if problems:
            return problems

        try:
            from_rules, dropped = build(
                self.schema, self.plan, applied.fields, applied.lists
            )
        except ValidationError as exc:
            return [f"the values read do not fit the schema: {_first_error(exc)}"]

        if dropped:
            total = sum(len(items) for items in applied.lists.values())
            problems.append(
                f"{dropped} of {total} items read did not fit the schema, so the "
                "rules read the wrong elements or the wrong part of them"
            )
        if expected is not None:
            problems.extend(disagreements(self.plan, from_rules, expected, url))
        return problems

    async def _ask(self, prompt: str) -> Optional[PageRules]:
        self.calls += 1
        return await ask(self.llm, prompt, PageRules, RULES_SYSTEM_PROMPT)


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    where = ".".join(str(part) for part in error["loc"])
    return f"{where}: {error['msg']}"
