"""Reads a crawl's goal, said in words, into what to keep: a topic, dates and pages.

The model reads the goal once, before any page loads; the log says what was understood,
so a goal read wrongly shows before the crawl spends its time. What the goal names is
then kept by the crawl's existing parts: its pages by the navigator's page range, its
dates by the same check as ``filters.by_date``.
"""

import logging
from dataclasses import dataclass
from datetime import date
from typing import List, Optional, Tuple

from pydantic import BaseModel

from ...settings.navigator import Navigator as NavigatorSettings
from ..scraper.genai.calls import ask
from ..scraper.genai.model import ModelManager

logger = logging.getLogger(__name__)

# Tries at reading the goal before the crawl gives up on it.
ATTEMPTS = 2

SYSTEM_PROMPT = """You turn what a person wants from a web crawl into fields. A crawler
walks a list of items on one website, such as a news section, and keeps some of them.

From the person's words, give:
- topic: what the items they want are about, in a few words, such as "COVID-19" or
  "football transfers"; "" when they want every item.
- start_date, end_date: the first and last day of the items they want, as
  YYYY-MM-DD; "" for a bound they do not give. A year means its whole year, a month
  its whole month. Read dates such as "last month" from today's date.
- first_page, last_page: the pages of the list they want, counted from 1; 0 for a
  bound they do not give. Pages are the list's own pages, not items.

Give only what the words say; never guess a topic, a date or a page they did not ask
for."""

GOAL_PROMPT = """Today is {today}.

What the person wants: {goal}"""


class GoalReply(BaseModel):
    """What the model read from a goal; empty strings and zeros mean not given."""

    topic: str
    start_date: str
    end_date: str
    first_page: int
    last_page: int


@dataclass(frozen=True)
class Goal:
    """What a crawl keeps, as read from its goal; None where the goal says nothing."""

    topic: Optional[str] = None
    dates: Optional[Tuple[Optional[date], Optional[date]]] = None
    pages: Optional[Tuple[int, int]] = None


class GoalError(ValueError):
    """The model gave no reading of the goal that could be used."""


async def read_goal(
    model: ModelManager, navigator: NavigatorSettings, today: Optional[date] = None
) -> Goal:
    """What ``navigator``'s goal asks to keep; an empty ``Goal`` when it has none.

    ``navigator.pages``, when given, wins over the pages the goal names.

    Raises:
        GoalError: When no reply of the model could be read; a crawl that ignored
            the goal would keep the wrong pages.
        LLMConfigurationError: When the provider refuses the key, model or URL.
    """
    if navigator.goal is None:
        return Goal(pages=navigator.pages)

    prompt = GOAL_PROMPT.format(
        today=(today or date.today()).isoformat(), goal=navigator.goal
    )
    for attempt in range(1, ATTEMPTS + 1):
        reply = await ask(model, prompt, GoalReply, SYSTEM_PROMPT)
        if reply is not None:
            break
        logger.debug("No reading of the goal; asking again (%d)", attempt + 1)
    else:
        raise GoalError(
            f"The LLM could not read the goal {navigator.goal!r}; try again, or "
            "say it more plainly"
        )

    reply = reply if isinstance(reply, GoalReply) else GoalReply.model_validate(reply)
    goal = Goal(
        topic=_topic(reply),
        dates=_dates(reply),
        pages=navigator.pages or _pages(reply),
    )
    logger.info("Goal %r understood as: %s", navigator.goal, describe(goal))
    return goal


def describe(goal: Goal) -> str:
    """What ``goal`` keeps, in a line for the log."""
    parts: List[str] = []
    if goal.topic:
        parts.append(f"topic={goal.topic!r}")
    if goal.dates:
        start, end = goal.dates
        parts.append(
            f"dates={start.isoformat() if start else '…'} to "
            f"{end.isoformat() if end else '…'}"
        )
    if goal.pages:
        parts.append(f"pages={goal.pages[0]}-{goal.pages[1]}")
    return ", ".join(parts) or "every item"


def _topic(reply: GoalReply) -> Optional[str]:
    return reply.topic.strip() or None


def _dates(reply: GoalReply):
    try:
        start, end = _day(reply.start_date), _day(reply.end_date)
    except ValueError:
        logger.warning(
            "Leaving out the goal's dates, which do not read: %r to %r",
            reply.start_date,
            reply.end_date,
        )
        return None
    if start is None and end is None:
        return None
    if start and end and start > end:
        logger.warning(
            "Leaving out the goal's dates, which run from %s back to %s", start, end
        )
        return None
    return start, end


def _day(text: str) -> Optional[date]:
    return date.fromisoformat(text.strip()) if text.strip() else None


def _pages(reply: GoalReply):
    first, last = reply.first_page, reply.last_page
    if first <= 0 and last <= 0:
        return None
    first = max(first, 1)
    if last <= 0:
        logger.warning(
            "The goal gives a first page, %d, but no last; leaving pages out", first
        )
        return None
    if first > last:
        logger.warning(
            "Leaving out the goal's pages, which run from %d down to %d", first, last
        )
        return None
    return first, last
