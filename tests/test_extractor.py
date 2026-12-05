"""Extractor: GenAI extraction over pages a crawl saved, and the HTML a crawl keeps for
it."""

import asyncio
import json
import types
import pytest
from pydantic import BaseModel

from onecrawler import Extractor, LLMConfigurationError, LLMSettings
from onecrawler.extractor import read_pages, to_json
from tests.test_genai_extraction import FakePage, _runtime, _scraper


class Article(BaseModel):
    title: str


def _settings(**kwargs) -> LLMSettings:
    return LLMSettings(
        provider="openai",
        model_name="m",
        base_url="http://llm.test/v1",
        output_schema=Article,
        **kwargs,
    )


class FakeModel:
    """Stands in for the strategy: answers from the page it was given."""

    def __init__(self, delays=None, fail=(), refuse=False):
        self.delays = delays or {}
        self.fail = set(fail)
        self.refuse = refuse
        self.seen = []

    async def extract(self, url, html=None):
        self.seen.append(("html", url))
        return await self._answer(url)

    async def extract_markdown(self, markdown):
        self.seen.append(("text", markdown))
        return await self._answer(markdown)

    async def _answer(self, key):
        if self.refuse:
            raise LLMConfigurationError("401 Unauthorized")
        await asyncio.sleep(self.delays.get(key, 0))
        return None if key in self.fail else Article(title=key)

    async def close(self):
        pass


def _extractor(model: FakeModel, **kwargs) -> Extractor:
    extractor = Extractor(_settings(), **kwargs)
    extractor._strategy = model
    return extractor


class TestExtractor:
    async def test_html_is_read_in_preference_to_text(self):
        model = FakeModel()
        pages = [
            {"url": "a", "html": "<h1>a</h1>", "text": "a"},
            {"url": "b", "text": "b"},
            {"url": "c", "result": {"text": "c"}},
            {"url": "d", "result": "d"},
        ]

        records = await _extractor(model).run(pages)

        assert model.seen == [
            ("html", "a"),
            ("text", "b"),
            ("text", "c"),
            ("text", "d"),
        ]
        assert [r["result"] for r in records] == [Article(title=k) for k in "abcd"]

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

        assert [("error" in r) for r in records] == [False, True, False, True]
        assert "no usable answer" in records[1]["error"]
        assert "no html or text" in records[3]["error"]

    async def test_a_configuration_error_stops_the_run(self):
        extractor = _extractor(FakeModel(refuse=True))

        with pytest.raises(LLMConfigurationError):
            await extractor.run([{"url": "a", "text": "a"}])

    async def test_no_more_pages_are_in_flight_than_the_concurrency(self):
        in_flight, peak = 0, 0

        class Counting(FakeModel):
            async def _answer(self, key):
                nonlocal in_flight, peak
                in_flight += 1
                peak = max(peak, in_flight)
                await asyncio.sleep(0.01)
                in_flight -= 1
                return Article(title=key)

        pages = [{"url": str(n), "text": str(n)} for n in range(10)]
        await _extractor(Counting(), concurrency=2).run(pages)

        assert peak == 2

    def test_a_schema_is_required(self):
        with pytest.raises(ValueError, match="output_schema"):
            Extractor(LLMSettings(provider="openai", model_name="m", base_url="x"))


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
        record = {"url": "a", "result": Article(title="x")}

        assert to_json(record) == {"url": "a", "result": {"title": "x"}}


class TestKeepingHtml:
    async def test_the_crawler_keeps_the_html_it_extracted_from(self):
        async def extract(url, html=None):
            return {"title": "Hello"}

        runtime = _runtime(extract)
        runtime.keep_html = True

        await runtime._extract_and_store("https://example.com", FakePage())

        assert runtime.content == [
            {"title": "Hello", "url": "https://example.com", "html": "<p>x</p>"}
        ]

    async def test_the_scraper_loads_the_page_once_and_keeps_its_html(self):
        seen = []

        async def extract(url, html=None):
            seen.append(html)
            return "text"

        scraper = _scraper(types.SimpleNamespace(extract=extract), timeout=5)
        scraper.settings.keep_html = True

        async def load_html(url):
            return "<p>page</p>"

        scraper._load_html = load_html

        item = await scraper._process("https://example.com")

        assert seen == ["<p>page</p>"]
        assert item == {
            "url": "https://example.com",
            "result": "text",
            "html": "<p>page</p>",
        }


def test_a_list_of_results_can_be_passed_as_it_is():
    pages = [{"url": "a", "title": "A", "text": "hello", "html": "<p>hello</p>"}]

    assert list(read_pages(pages)) == pages
