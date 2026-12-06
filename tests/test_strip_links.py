"""``Settings.strip_links``: text without link URLs or images, whichever content."""

import pytest

from onecrawler.crawler.scraper.reader import PageReader
from onecrawler.settings import Settings

STORY = "".join(
    f"<p>The minister said in part {n} that the "
    f"<a href='https://news.test/budget-{n}'>budget</a> "
    "would be cut by a tenth over the next two years.</p>"
    for n in range(6)
)
PAGE = (
    "<html><head><meta name='author' content='Ann Writer'></head><body>"
    "<nav><ul><li><a href='/politics'>Politics</a></li>"
    "<li><a href='/sport'>Sport</a></li></ul></nav>"
    "<article><img src='https://cdn.test/a.jpg' alt='a photo'>"
    f"{STORY}</article></body></html>"
)


def test_off_by_default():
    assert Settings().strip_links is False


async def _text(content: str, strip_links: bool) -> str:
    reader = PageReader(Settings(content=content, strip_links=strip_links))
    result = await reader.read("https://news.test/a", PAGE)
    return result["text"]


@pytest.mark.parametrize("content", ["article", "page"])
class TestStripLinks:
    async def test_off_links_keep_their_urls(self, content):
        text = await _text(content, strip_links=False)

        assert "](https://news.test/budget-1)" in text

    async def test_on_links_keep_their_text_and_lose_their_urls(self, content):
        text = await _text(content, strip_links=True)

        assert "the budget would be cut" in text
        assert "news.test" not in text

    async def test_on_images_and_menus_go(self, content):
        text = await _text(content, strip_links=True)

        assert "cdn.test" not in text
        assert "Politics" not in text
