"""Extractor: GenAI extraction over pages a crawl saved, and the HTML a crawl keeps for
it."""

import asyncio
import json

import pytest
from pydantic import BaseModel

from onecrawler import LLM, Extractor, LLMConfigurationError, Settings
from onecrawler.crawler.scraper.reader import NO_ANSWER, NO_TEXT, new_result
from onecrawler.extractor import read_pages, to_json
from tests.test_genai_extraction import FakePage, _runtime, _scraper


class Article(BaseModel):
    title: str


def _settings(**kwargs) -> Settings:
    return Settings(
        llm=LLM("m", base_url="http://llm.test/v1"), schema=Article, **kwargs
    )


class FakeModel:
    """Stands in for the LLM: answers from the text it was given."""

    def __init__(self, delays=None, fail=(), refuse=False):
        self.delays = delays or {}
        self.fail = set(fail)
        self.refuse = refuse
        self.seen = []

    async def extract(self, text):
        self.seen.append(text)
        if self.refuse:
            raise LLMConfigurationError("401 Unauthorized")
        await asyncio.sleep(self.delays.get(text, 0))
        return None if text in self.fail else Article(title=text)


def _extractor(model: FakeModel, **kwargs) -> Extractor:
    extractor = Extractor(_settings(**kwargs))
    extractor.reader.extract = model.extract
    return extractor


class TestExtractor:
    async def test_html_is_read_in_preference_to_text(self):
        model = FakeModel()
        pages = [
            {"url": "a", "html": "<h1>a</h1>", "text": "ignored"},
            {"url": "b", "text": "b"},
        ]

        records = await _extractor(model).run(pages)

        assert sorted(model.seen) == ["# a", "b"]
        assert [r["data"] for r in records] == [
            Article(title="# a"),
            Article(title="b"),
        ]

    async def test_a_saved_page_keeps_what_it_says_about_itself(self):
        page = {"url": "a", "title": "A", "author": "Ann", "date": "2026-01-02"}
        page.update(content="article", text="a")

        [record] = await _extractor(FakeModel()).run([page])

        assert record == new_result(
            "a",
            title="A",
            author="Ann",
            date="2026-01-02",
            content="article",
            data=Article(title="a"),
        )

    async def test_run_keeps_the_order_of_the_pages(self):
        model = FakeModel(delays={"a": 0.05})
        pages = [{"url": k, "text": k} for k in "abc"]

        records = await _extractor(model, concurrency=3).run(pages)

        assert [r["url"] for r in records] == ["a", "b", "c"]

    async def test_stream_yields_each_page_as_it_completes(self):
        model = FakeModel(delays={"a": 0.05})
        pages = [{"url": k, "text": k} for k in "abc"]

        urls = [r["url"] async for r in _extractor(model, concurrency=3).stream(pages)]

        assert urls[-1] == "a"
        assert sorted(urls) == ["a", "b", "c"]

    async def test_a_failed_page_is_reported_not_dropped(self):
        model = FakeModel(fail={"b"})
        pages = [{"url": k, "text": k} for k in "abc"] + [{"url": "d"}]

        records = await _extractor(model).run(pages)

        assert [r["error"] for r in records] == [None, NO_ANSWER, None, NO_TEXT]
        assert [r["data"] is None for r in records] == [False, True, False, True]

    async def test_an_unexpected_error_fails_only_its_page(self):
        model = FakeModel()
        extractor = _extractor(model)

        async def broken(text):
            raise RuntimeError("boom")

        extractor.reader.extract = broken

        [record] = await extractor.run([{"url": "a", "text": "a"}])

        assert record["error"] == "RuntimeError: boom"

    async def test_a_configuration_error_stops_the_run(self):
        extractor = _extractor(FakeModel(refuse=True))

        with pytest.raises(LLMConfigurationError):
            await extractor.run([{"url": "a", "text": "a"}])

    async def test_no_more_pages_are_in_flight_than_the_concurrency(self):
        in_flight, peak = 0, 0

        class Counting(FakeModel):
            async def extract(self, text):
                nonlocal in_flight, peak
                in_flight += 1
                peak = max(peak, in_flight)
                await asyncio.sleep(0.01)
                in_flight -= 1
                return Article(title=text)

        pages = [{"url": str(n), "text": str(n)} for n in range(10)]
        await _extractor(Counting(), concurrency=2).run(pages)

        assert peak == 2

    def test_a_schema_is_required(self):
        with pytest.raises(ValueError, match="Extractor needs schema="):
            Extractor(Settings(llm=LLM("m", base_url="x")))


class TestReadingPages:
    def test_json_lines_skip_blank_lines(self, tmp_path):
        path = tmp_path / "pages.jsonl"
        path.write_text('{"url": "a"}\n\n{"url": "b"}\n')

        assert [p["url"] for p in read_pages(path)] == ["a", "b"]

    def test_a_json_file_holds_an_array(self, tmp_path):
        path = tmp_path / "pages.json"
        path.write_text(json.dumps([{"url": "a"}, {"url": "b"}]))

        assert [p["url"] for p in read_pages(str(path))] == ["a", "b"]

    def test_a_broken_line_is_named(self, tmp_path):
        path = tmp_path / "pages.jsonl"
        path.write_text('{"url": "a"}\nnot json\n')

        with pytest.raises(ValueError, match="pages.jsonl:2"):
            list(read_pages(path))

    def test_a_result_is_saved_as_plain_json(self):
        record = new_result("a", data=Article(title="x"))

        assert to_json(record) == new_result("a", data={"title": "x"})

    def test_a_result_without_data_is_saved_as_it_is(self):
        record = new_result("a", error=NO_ANSWER)

        assert to_json(record) == record


class TestKeepingHtml:
    async def test_the_crawler_keeps_the_html_it_read(self):
        async def read(url, html):
            return new_result(url, title="Hello", text="x")

        runtime = _runtime(read)
        runtime.keep_html = True

        await runtime._extract_and_store("https://example.com", FakePage())

        assert runtime.content == [
            new_result("https://example.com", title="Hello", text="x", html="<p>x</p>")
        ]

    async def test_the_scraper_loads_the_page_once_and_keeps_its_html(self):
        seen = []

        async def read(url, html):
            seen.append(html)
            return new_result(url, text="text")

        scraper = _scraper(read, keep_html=True)

        result = await scraper._scrape("https://example.com")

        assert seen == ["<p>page</p>"]
        assert result == new_result(
            "https://example.com", text="text", html="<p>page</p>"
        )


def test_a_list_of_results_can_be_passed_as_it_is():
    pages = [{"url": "a", "title": "A", "text": "hello", "html": "<p>hello</p>"}]

    assert list(read_pages(pages)) == pages
