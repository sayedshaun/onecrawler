"""Keeping only the items of a list that are about a crawl's topic, by headline."""

import pytest

from onecrawler.crawler.navigator import NavigationPlan, Navigator, Visit
from onecrawler.crawler.navigator.plan import ItemReview
from onecrawler.crawler.navigator.topic import (
    BATCH,
    TopicReply,
    batches,
    chosen,
    topic_prompt,
)
from tests.test_navigator import (
    GOOD,
    LIST,
    SITE,
    FakeLLM,
    FakeNavigator,
    FakePage,
    _runtime,
    listing,
    loads_five_more,
    no_settling,  # noqa: F401  clicks wait for nothing
    same_site,
)


# No "load more", so checking the plan clicks nothing and waits for nothing.
PLAN = GOOD.model_copy(update={"load_more": ""})


def _page(first=1, count=5):
    return FakePage(listing(first=first, count=count, more=False))


def _navigator(*replies, topic="COVID-19", plan=None):
    """A navigator planning with PLAN, whose model says which items are about ``topic``
    with ``replies``, one per call, each a list of item numbers or None."""
    navigator = Navigator(FakeLLM(), max_load_more=5, topic=topic)
    answers = list(replies)
    navigator.asked = []

    async def ask(prompt, schema=NavigationPlan, system=""):
        if schema is TopicReply:
            navigator.asked.append(prompt)
            answer = answers.pop(0)
            return None if answer is None else TopicReply(about=answer)
        if schema is ItemReview:
            return ItemReview(not_items=[], item_links="")
        return plan or PLAN

    navigator._ask = ask
    if navigator._chooser:
        navigator._chooser._ask = ask
    return navigator


class TestPrompt:
    def test_items_are_numbered_with_headline_and_path(self):
        prompt = topic_prompt(
            "COVID-19",
            [(f"{SITE}/health/1", "Vaccines arrive"), (f"{SITE}/sport/2", "")],
        )

        assert "Topic: COVID-19" in prompt
        assert "1. Vaccines arrive | /health/1" in prompt
        assert "2. (no headline) | /sport/2" in prompt

    def test_numbers_no_item_has_are_left_out(self):
        assert chosen(TopicReply(about=[0, 1, 3, 4, 99]), 3) == {0, 2}

    def test_items_go_in_groups(self):
        items = [(str(n), "") for n in range(BATCH + 1)]

        assert [len(group) for group in batches(items)] == [BATCH, 1]


class TestChoosingItems:
    @pytest.mark.asyncio
    async def test_only_items_about_the_topic_are_kept(self):
        navigator = _navigator([2, 4])

        visit = await navigator.visit(_page(), LIST, same_site, 3)

        assert visit.items == [f"{SITE}/politics/2", f"{SITE}/politics/4"]
        assert visit.batches == [visit.items]
        assert visit.next_page == [f"{SITE}/politics?page=2"]
        assert "1. Story 1 | /politics/1" in navigator.asked[0]

    @pytest.mark.asyncio
    async def test_load_more_is_clicked_until_enough_items_are_about_the_topic(self):
        # Each click adds five stories; one, then two, then one are on the topic.
        navigator = _navigator([1], [1, 2], [1], plan=GOOD)
        page = FakePage(listing(), on_click=loads_five_more(limit=30))

        visit = await navigator.visit(page, LIST, same_site, 4)

        assert visit.items == [f"{SITE}/politics/{n}" for n in (1, 6, 7, 11)]
        assert len(navigator.asked) == 3

    @pytest.mark.asyncio
    async def test_an_item_is_not_asked_about_twice(self):
        navigator = _navigator([1], [])

        await navigator.visit(_page(count=2), LIST, same_site, 3)
        visit = await navigator.visit(_page(first=2, count=2), LIST, same_site, 3)

        # Story 2 was judged off topic on the first page; only story 3 is new.
        assert len(navigator.asked) == 2
        assert "Story 2" not in navigator.asked[1]
        assert visit.items == []

    @pytest.mark.asyncio
    async def test_a_page_with_nothing_on_topic_still_leads_on(self):
        navigator = _navigator([])

        visit = await navigator.visit(_page(), LIST, same_site, 3)

        assert visit.kind == "listing"
        assert visit.items == []
        assert visit.next_page

    @pytest.mark.asyncio
    async def test_items_the_model_could_not_judge_are_left_out_then_asked_again(
        self,
    ):
        navigator = _navigator(None, [1])

        first = await navigator.visit(_page(count=2), LIST, same_site, 3)
        second = await navigator.visit(_page(count=2), LIST, same_site, 3)

        assert first.items == []
        assert second.items == [f"{SITE}/politics/1"]

    @pytest.mark.asyncio
    async def test_without_a_topic_nothing_is_asked(self):
        navigator = _navigator(topic=None)

        visit = await navigator.visit(_page(), LIST, same_site, 3)

        assert len(visit.items) == 5
        assert navigator.asked == []

    @pytest.mark.asyncio
    async def test_the_summary_counts_items_about_the_topic(self):
        navigator = _navigator([1, 2])

        await navigator.visit(_page(), LIST, same_site, 3)

        assert "2 of 5 items judged were about 'COVID-19'" in navigator.summary()


class TestCrawlWithATopic:
    @pytest.mark.asyncio
    async def test_a_start_page_with_no_plan_stops_rather_than_keep_every_topic(self):
        navigator = FakeNavigator(None)
        navigator.topic = "COVID-19"
        runtime = _runtime(navigator)
        followed = []

        async def follow_every_link(url, page):
            followed.append(url)

        runtime._follow_every_link = follow_every_link

        await runtime._navigate(LIST, page=None)

        assert followed == []

    @pytest.mark.asyncio
    async def test_items_kept_by_topic_are_queued_as_items(self):
        runtime = _runtime(FakeNavigator(Visit("listing", [f"{SITE}/politics/2"])))

        await runtime._navigate(LIST, page=None)

        assert runtime.scheduler.added[0][0] == f"{SITE}/politics/2"
