"""A crawl's goal, said in words, read into a topic, dates and pages."""

from datetime import date
from unittest.mock import AsyncMock, patch

import pytest

from onecrawler.crawler.crawl import Crawler
from onecrawler.crawler.navigator.goal import (
    Goal,
    GoalError,
    GoalReply,
    describe,
    read_goal,
)
from onecrawler.crawler.scope import NO_LIMIT
from onecrawler.crawler.scraper.reader import new_result
from onecrawler.settings import LLM, Navigator, Settings

_LLM = LLM("model", base_url="http://llm.test", api_key="k")


def _reply(topic="", start="", end="", first=0, last=0):
    return GoalReply(
        topic=topic, start_date=start, end_date=end, first_page=first, last_page=last
    )


def _asking(*replies):
    return patch(
        "onecrawler.crawler.navigator.goal.ask", AsyncMock(side_effect=list(replies))
    )


class TestNavigatorGoal:
    def test_a_goal_cannot_be_empty(self):
        with pytest.raises(ValueError, match="goal"):
            Navigator(llm=_LLM, goal="  ")

    def test_a_navigator_without_a_goal_is_as_before(self):
        navigator = Navigator(llm=_LLM, pages=(2, 3))

        assert (navigator.goal, navigator.pages, navigator.max_load_more) == (
            None,
            (2, 3),
            20,
        )


class TestReadGoal:
    @pytest.mark.asyncio
    async def test_a_goal_fills_topic_dates_and_pages(self):
        navigator = Navigator(llm=_LLM, goal="COVID-19 news from 2020, pages 5 to 20")
        with (
            _asking(_reply("COVID-19", "2020-01-01", "2020-12-31", 5, 20)),
            patch("onecrawler.crawler.navigator.goal.logger") as logger,
        ):
            read = await read_goal(AsyncMock(), navigator)

        assert read.topic == "COVID-19"
        assert read.dates == (date(2020, 1, 1), date(2020, 12, 31))
        assert read.pages == (5, 20)
        message, _goal, understood = logger.info.call_args.args
        assert "understood as" in message
        assert understood == (
            "topic='COVID-19', dates=2020-01-01 to 2020-12-31, pages=5-20"
        )

    @pytest.mark.asyncio
    async def test_pages_given_exactly_win_over_the_goal(self):
        navigator = Navigator(llm=_LLM, goal="COVID-19 news from 2020", pages=(1, 2))
        with _asking(_reply("COVID-19", "2020-01-01", "2020-12-31", 5, 20)):
            read = await read_goal(AsyncMock(), navigator)

        assert read.pages == (1, 2)

    @pytest.mark.asyncio
    async def test_no_goal_asks_nothing(self):
        navigator = Navigator(llm=_LLM, pages=(1, 2))
        with _asking() as ask:
            assert await read_goal(AsyncMock(), navigator) == Goal(pages=(1, 2))

        ask.assert_not_called()

    @pytest.mark.asyncio
    async def test_today_is_in_the_prompt_for_relative_dates(self):
        navigator = Navigator(llm=_LLM, goal="news from last month")
        with _asking(_reply()) as ask:
            await read_goal(AsyncMock(), navigator, today=date(2026, 12, 6))

        assert "Today is 2026-12-06." in ask.call_args.args[1]
        assert "news from last month" in ask.call_args.args[1]

    @pytest.mark.asyncio
    async def test_a_dict_reply_is_read_too(self):
        navigator = Navigator(llm=_LLM, goal="pages 2 to 3")
        reply = _reply(first=2, last=3).model_dump()
        with _asking(reply):
            assert (await read_goal(AsyncMock(), navigator)).pages == (2, 3)

    @pytest.mark.parametrize(
        "reply",
        [
            _reply(start="2020-12-31", end="2020-01-01"),
            _reply(start="sometime"),
            _reply(first=5),
            _reply(first=9, last=3),
        ],
    )
    @pytest.mark.asyncio
    async def test_a_part_that_does_not_read_is_left_out(self, reply):
        navigator = Navigator(llm=_LLM, goal="something odd")
        with (
            _asking(reply),
            patch("onecrawler.crawler.navigator.goal.logger") as logger,
        ):
            read = await read_goal(AsyncMock(), navigator)

        assert (read.dates, read.pages) == (None, None)
        assert "leaving" in str(logger.warning.call_args).lower()

    @pytest.mark.asyncio
    async def test_asks_again_once_then_gives_up(self):
        navigator = Navigator(llm=_LLM, goal="COVID-19 news")
        with _asking(None, _reply("COVID-19")):
            assert (await read_goal(AsyncMock(), navigator)).topic == "COVID-19"
        with (
            _asking(None, None),
            pytest.raises(GoalError, match="could not read the goal"),
        ):
            await read_goal(AsyncMock(), navigator)

    def test_describe_says_what_is_kept(self):
        goal = Goal(topic="x", dates=(None, date(2020, 12, 31)))

        assert describe(goal) == "topic='x', dates=… to 2020-12-31"
        assert describe(Goal()) == "every item"


class TestCrawlerWithAGoal:
    async def _run(self, navigator, **kwargs):
        crawler = Crawler(Settings())
        crawler._closed = False
        crawler.reader = AsyncMock()
        runtime = AsyncMock()
        runtime.run.return_value = []
        runtime.planned_by = None
        with (
            patch("onecrawler.crawler.crawl.ModelManager"),
            patch("onecrawler.crawler.crawl.BrowserPool") as pool_cls,
            patch(
                "onecrawler.crawler.crawl.CrawlerRuntime", return_value=runtime
            ) as runtime_cls,
        ):
            pool_cls.return_value = AsyncMock()
            await crawler.run("https://example.com/news", navigator=navigator, **kwargs)
        return runtime_cls.call_args.kwargs

    @pytest.mark.asyncio
    async def test_pages_from_the_goal_choose_the_list_pages(self):
        with _asking(_reply(first=3, last=4)):
            kwargs = await self._run(Navigator(llm=_LLM, goal="pages 3 to 4"))

        assert kwargs["listing_pages"] == (3, 4)
        assert kwargs["max_links"] == NO_LIMIT

    @pytest.mark.asyncio
    async def test_the_topic_reaches_the_navigator(self):
        with _asking(_reply(topic="COVID-19")):
            kwargs = await self._run(Navigator(llm=_LLM, goal="COVID-19 news"))

        assert kwargs["navigator"].topic == "COVID-19"
        assert kwargs["content_filter"] is None

    @pytest.mark.asyncio
    async def test_dates_keep_only_pages_published_within_them(self):
        with _asking(_reply(start="2020-01-01", end="2020-12-31")):
            kwargs = await self._run(Navigator(llm=_LLM, goal="news from 2020"))

        keep = kwargs["content_filter"]
        assert keep(new_result("a", date="2020-03-01"))
        assert not keep(new_result("b", date="2021-03-01"))
        assert not keep(new_result("c"))

    @pytest.mark.asyncio
    async def test_dates_join_the_callers_filters(self):
        def only_a(result):
            return result["url"] == "a"

        with _asking(_reply(start="2020-01-01", end="2020-12-31")):
            kwargs = await self._run(
                Navigator(llm=_LLM, goal="news from 2020"), filters=only_a
            )

        keep = kwargs["content_filter"]
        assert keep(new_result("a", date="2020-03-01"))
        assert not keep(new_result("b", date="2020-03-01"))
        assert not keep(new_result("a", date="2021-03-01"))

    @pytest.mark.asyncio
    async def test_without_a_goal_nothing_changes(self):
        def only_a(result):
            return result["url"] == "a"

        with _asking() as ask:
            kwargs = await self._run(Navigator(llm=_LLM, pages=(2, 3)), filters=only_a)

        ask.assert_not_called()
        assert kwargs["content_filter"] is only_a
        assert kwargs["listing_pages"] == (2, 3)

    @pytest.mark.asyncio
    async def test_a_goal_that_cannot_be_read_stops_before_any_page_loads(self):
        crawler = Crawler(Settings())
        crawler._closed = False
        with (
            _asking(None, None),
            patch("onecrawler.crawler.crawl.ModelManager"),
            patch("onecrawler.crawler.crawl.BrowserPool") as pool_cls,
            pytest.raises(GoalError),
        ):
            await crawler.run(
                "https://example.com", navigator=Navigator(llm=_LLM, goal="x")
            )

        pool_cls.assert_not_called()
