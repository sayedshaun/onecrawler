"""Learned extraction rules: reading the schema, running rules leniently, checking them,
and extracting a site with the model only where the rules fail."""

import logging
from typing import List, Optional

import httpx
import pytest
from pydantic import BaseModel

from onecrawler.crawler.scraper.genai.calls import LLMConfigurationError
from onecrawler.crawler.scraper.genai.executor import LLMStrategy
from onecrawler.crawler.scraper.genai.rules import (
    RuleExtractor,
    RuleLearner,
    UnsupportedSchema,
    plan,
)
from onecrawler.crawler.scraper.genai.rules.check import (
    disagreements,
    structural_problems,
)
from onecrawler.crawler.scraper.genai.rules.rules import (
    FieldRule,
    Layout,
    ListRule,
    PageRules,
    apply,
)
from onecrawler.crawler.scraper.genai.rules.schema import build
from onecrawler.crawler.scraper.genai.rules.skeleton import skeleton

URL = "https://news.test/national"


class Story(BaseModel):
    title: str
    link: str
    price: Optional[float] = None


class Listing(BaseModel):
    heading: Optional[str] = None
    stories: List[Story]


def _page(*titles: str) -> str:
    """A listing with a menu, a featured card, and a list repeating that card."""
    items = "".join(
        f'<li class="item"><div class="row"><div class="body"><h3>'
        f'<a href="/national/{i}">{t}</a></h3></div></div>'
        f'<span class="meta price">£{i}.50</span></li>'
        for i, t in enumerate(titles, start=2)
    )
    return (
        "<html><head><title>x</title><script>var a = 1;</script></head><body>"
        '<nav><a href="/menu-1">Menu</a><a href="/menu-2">Menu</a></nav>'
        "<main><h2 class='section'>National</h2>"
        '<div class="card lead"><h1><a href="/national/1" '
        'title="The full lead title">The full lead…</a></h1></div>'
        f'<ul class="list">{items}</ul></main>'
        "<footer><a href='/about'>About</a></footer></body></html>"
    )


PAGE = _page("Second story", "Third story")


def _rules(
    title="./h3/a/text()", link="./h3/a/@href", heading="//h2/text()"
) -> PageRules:
    return PageRules(
        fields=[FieldRule(name="heading", xpath=heading, regex=None)],
        lists=[
            ListRule(
                name="stories",
                layouts=[
                    Layout(
                        description="lead",
                        item_xpath="//div[contains(@class, 'lead')]",
                        fields=[
                            FieldRule(name="title", xpath=".//a/@title", regex=None),
                            FieldRule(name="link", xpath=".//a/@href", regex=None),
                            FieldRule(name="price", xpath="", regex=None),
                        ],
                    ),
                    Layout(
                        description="list",
                        item_xpath="//li[contains(@class, 'item')]",
                        fields=[
                            FieldRule(name="title", xpath=title, regex=None),
                            FieldRule(name="link", xpath=link, regex=None),
                            FieldRule(
                                name="price",
                                xpath=".//span[contains(@class, 'price')]/text()",
                                regex=None,
                            ),
                        ],
                    ),
                ],
            )
        ],
    )


def _extract(rules: PageRules, html: str = PAGE) -> Listing:
    schema_plan = plan(Listing)
    applied = apply(rules, schema_plan, html, URL)
    result, _ = build(Listing, schema_plan, applied.fields, applied.lists)
    return result


class TestSchema:
    def test_a_listing_splits_into_page_fields_and_a_list(self):
        schema_plan = plan(Listing)

        assert [f.name for f in schema_plan.fields] == ["heading"]
        assert schema_plan.fields[0].required is False
        assert [f.name for f in schema_plan.lists[0].fields] == [
            "title",
            "link",
            "price",
        ]

    def test_a_list_of_strings_is_one_field_with_many_values(self):
        class Article(BaseModel):
            tags: List[str]

        assert plan(Article).fields[0].many is True

    def test_nesting_rules_cannot_fill_is_refused(self):
        class Author(BaseModel):
            name: str

        class Article(BaseModel):
            author: Author

        with pytest.raises(UnsupportedSchema, match="Article.author"):
            plan(Article)

    def test_an_optional_field_without_a_default_may_go_unread(self):
        """Optional[str] with no default is still a required field in pydantic."""

        class Item(BaseModel):
            title: str
            summary: Optional[str]

        class Page(BaseModel):
            items: List[Item]

        result, dropped = build(
            Page, plan(Page), {}, {"items": [{"title": ["Only a title"]}]}
        )

        assert dropped == 0
        assert result.items == [Item(title="Only a title", summary=None)]

    def test_numbers_are_found_in_any_script(self):
        class Price(BaseModel):
            amount: float
            count: int

        schema_plan = plan(Price)
        result, _ = build(
            Price, schema_plan, {"amount": ["£1,204.50"], "count": ["১২ জন"]}, {}
        )

        assert result == Price(amount=1204.5, count=12)


class TestRunningRules:
    def test_rules_read_every_layout_in_page_order(self):
        result = _extract(_rules())

        assert result.heading == "National"
        assert [s.title for s in result.stories] == [
            "The full lead title",
            "Second story",
            "Third story",
        ]
        assert result.stories[1].link == "https://news.test/national/2"
        assert result.stories[1].price == 2.5

    def test_a_rule_that_stops_at_an_element_reads_its_text_or_link(self):
        """Small models often leave off /text() or /@href."""
        result = _extract(_rules(title="./h3", link="./h3/a"))

        assert result.stories[1].title == "Second story"
        assert result.stories[1].link == "https://news.test/national/2"

    def test_a_path_at_the_wrong_depth_is_found_further_down(self):
        result = _extract(_rules(title="./div[contains(@class, 'body')]/h3/a/text()"))

        assert result.stories[1].title == "Second story"

    def test_a_class_written_as_the_whole_class_list_matches_one_class(self):
        rules = _rules(title=".//div[@class='body']/h3/a/text()")
        rules.lists[0].layouts[1].item_xpath = '//li[@class="item"]'
        rules.lists[0].layouts[0].item_xpath = "//div[@class='lead']"

        result = _extract(rules)

        assert [s.title for s in result.stories] == [
            "The full lead title",
            "Second story",
            "Third story",
        ]

    def test_a_wrapper_matched_with_its_items_is_not_an_item(self):
        rules = _rules()
        rules.lists[0].layouts[
            1
        ].item_xpath = "//ul[contains(@class, 'list')] | //li[contains(@class, 'item')]"

        assert len(_extract(rules).stories) == 3

    def test_a_single_value_reads_its_first_match_whole(self):
        """A story's image and title often link it twice; a field holds one value."""
        html = PAGE.replace(
            '<li class="item"><div class="row">',
            '<li class="item"><a href="/national/2"><img></a><div class="row">',
            1,
        ).replace(
            '<a href="/national/2">Second story',
            '<a href="/national/2">Second <b>story</b>',
        )

        result = _extract(_rules(title=".//h3//text()", link=".//a/@href"), html)

        assert result.stories[1].title == "Second story"
        assert result.stories[1].link == "https://news.test/national/2"

    def test_an_absolute_path_inside_an_item_stays_inside_it(self):
        result = _extract(_rules(title="//h3/a/text()"))

        assert [s.title for s in result.stories[1:]] == ["Second story", "Third story"]

    def test_a_regex_keeps_its_group(self):
        rules = _rules()
        rules.fields[0] = FieldRule(
            name="heading", xpath="//h2/@class", regex=r"(sect)ion"
        )

        assert _extract(rules).heading == "sect"

    def test_an_item_two_layouts_match_is_read_once(self):
        rules = _rules()
        rules.lists[0].layouts.append(
            rules.lists[0].layouts[1].model_copy(update={"description": "again"})
        )

        assert len(_extract(rules).stories) == 3


class TestSkeleton:
    def test_chrome_code_and_hidden_text_are_dropped(self):
        html = (
            "<html><body><nav>menu</nav><header>site</header><script>x()</script>"
            "<p hidden>secret</p><p style='display: none'>gone</p>"
            "<article><header><h1>Title</h1></header><p>body</p></article>"
            "<footer>foot</footer></body></html>"
        )

        result = skeleton(html, budget=10_000)

        for dropped in ("menu", "site", "x()", "secret", "gone", "foot"):
            assert dropped not in result
        assert "<h1>Title</h1>" in result

    def test_text_is_shortened_and_the_whole_fits_the_budget(self):
        html = "<p class='a' style='color: red'>" + "word " * 50 + "</p>" * 300

        result = skeleton(html, budget=500)

        assert 'class="a"' in result
        assert "style" not in result
        assert "…" in result
        assert len(result) <= 500


class TestCheck:
    def test_a_rule_that_reads_nothing_is_named(self):
        applied = apply(_rules(title="./h4/text()"), plan(Listing), PAGE, URL)

        problems = structural_problems(plan(Listing), applied)

        assert len(problems) == 1
        assert "layout 'list'" in problems[0]
        assert "'title' read nothing in any of its 2 items" in problems[0]

    def test_values_unlike_the_models_own_are_shown_to_it(self):
        """A title shortened on the page still reads as a title; only comparing with
        what the model extracted directly catches it."""
        rules = _rules()
        rules.lists[0].layouts[0].fields[0] = FieldRule(
            name="title", xpath=".//a/text()", regex=None
        )
        expected = _extract(_rules())

        problems = disagreements(plan(Listing), _extract(rules), expected, URL)

        assert len(problems) == 1
        assert "'The full lead title'" in problems[0]
        assert "'The full lead…'" in problems[0]

    def test_a_link_relative_or_encoded_is_the_same_link(self):
        expected = Listing(stories=[Story(title="a", link="/national/%E0%A6%B8-story")])
        read = Listing(
            stories=[Story(title="a", link="https://news.test/national/স-story")]
        )

        assert disagreements(plan(Listing), read, expected, URL) == []

    def test_a_date_the_model_rewrote_as_iso_is_not_a_disagreement(self):
        """Rules copy a date as the page writes it; the model writes ISO 8601."""
        expected = Listing(stories=[Story(title="2026-12-03", link="x")])
        read = Listing(stories=[Story(title="০৩ ডিসেম্বর ২০২৬, ২২:৩৬", link="x")])

        assert disagreements(plan(Listing), read, expected, URL) == []

    def test_quote_marks_and_case_are_not_disagreements(self):
        expected = Listing(stories=[Story(title='"second STORY"', link="x")])
        read = Listing(stories=[Story(title="“Second story”", link="x")])

        assert disagreements(plan(Listing), read, expected, URL) == []


class FakeLLM:
    """Answers rule requests from a queue; counts every call."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    async def generate(self, prompt, schema=None, system=None):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _extractor(llm, per_page_result=None):
    schema_plan = plan(Listing)
    calls = []

    async def per_page(url, html):
        calls.append(url)
        return per_page_result

    extractor = RuleExtractor(
        RuleLearner(llm, Listing, schema_plan), Listing, schema_plan, per_page
    )
    return extractor, calls


class TestLearning:
    async def test_the_model_fixes_rules_that_failed_the_check(self):
        llm = FakeLLM(_rules(title="./h4/text()"), _rules())
        learner = RuleLearner(llm, Listing, plan(Listing))

        rules = await learner.refine(
            await learner.propose(PAGE), PAGE, URL, expected=_extract(_rules())
        )

        assert rules == _rules()
        assert "'title' read nothing" in llm.prompts[1]

    async def test_rules_that_never_check_out_are_given_up(self):
        broken = _rules(title="./h4/text()")
        learner = RuleLearner(FakeLLM(broken, broken, broken), Listing, plan(Listing))

        assert await learner.refine(broken, PAGE, URL, expected=None) is None
        assert learner.calls == 2


class TestExtractor:
    async def test_only_the_first_page_of_a_site_costs_model_calls(self):
        llm = FakeLLM(_rules())
        extractor, per_page_calls = _extractor(llm, _extract(_rules()))

        first = await extractor.extract(URL, PAGE)
        second = await extractor.extract(
            "https://news.test/national?page=2", _page("Fourth story")
        )

        assert len(first.stories) == 3
        assert [s.title for s in second.stories] == [
            "The full lead title",
            "Fourth story",
        ]
        assert len(llm.prompts) == 1
        assert per_page_calls == [URL]
        assert extractor.stats == {"by_rules": 2}

    async def test_a_page_the_rules_do_not_fit_goes_to_the_model(self):
        other = (
            "<html><body><table><tr><td>nothing alike</td></tr></table></body></html>"
        )
        refused = PageRules(fields=[], lists=[])
        llm = FakeLLM(_rules(), refused, refused, refused)
        extractor, per_page_calls = _extractor(llm, _extract(_rules()))

        await extractor.extract(URL, PAGE)
        await extractor.extract("https://news.test/about", other)

        assert per_page_calls == [URL, "https://news.test/about"]
        assert extractor.stats == {"by_rules": 1, "by_model": 1}

    async def test_a_site_that_never_yields_rules_is_left_to_the_model(self, caplog):
        refused = PageRules(fields=[], lists=[])
        llm = FakeLLM(*[refused] * 9)
        extractor, per_page_calls = _extractor(llm, _extract(_rules()))

        with caplog.at_level(logging.INFO):
            for n in range(5):
                await extractor.extract(f"https://news.test/{n}", PAGE)

        assert len(llm.prompts) == 9  # three attempts, each with two corrections
        assert len(per_page_calls) == 5

    async def test_a_configuration_error_is_not_swallowed(self):
        request = httpx.Request("POST", "http://llm.test")
        refused = httpx.HTTPStatusError(
            "401", request=request, response=httpx.Response(401, request=request)
        )
        extractor, _ = _extractor(FakeLLM(refused))

        with pytest.raises(LLMConfigurationError):
            await extractor.extract(URL, PAGE)


def _strategy(**kwargs) -> LLMStrategy:
    return LLMStrategy(
        provider="openai",
        model_name="m",
        max_retries=1,
        base_url="http://llm.test/v1",
        **kwargs,
    )


class TestStrategy:
    def test_per_page_stays_the_default(self):
        assert _strategy(output_schema=Listing).rules is None

    def test_rules_mode_builds_an_extractor(self):
        strategy = _strategy(output_schema=Listing, extraction="rules")

        assert isinstance(strategy.rules, RuleExtractor)

    def test_a_schema_rules_cannot_fill_falls_back_with_a_warning(self, caplog):
        class Author(BaseModel):
            name: str

        class Article(BaseModel):
            author: Author

        with caplog.at_level(logging.WARNING):
            strategy = _strategy(output_schema=Article, extraction="rules")

        assert strategy.rules is None
        assert "Article.author" in caplog.text

    def test_an_unknown_mode_is_an_error(self):
        with pytest.raises(ValueError, match="'rule'"):
            _strategy(output_schema=Listing, extraction="rule")
