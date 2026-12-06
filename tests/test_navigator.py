"""AI navigation: reading a plan's links, checking it by its effect, clicking "load
more", and the crawl keeping items and following listings by it."""

import asyncio
import types

import pytest
from playwright.async_api import TimeoutError as PlaywrightTimeoutError

from onecrawler.crawler.crawl import CrawlerRuntime
from onecrawler.crawler.navigator import (
    NavigationPlan,
    Navigator,
    Visit,
    page_url,
    url_shape,
)
from onecrawler.crawler.navigator import load_more as load_more_module
from onecrawler.crawler.navigator.dom import (
    find,
    link_urls,
    parse,
    place_of,
    skeleton,
)
from onecrawler.crawler.navigator.load_more import load_more
from onecrawler.crawler.navigator.plan import ItemReview, problems, read_links

SITE = "https://news.test"
LIST = f"{SITE}/politics"


def same_site(url: str) -> bool:
    return url.startswith(SITE)


def listing(first: int = 1, count: int = 5, more: bool = True) -> str:
    cards = "".join(
        f'<li class="card big"><a href="/politics/{n}">Story {n}</a></li>'
        for n in range(first, first + count)
    )
    button = '<button class="btn more">More</button>' if more else ""
    return (
        "<html><head><script>x()</script></head><body>"
        '<header><a href="/">Home</a></header>'
        f'<main><ul class="stories">{cards}</ul>{button}'
        '<nav class="pager"><a class="next" href="/politics?page=2">2</a></nav></main>'
        '<aside><a href="/sports/9">Elsewhere</a></aside>'
        '<a href="https://ads.test/x">Ad</a></body></html>'
    )


GOOD = NavigationPlan(
    page_kind="listing",
    item_links="//ul[contains(@class, 'stories')]//a",
    next_page="//a[@class='next']",
    load_more="//button[contains(@class, 'more')]",
    listing_links="",
)


class TestReadingThePage:
    def test_the_skeleton_drops_code_and_chrome_but_keeps_the_pager(self):
        result = skeleton(listing(), budget=10_000)

        assert "x()" not in result
        assert "Home" not in result
        assert 'class="next"' in result
        assert 'href="/politics/1"' in result

    def test_long_runs_of_like_items_are_summed_up(self):
        menu = "".join(
            f'<li class="menu-item menu-item-{n}"><a href="/c/{n}">C{n}</a></li>'
            for n in range(30)
        )

        result = skeleton(f"<html><body><ul>{menu}</ul></body></html>", 10_000)

        assert result.count("<li") == 4
        assert "[26 more like this]" in result

    def test_a_long_page_shows_its_main_content_first(self):
        # Unlike neighbours, so not summed up: a link, then a label, by turns.
        menu = "".join(
            f'<a href="/c/{n}">Section {n}</a><span>Label {n}</span>'
            for n in range(200)
        )
        main = listing().split("<body>")[1].split("</body>")[0]
        html = f"<html><body><nav>{menu}</nav>{main}</body></html>"

        result = skeleton(html, 2_000)

        assert result.startswith("<main")
        assert 'class="next"' in result

    def test_without_a_next_page_from_the_model_rel_next_is_used(self):
        html = listing().replace(
            "<head>", f'<head><link rel="next" href="{SITE}/politics/page/2">'
        )
        plan = GOOD.model_copy(update={"next_page": ""})

        found = read_links(plan, html, LIST, same_site)

        assert found.next_page == [f"{SITE}/politics/page/2"]

    def test_links_come_from_links_cards_or_hrefs(self):
        tree = parse(
            '<div class="card"><a href="/a">A</a></div>'
            '<a href="/b"><div class="card">B</div></a>'
            '<a href="#top">Top</a><a href="javascript:void(0)">JS</a>'
        )

        found = find(tree, "//div[@class='card']") + find(tree, "//a/@href")

        assert link_urls(found, SITE) == [f"{SITE}/a", f"{SITE}/b"]

    def test_a_link_is_placed_under_its_list_heading_not_an_earlier_item(self):
        page = parse(
            "<main><h1>Latest</h1><ul>"
            '<li><h3><a href="/a">A</a></h3></li><li><h3><a href="/b">B</a></h3></li>'
            "</ul></main>"
            '<aside><div class="box"><h2>Most popular</h2>'
            '<ul><li><h3></h3><a href="/c">C</a></li></ul></div>'
            '<div><div class="title"><h2>Read next</h2></div>'
            '<ul><li><a href="/d">D</a></li></ul></div></aside>'
        )

        places = [place_of(a) for a in page.iter("a")]

        assert places == [
            "main > Latest",
            "main > Latest",
            "aside > Most popular",
            "aside > Read next",
        ]

    def test_a_path_that_matches_nothing_is_not_guessed_at(self):
        """It goes back to the model to fix instead."""
        tree = parse(
            '<div class="post"><h3 class="entry-title"><a href="/a">A</a></h3></div>'
        )

        found = find(
            tree,
            "//div[contains(@class, 'made-up')]/h3[contains(@class, 'entry-title')]/a",
        )

        assert found == []

    def test_a_class_written_as_the_whole_class_list_still_matches(self):
        tree = parse(listing())

        assert len(find(tree, "//li[@class='card']")) == 5

    def test_a_class_matches_whole_class_names_before_parts_of_them(self):
        tree = parse(
            '<span class="pagetop"><a href="/menu">Menu</a></span>'
            '<span class="age"><a href="/a">A</a></span>'
            '<span class="product_pod"><a href="/p">P</a></span>'
        )

        whole = find(tree, "//span[contains(@class, 'age')]/a")
        part = find(tree, "//span[contains(@class, 'product')]/a")

        assert link_urls(whole, SITE) == [f"{SITE}/a"]
        assert link_urls(part, SITE) == [f"{SITE}/p"]

    def test_a_plan_reads_only_same_site_links_and_keeps_roles_apart(self):
        found = read_links(GOOD, listing(), LIST, same_site)

        assert found.items == [f"{SITE}/politics/{n}" for n in range(1, 6)]
        assert found.next_page == [f"{SITE}/politics?page=2"]
        assert found.has_load_more is True

    def test_problems_name_the_part_that_found_nothing(self):
        plan = GOOD.model_copy(update={"item_links": "//ol//a", "listing_links": "//x"})

        issues = problems(plan, read_links(plan, listing(), LIST, same_site))

        assert [issue.split()[0] for issue in issues] == ["item_links", "listing_links"]

    def test_pages_of_one_list_share_a_shape(self):
        assert url_shape(LIST) == url_shape(f"{SITE}/sports?page=3") == "/w"
        assert url_shape(f"{SITE}/politics/bnp/419608") == "/w/w/n"


class FakeLocator:
    def __init__(self, page, xpath):
        self.page, self.xpath = page, xpath

    async def count(self):
        return len(parse(self.page.html).xpath(self.xpath))

    @property
    def last(self):
        return self

    async def scroll_into_view_if_needed(self, timeout=None):
        pass

    async def click(self, timeout=None):
        self.page.clicks += 1
        self.page.on_click(self.page)


class FakePage:
    """A browser page whose clicks run ``on_click`` on it."""

    def __init__(self, html, url=LIST, on_click=lambda page: None):
        self.html, self.url, self.on_click, self.clicks = html, url, on_click, 0
        self.served = html
        self.visited = []

    async def content(self):
        return self.html

    def locator(self, selector):
        return FakeLocator(self, selector.removeprefix("xpath="))

    async def wait_for_load_state(self, *args, **kwargs):
        pass

    async def goto(self, url):
        # A fresh load: what clicks added is gone.
        self.visited.append(url)
        self.url, self.html = url, self.served


def loads_five_more(limit: int = 15):
    def on_click(page):
        shown = page.html.count('class="card big"')
        if shown < limit:
            page.html = listing(count=shown + 5, more=shown + 5 < limit)

    return on_click


@pytest.fixture(autouse=True)
def no_settling(monkeypatch):
    monkeypatch.setattr(load_more_module, "SETTLE_SECONDS", 0)


def _items(html):
    return read_links(GOOD, html, LIST, same_site).items


class TestLoadMore:
    async def test_clicks_until_a_click_adds_nothing(self):
        page = FakePage(listing(), on_click=loads_five_more())

        result = await load_more(page, LIST, GOOD.load_more, _items, 10, wanted=100)

        assert len(result.items) == 15
        assert result.clicks == 2  # the button is gone after the third batch

    async def test_stops_once_enough_items_are_on_the_page(self):
        page = FakePage(listing(), on_click=loads_five_more(limit=50))

        result = await load_more(page, LIST, GOOD.load_more, _items, 10, wanted=8)

        assert (len(result.items), result.clicks) == (10, 1)

    async def test_a_click_that_leaves_the_page_is_undone(self):
        def navigate(page):
            page.url = f"{SITE}/politics?page=2"

        page = FakePage(listing(), on_click=navigate)

        result = await load_more(page, LIST, GOOD.load_more, _items, 10, wanted=100)

        assert result.left_page == f"{SITE}/politics?page=2"
        assert page.visited == [LIST]


def _with_menu(html: str) -> str:
    return html.replace("<body>", '<body><nav><a href="/sport">Sport</a></nav>', 1)


class FakeLLM:
    async def close(self):
        pass


ALL_ITEMS = ItemReview(not_items=[], item_links="")


def _navigator(*plans, reviews=()) -> Navigator:
    """A navigator whose model answers with ``plans``, and reviews their items with
    ``reviews``, then finds every item fine.

    ``calls`` counts plans only.
    """
    navigator = Navigator(FakeLLM(), max_load_more=5)
    replies, looks = list(plans), list(reviews)
    navigator.reviewed = []

    async def ask(prompt, schema=NavigationPlan):
        if schema is ItemReview:
            navigator.reviewed.append(prompt)
            return looks.pop(0) if looks else ALL_ITEMS
        navigator.calls += 1
        return replies.pop(0)

    navigator._ask = ask
    return navigator


class TestNavigator:
    async def test_one_plan_serves_every_page_of_its_shape(self):
        navigator = _navigator(GOOD)

        first = await navigator.visit(
            FakePage(listing(), on_click=loads_five_more()), LIST, same_site, 3
        )
        second = await navigator.visit(
            FakePage(listing(first=20), url=f"{SITE}/sports"),
            f"{SITE}/sports",
            same_site,
            3,
        )

        assert first.kind == second.kind == "listing"
        assert second.items[0] == f"{SITE}/politics/20"
        assert navigator.calls == 1

    async def test_the_learning_click_must_load_items(self):
        """A "load more" that adds nothing is dropped after one correction."""
        navigator = _navigator(GOOD, GOOD)

        visit = await navigator.visit(FakePage(listing()), LIST, same_site, 100)

        assert navigator.calls == 2
        assert navigator._plans[("news.test", "/w")].load_more == ""
        assert len(visit.items) == 5

    async def test_a_load_more_that_opens_the_next_page_becomes_next_page(self):
        plan = GOOD.model_copy(
            update={"next_page": "", "load_more": "//a[@class='next']"}
        )

        def navigate(page):
            page.url = f"{SITE}/politics?page=2"

        navigator = _navigator(plan, plan)
        visit = await navigator.visit(
            FakePage(listing(), on_click=navigate), LIST, same_site, 100
        )

        assert visit.pages == [f"{SITE}/politics?page=2"]

    async def test_links_are_read_where_a_redirect_landed(self):
        """Relative links on a page redirected from www.

        resolve on the host it landed on, and clicking "load more" there does not count
        as leaving it.
        """
        navigator = _navigator(GOOD)
        page = FakePage(listing(), on_click=loads_five_more())

        visit = await navigator.visit(
            page, "https://www.news.test/politics", same_site, 100
        )

        assert visit.items[0] == f"{SITE}/politics/1"
        assert len(visit.items) == 15
        assert navigator.calls == 1

    async def test_a_page_the_plan_does_not_fit_gets_its_own_plan(self):
        other = NavigationPlan(
            page_kind="other",
            item_links="",
            next_page="",
            load_more="",
            listing_links="",
        )
        navigator = _navigator(GOOD, other)
        await navigator.visit(
            FakePage(listing(), on_click=loads_five_more()), LIST, same_site, 3
        )

        about = FakePage("<html><body><p>About us</p></body></html>", f"{SITE}/about")

        visit = await navigator.visit(about, f"{SITE}/about", same_site, 3)

        assert visit == Visit("other")
        assert navigator.calls == 2

    async def test_items_that_never_check_out_leave_no_plan(self):
        broken = GOOD.model_copy(update={"item_links": "//ol//a"})
        navigator = _navigator(broken, broken)

        visit = await navigator.visit(FakePage(listing()), LIST, same_site, 3)

        assert visit is None
        assert navigator._failed["news.test"] == 1

    async def test_a_model_that_cannot_be_reached_is_asked_again(self):
        navigator = _navigator(None, GOOD)

        first = await navigator.visit(FakePage(listing()), LIST, same_site, 3)
        second = await navigator.visit(
            FakePage(listing(), on_click=loads_five_more()), LIST, same_site, 3
        )

        assert first is None
        assert second.kind == "listing"
        assert navigator.calls == 2

    async def test_the_model_sees_the_item_links_it_found_with_their_text(self):
        navigator = _navigator(GOOD)

        await navigator.visit(
            FakePage(listing(), on_click=loads_five_more()), LIST, same_site, 3
        )

        (prompt,) = navigator.reviewed
        assert f"1. Story 1 | {SITE}/politics/1 | in: main" in prompt

    async def test_a_corrected_xpath_from_the_review_is_used(self):
        menu_class = GOOD.model_copy(
            update={"item_links": "//a", "next_page": "", "load_more": ""}
        )
        review = ItemReview(
            not_items=[1], item_links="//ul[contains(@class, 'stories')]//a"
        )
        navigator = _navigator(menu_class, reviews=[review])
        visit = await navigator.visit(
            FakePage(_with_menu(listing())), LIST, same_site, 3
        )

        assert f"{SITE}/sport" not in visit.items
        assert navigator._plans[("news.test", "/w")].item_links == review.item_links

    async def test_a_corrected_xpath_missing_what_load_more_adds_is_not_used(self):
        """The corrected path misses the list that "load more" adds, so the first path,
        less the links the review named, is kept."""

        def adds_a_second_list(page):
            if "later" not in page.html:
                later = "".join(
                    f'<li><a href="/politics/{n}">Story {n}</a></li>'
                    for n in range(6, 11)
                )
                page.html = page.html.replace(
                    "</ul>", f'</ul><ul class="later">{later}</ul>', 1
                )

        plan = GOOD.model_copy(
            update={"item_links": "//ul//a | //body/nav//a", "next_page": ""}
        )
        review = ItemReview(
            not_items=[1], item_links="//ul[contains(@class, 'stories')]//a"
        )
        navigator = _navigator(plan, reviews=[review])

        visit = await navigator.visit(
            FakePage(_with_menu(listing()), on_click=adds_a_second_list),
            LIST,
            same_site,
            10,
        )

        assert navigator._plans[("news.test", "/w")].item_links == plan.item_links
        assert visit.items == [f"{SITE}/politics/{n}" for n in range(1, 11)]

    async def test_links_the_review_names_are_left_out_on_every_page(self):
        menu_class = GOOD.model_copy(
            update={"item_links": "//a[not(@class)]", "next_page": "", "load_more": ""}
        )
        navigator = _navigator(
            menu_class, reviews=[ItemReview(not_items=[1], item_links="")]
        )

        first = await navigator.visit(
            FakePage(_with_menu(listing())), LIST, same_site, 3
        )
        second = await navigator.visit(
            FakePage(_with_menu(listing(first=20)), url=f"{SITE}/sports"),
            f"{SITE}/sports",
            same_site,
            3,
        )

        assert f"{SITE}/sport" not in first.items + second.items
        assert f"{SITE}/politics/1" in first.items

    async def test_a_failed_model_call_is_tried_once_more(self, monkeypatch):
        from onecrawler.crawler.navigator import navigator as navigator_module

        replies = [None, GOOD]

        async def ask(llm, prompt, schema, system):
            return replies.pop(0)

        monkeypatch.setattr(navigator_module, "ask", ask)
        navigator = Navigator(FakeLLM())

        assert await navigator._ask("plan this") == GOOD
        assert navigator.calls == 2

    async def test_model_calls_are_made_one_at_a_time(self, monkeypatch):
        from onecrawler.crawler.navigator import navigator as navigator_module

        running, most = 0, 0

        async def ask(llm, prompt, schema, system):
            nonlocal running, most
            running += 1
            most = max(most, running)
            await asyncio.sleep(0.01)
            running -= 1
            return GOOD

        monkeypatch.setattr(navigator_module, "ask", ask)
        navigator = Navigator(FakeLLM())

        await asyncio.gather(*(navigator._ask(f"page {n}") for n in range(3)))

        assert most == 1

    async def test_a_content_page_is_kept_as_it_is(self):
        article = NavigationPlan(
            page_kind="content",
            item_links="",
            next_page="",
            load_more="",
            listing_links="",
        )
        navigator = _navigator(article)

        visit = await navigator.visit(FakePage(listing()), LIST, same_site, 3)

        assert visit == Visit("content")


class FakeNavigator:
    topic = None

    def __init__(self, visit):
        self.result, self.seen = visit, []

    async def visit(self, page, url, same_site, wanted, max_clicks=None, stop=None):
        self.seen.append((url, max_clicks))
        result = self.result
        return result(url) if callable(result) else result


def _runtime(navigator, include=None, listing_pages=None) -> CrawlerRuntime:
    runtime = CrawlerRuntime.__new__(CrawlerRuntime)
    runtime.navigator = navigator
    runtime._roles = {}
    runtime.listing_pages = listing_pages
    runtime._page_numbers = {}
    runtime.stop_event = asyncio.Event()
    runtime.include_urls = include
    runtime.exclude_urls = None
    runtime.base_prefix = SITE
    runtime._link_allowed_cache = {}
    runtime.max_links = 10
    runtime.results = []
    runtime.human = False
    runtime.spider = types.SimpleNamespace(same_origin=same_site)
    runtime.scheduler = types.SimpleNamespace(added=[])

    async def add(url, priority=False):
        runtime.scheduler.added.append((url, priority))

    runtime.scheduler.add = add
    runtime.kept = []

    async def keep(url, page):
        runtime.kept.append(url)

    runtime._extract_and_store = keep
    return runtime


class TestCrawlingByThePlan:
    async def test_items_are_kept_first_and_listings_followed(self):
        visit = Visit("listing", [f"{SITE}/politics/1"], [f"{SITE}/politics?page=2"])
        runtime = _runtime(FakeNavigator(visit))

        await runtime._navigate(LIST, page=None)

        assert runtime.scheduler.added == [
            (f"{SITE}/politics/1", True),
            (f"{SITE}/politics?page=2", False),
        ]
        assert runtime.kept == []

    async def test_an_item_is_kept_without_asking_the_model(self):
        navigator = FakeNavigator(None)
        runtime = _runtime(navigator)
        runtime._roles[f"{SITE}/politics/1"] = "item"

        await runtime._navigate(f"{SITE}/politics/1", page=None)

        assert runtime.kept == [f"{SITE}/politics/1"]
        assert navigator.seen == []

    async def test_include_filters_items_but_not_the_listings_leading_to_them(self):
        visit = Visit(
            "listing",
            [f"{SITE}/politics/1", f"{SITE}/sports/2"],
            [f"{SITE}/archive?page=2"],
        )
        runtime = _runtime(FakeNavigator(visit), include=["/politics/*"])

        await runtime._navigate(LIST, page=None)

        assert [url for url, _ in runtime.scheduler.added] == [
            f"{SITE}/politics/1",
            f"{SITE}/archive?page=2",
        ]

    async def test_a_start_page_with_no_plan_falls_back_to_every_link(self):
        runtime = _runtime(FakeNavigator(None))
        followed = []

        async def follow_every_link(url, page):
            followed.append(url)

        runtime._follow_every_link = follow_every_link

        await runtime._navigate(LIST, page=None)

        assert followed == [LIST]
        assert runtime.navigator is None

    async def test_with_a_page_range_no_plan_stops_the_crawl(self):
        runtime = _runtime(FakeNavigator(None), listing_pages=(245, 250))
        followed = []

        async def follow_every_link(url, page):
            followed.append(url)

        runtime._follow_every_link = follow_every_link

        await runtime._navigate(LIST, page=None)

        assert followed == runtime.scheduler.added == []

    async def test_a_listed_page_that_is_neither_is_skipped(self):
        runtime = _runtime(FakeNavigator(Visit("other")))
        runtime._roles[f"{SITE}/login"] = "listing"

        await runtime._navigate(f"{SITE}/login", page=None)

        assert runtime.kept == runtime.scheduler.added == []
        assert runtime.navigator is not None


def _page(n: int) -> str:
    return LIST if n == 1 else f"{LIST}?page={n}"


def _numbered_listing(url: str) -> Visit:
    """A list with a next-page link and no "load more": two stories a page."""
    n = 1 if url == LIST else int(url.rsplit("=", 1)[1])
    stories = [f"{SITE}/politics/{n}{i}" for i in (1, 2)]
    return Visit(
        "listing",
        stories,
        [_page(n + 1), f"{SITE}/politics/bnp"],
        [_page(n + 1)],
        [stories],
    )


class TestPageRange:
    async def _crawl(self, runtime):
        """Visits listings in the order scheduled, as the crawl would."""
        await runtime._navigate(LIST, page=None)
        done = {LIST}
        while True:
            todo = [
                url
                for url, _ in runtime.scheduler.added
                if runtime._roles[url] == "listing" and url not in done
            ]
            if not todo:
                return [url for url, _ in runtime.scheduler.added if url not in done]
            done.add(todo[0])
            await runtime._navigate(todo[0], page=None)

    async def test_keeps_only_the_items_on_the_pages_asked_for(self):
        runtime = _runtime(FakeNavigator(_numbered_listing), listing_pages=(3, 4))

        await self._crawl(runtime)

        items = [u for u, _ in runtime.scheduler.added if runtime._roles[u] == "item"]
        assert items == [f"{SITE}/politics/{n}{i}" for n in (3, 4) for i in (1, 2)]

    async def test_goes_straight_to_the_first_page_and_on_to_the_last(self):
        """Page 2's URL shows where the number goes, so pages 2 to 9 are skipped; sub-
        sections are other lists and are not followed."""
        navigator = FakeNavigator(_numbered_listing)
        runtime = _runtime(navigator, listing_pages=(10, 12))

        await self._crawl(runtime)

        assert [url for url, _ in navigator.seen] == [_page(n) for n in (1, 10, 11, 12)]

    async def test_says_so_when_the_list_has_no_way_to_the_pages_asked_for(
        self, caplog
    ):
        visit = Visit(
            "listing", [f"{SITE}/politics/1"], batches=[[f"{SITE}/politics/1"]]
        )
        runtime = _runtime(FakeNavigator(visit), listing_pages=(2, 3))

        await runtime._navigate(LIST, page=None)

        assert runtime.scheduler.added == []
        assert "no next page" in caplog.text
        assert "pages 2 to 3 cannot all be reached" in caplog.text

    async def test_walks_to_the_first_page_when_urls_have_no_number(self):
        def listing_with_tokens(url):
            n = {LIST: 1, f"{LIST}?after=b": 2, f"{LIST}?after=c": 3}[url]
            following = f"{LIST}?after={'bcd'[n - 1]}"
            stories = [f"{SITE}/politics/{n}"]
            return Visit("listing", stories, [following], [following], [stories])

        navigator = FakeNavigator(listing_with_tokens)
        runtime = _runtime(navigator, listing_pages=(3, 3))

        await self._crawl(runtime)

        assert len(navigator.seen) == 3
        assert [u for u, _ in runtime.scheduler.added if "after" not in u] == [
            f"{SITE}/politics/3"
        ]

    async def test_each_load_more_click_is_a_page(self):
        batches = [[f"{SITE}/politics/{n}"] for n in range(1, 6)]
        visit = Visit(
            "listing", [link for batch in batches for link in batch], [], [], batches
        )
        navigator = FakeNavigator(visit)
        runtime = _runtime(navigator, listing_pages=(2, 3))

        await runtime._navigate(LIST, page=None)

        assert runtime.scheduler.added == [
            (f"{SITE}/politics/2", True),
            (f"{SITE}/politics/3", True),
        ]
        assert navigator.seen == [(LIST, 2)]  # clicked through to page 3 only


class TestPageUrls:
    @pytest.mark.parametrize(
        "current, following, number, expected",
        [
            (f"{SITE}/news", f"{SITE}/news/page/2", 1, f"{SITE}/news/page/245"),
            (f"{SITE}/news/", f"{SITE}/news/page/2/", 1, f"{SITE}/news/page/245/"),
            (f"{SITE}/news/page/7", f"{SITE}/news/page/8", 7, f"{SITE}/news/page/245"),
            (f"{SITE}/news", f"{SITE}/news?page=2", 1, f"{SITE}/news?page=245"),
            (f"{SITE}/news", f"{SITE}/news?after=t3_x", 1, None),
            (f"{SITE}/2024/news", f"{SITE}/2024/news/419608", 1, None),
        ],
    )
    def test_page_numbers_in_urls_are_found(self, current, following, number, expected):
        assert page_url(current, following, number, 245) == expected


class TestLoadMoreBatches:
    async def test_batches_split_the_items_by_click(self):
        page = FakePage(listing(), on_click=loads_five_more())

        result = await load_more(page, LIST, GOOD.load_more, _items, 10, wanted=100)

        assert [len(batch) for batch in result.batches] == [5, 5, 5]

    async def test_checking_a_new_plan_does_not_count_its_click_as_page_one(self):
        """The check clicks "load more" once; the page is loaded again after, so page 1
        is what the site serves, not pages 1 and 2."""
        navigator = _navigator(GOOD)

        visit = await navigator.visit(
            FakePage(listing(), on_click=loads_five_more()), LIST, same_site, 100
        )

        assert [len(batch) for batch in visit.batches] == [5, 5, 5]
        assert visit.batches[0][0] == f"{SITE}/politics/1"


class FlakyPage:
    """A page whose first ``failures`` loads time out."""

    def __init__(self, failures):
        self.failures, self.timeouts, self.closed = failures, [], False

    async def close(self):
        self.closed = True

    async def goto(self, url, wait_until=None, timeout=None):
        self.timeouts.append(timeout)
        if len(self.timeouts) <= self.failures:
            raise PlaywrightTimeoutError(f"Timeout {timeout}ms exceeded.")


class TestPageLoads:
    def _runtime(self, attempts):
        runtime = _runtime(FakeNavigator(None))
        runtime.wait_until, runtime.timeout, runtime.settle = "load", 30000, 0
        runtime.attempts = attempts
        runtime.pool = None
        return runtime

    async def test_a_page_that_times_out_is_tried_again_with_twice_the_time(self):
        page = FlakyPage(failures=1)

        assert await self._runtime(attempts=2)._load(LIST, page) is page
        assert page.timeouts == [30000, 60000]

    async def test_a_page_is_given_up_after_attempts_loads(self):
        page = FlakyPage(failures=5)

        assert isinstance(
            await self._runtime(attempts=2)._load(LIST, page), PlaywrightTimeoutError
        )
        assert page.timeouts == [30000, 60000]

    async def test_with_several_proxies_a_retry_goes_through_the_next_one(self):
        dead, live = FlakyPage(failures=5), FlakyPage(failures=0)
        browser = ProxyBrowser([live])
        runtime = self._runtime(attempts=2)
        runtime.pool = types.SimpleNamespace(browser=browser)

        loaded = await runtime._load(LIST, dead)

        assert loaded is live
        assert browser.reports == [(dead, False), (live, True)]

    async def test_a_retry_page_that_also_fails_is_closed(self):
        first, second = FlakyPage(failures=5), FlakyPage(failures=5)
        runtime = self._runtime(attempts=2)
        runtime.pool = types.SimpleNamespace(browser=ProxyBrowser([second]))

        assert isinstance(await runtime._load(LIST, first), PlaywrightTimeoutError)
        assert second.closed and not first.closed


class ProxyBrowser:
    """A browser whose pages go through the next of several proxies."""

    rotates_proxies = True

    def __init__(self, pages):
        self.pages, self.reports = list(pages), []

    async def new_page(self):
        return self.pages.pop(0)

    def report(self, page, loaded):
        self.reports.append((page, loaded))


class TestHumanBehaviourWithAPageRange:
    @pytest.fixture(autouse=True)
    def _scrolled(self, monkeypatch):
        self.scrolled = []

        async def scroll(page):
            self.scrolled.append(page)

        monkeypatch.setattr("onecrawler.crawler.crawl.act_human_before_parse", scroll)

    def _runtime(self, visit):
        runtime = _runtime(FakeNavigator(visit), listing_pages=(1, 1))
        runtime.human = True
        runtime.scrolled = self.scrolled
        return runtime

    async def test_a_listing_is_not_scrolled_so_page_one_stays_one_page(self):
        runtime = self._runtime(Visit("listing", [f"{SITE}/politics/1"]))

        await runtime._navigate(LIST, page="listing")

        assert runtime.scrolled == []

    async def test_an_item_is_still_scrolled(self):
        runtime = self._runtime(None)
        runtime._roles[f"{SITE}/politics/1"] = "item"

        await runtime._navigate(f"{SITE}/politics/1", page="item")

        assert runtime.scrolled == ["item"]
