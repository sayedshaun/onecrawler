"""``Settings.strip_links``: content without link URLs or images, whatever the
strategy."""

import pytest

from onecrawler.crawler.scraper.genai.executor import LLMStrategy
from onecrawler.crawler.scraper.markdown.script import MarkdownifyStrategy
from onecrawler.settings import Settings

PAGE = (
    "<html><head><meta name='author' content='A. Writer'></head><body>"
    "<nav><ul><li><a href='/politics'>Politics</a></li>"
    "<li><a href='/sport'>Sport</a></li></ul></nav>"
    "<article><img src='https://cdn.test/a.jpg' alt='a photo'>"
    "<p>The minister said the <a href='https://news.test/budget'>budget</a> "
    "would be cut by a tenth.</p></article></body></html>"
)


def _genai(strip_links: bool) -> str:
    strategy = LLMStrategy(
        provider="openai",
        model_name="m",
        max_retries=1,
        base_url="http://llm.test/v1",
        strip_links=strip_links,
    )
    return strategy._html_to_markdown(PAGE)


async def _markdownify(strip_links: bool) -> str:
    strategy = MarkdownifyStrategy(Settings(strip_links=strip_links))
    return await strategy.extract("https://news.test/a", html=PAGE)


def test_off_by_default():
    assert Settings().strip_links is False


@pytest.mark.parametrize("strategy", ["genai", "markdownify"])
class TestConvertedPages:
    async def test_off_links_keep_their_urls(self, strategy):
        markdown = await self._convert(strategy, strip_links=False)

        assert "](https://news.test/budget)" in markdown

    async def test_on_links_keep_their_text_and_lose_their_urls(self, strategy):
        markdown = await self._convert(strategy, strip_links=True)

        assert "The minister said the budget would be cut" in markdown
        assert "news.test" not in markdown

    async def test_on_images_and_menus_go(self, strategy):
        markdown = await self._convert(strategy, strip_links=True)

        assert "cdn.test" not in markdown
        assert "Politics" not in markdown

    async def test_on_the_page_metadata_stays_for_its_author_and_date(self, strategy):
        if strategy == "markdownify":
            pytest.skip("markdownify extracts no metadata")
        assert "A. Writer" in await self._convert(strategy, strip_links=True)

    async def _convert(self, strategy: str, strip_links: bool) -> str:
        if strategy == "genai":
            return _genai(strip_links)
        return await _markdownify(strip_links)
