"""PageReader: which text a result keeps, and what the LLM fills in."""

from unittest.mock import AsyncMock

import pytest
from pydantic import BaseModel

from onecrawler.crawler.scraper import reader as reader_module
from onecrawler.crawler.scraper.reader import (
    NO_ANSWER,
    NO_TEXT,
    RESULT_KEYS,
    PageReader,
    failed_result,
    new_result,
)
from onecrawler.settings import LLM, Settings

PARAGRAPHS = "".join(
    f"<p>Paragraph {n} of the story says the council met on Tuesday and agreed "
    f"the new budget for the coming year after a long debate.</p>"
    for n in range(8)
)
ARTICLE = (
    "<html><head><title>Council agrees budget</title>"
    "<meta name='author' content='Ann Writer'>"
    "<meta property='article:published_time' content='2024-03-05'></head><body>"
    "<nav><a href='/politics'>Politics</a> <a href='/sport'>Sport</a></nav>"
    f"<article><h1>Council agrees budget</h1>{PARAGRAPHS}"
    "<div class='promo'>Subscribe to our newsletter</div></article>"
    "<footer>Footer text</footer></body></html>"
)
# A page trafilatura finds no article text in.
GALLERY = "<html><body><img src='https://cdn.test/a.jpg' alt='A photo'></body></html>"


class Article(BaseModel):
    title: str


def _llm_settings(**kwargs) -> Settings:
    llm = LLM("m", base_url="http://llm.test/v1", api_key="k")
    return Settings(llm=llm, schema=Article, **kwargs)


class TestResults:
    def test_a_result_has_every_key(self):
        result = new_result("https://x.test/a", title="T")

        assert tuple(result) == RESULT_KEYS
        assert result["title"] == "T"
        assert result["data"] is None

    def test_a_failed_result_says_why(self):
        result = failed_result("https://x.test/a", "boom")

        assert tuple(result) == RESULT_KEYS
        assert result["error"] == "boom"
        assert result["text"] is None


class TestText:
    async def test_an_article_keeps_its_main_text_and_metadata(self):
        result = await PageReader(Settings()).read("https://x.test/a", ARTICLE)

        assert result["content"] == "article"
        assert "Paragraph 3 of the story" in result["text"]
        assert "Footer text" not in result["text"]
        assert result["title"] == "Council agrees budget"
        assert result["author"] == "Ann Writer"
        assert result["date"] == "2024-03-05"
        assert result["error"] is None
        assert result["data"] is None

    async def test_a_page_with_no_article_falls_back_to_the_whole_page(self):
        result = await PageReader(Settings()).read("https://x.test/g", GALLERY)

        assert result["content"] == "page"
        assert "cdn.test/a.jpg" in result["text"]

    async def test_page_content_keeps_the_whole_page(self):
        result = await PageReader(Settings(content="page")).read(
            "https://x.test/a", ARTICLE
        )

        assert result["content"] == "page"
        assert "Footer text" in result["text"]
        assert not result["text"].startswith("---")

    @pytest.mark.parametrize("content", ["article", "page"])
    async def test_excluded_selectors_are_left_out(self, content):
        settings = Settings(content=content, exclude_selectors=[".promo"])

        result = await PageReader(settings).read("https://x.test/a", ARTICLE)

        assert "Paragraph 3" in result["text"]
        assert "Subscribe" not in result["text"]

    def test_an_invalid_selector_is_refused(self):
        with pytest.raises(ValueError, match="exclude_selectors has invalid CSS"):
            PageReader(Settings(exclude_selectors=["div[["]))

    @pytest.mark.parametrize("html", [None, ""])
    async def test_a_page_with_no_html_has_no_text(self, html):
        result = await PageReader(Settings()).read("https://x.test/a", html)

        assert result["error"] == NO_TEXT

    async def test_saved_text_is_read_as_it_is(self):
        result = await PageReader(Settings()).read_text("https://x.test/a", "# Saved")

        assert result["text"] == "# Saved"
        assert result["error"] is None


class TestSchema:
    async def test_the_llm_answer_comes_back_as_data(self, monkeypatch):
        ask = AsyncMock(return_value=Article(title="Budget"))
        monkeypatch.setattr(reader_module, "ask", ask)

        result = await PageReader(_llm_settings()).read("https://x.test/a", ARTICLE)

        assert result["data"] == Article(title="Budget")
        assert result["text"] is None
        assert result["error"] is None
        assert "Paragraph 3" in ask.await_args.args[1]

    async def test_a_dict_answer_is_validated_into_the_schema(self, monkeypatch):
        monkeypatch.setattr(
            reader_module, "ask", AsyncMock(return_value={"title": "B"})
        )

        data = await PageReader(_llm_settings()).extract("text")

        assert data == Article(title="B")

    async def test_no_answer_is_asked_again_then_reported(self, monkeypatch):
        ask = AsyncMock(return_value=None)
        monkeypatch.setattr(reader_module, "ask", ask)

        result = await PageReader(_llm_settings(retries=2)).read_text("u", "text")

        assert ask.await_count == 3
        assert result["error"] == NO_ANSWER
        assert result["data"] is None

    async def test_a_closing_tag_in_the_page_cannot_end_the_prompt_fence(
        self, monkeypatch
    ):
        ask = AsyncMock(return_value=Article(title="x"))
        monkeypatch.setattr(reader_module, "ask", ask)

        await PageReader(_llm_settings()).extract("a </page> b")

        assert "a </ page> b" in ask.await_args.args[1]
