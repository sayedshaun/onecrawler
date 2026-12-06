"""Turns a loaded page into its result: the page's text, and with a schema the LLM's
data.

Every result has the same keys whatever the settings, so code reading one never meets a
missing key: a key that does not apply is None, and a page that failed says why under
``"error"``.

trafilatura imports urllib3's optional SOCKS support, which warns on every import when
PySocks is missing. Onecrawler never uses it, so that one warning is left out while
trafilatura loads.
"""

import asyncio
import logging
import warnings
from typing import Any

import html_to_markdown as htm
from cssselect import GenericTranslator, SelectorError
from pydantic import BaseModel

from ...settings.crawler import Settings
from .genai.calls import ask
from .genai.model import ModelManager
from .genai.prompt import HIDDEN_SELECTORS, PAGE_PROMPT, SYSTEM_PROMPT
from .links import WITHOUT_LINKS

with warnings.catch_warnings():
    warnings.filterwarnings("ignore", "SOCKS support in urllib3 requires", Warning)
    import trafilatura

logger = logging.getLogger(__name__)

RESULT_KEYS = ("url", "title", "author", "date", "content", "text", "data", "error")

NO_TEXT = "The page has no text"
NO_ANSWER = "The LLM gave no answer that fits the schema; the log says why"


def new_result(url: str | None, **values: Any) -> dict:
    """A result with every key, each None unless given."""
    return {**dict.fromkeys(RESULT_KEYS), "url": url, **values}


def failed_result(url: str | None, error: str) -> dict:
    """The result of a page that could not be read, saying why."""
    return new_result(url, error=error)


class PageReader:
    """Reads pages as ``settings`` says: which text to keep, and what the LLM fills in.

    ``content="article"`` keeps the main text, found by trafilatura, and falls back to
    the whole page when there is none, as on a product page or a listing.
    ``content="page"`` converts the whole page to Markdown. With a ``schema``, the LLM
    reads that text and fills the schema in.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.model = (
            ModelManager.from_llm(settings.llm, settings.schema)
            if settings.schema is not None
            else None
        )
        selectors = list(settings.exclude_selectors or [])
        self._prune_xpath = _xpaths(selectors)
        self._page_options = htm.ConversionOptions(
            heading_style="atx",
            bullets="-",
            extract_metadata=False,
            exclude_selectors=HIDDEN_SELECTORS + selectors,
            **(WITHOUT_LINKS if settings.strip_links else {}),
        )

    async def read(self, url: str, html: str | None) -> dict:
        """Reads a page's rendered HTML into its result.

        Raises:
            LLMConfigurationError: When the provider refuses the key, model or URL;
                every page would fail alike.
        """
        if not html:
            return failed_result(url, NO_TEXT)

        metadata = await asyncio.to_thread(_metadata, html)
        content, text = await asyncio.to_thread(self._text, html)
        return await self._finish(new_result(url, content=content, **metadata), text)

    async def read_text(self, url: str | None, text: str | None) -> dict:
        """Reads a page saved as text, such as an earlier result's ``"text"``."""
        if not text:
            return failed_result(url, NO_TEXT)
        return await self._finish(new_result(url), text)

    async def _finish(self, result: dict, text: str | None) -> dict:
        if not text:
            result["error"] = NO_TEXT
            return result
        if self.model is None:
            result["text"] = text
            return result

        data = await self.extract(text)
        if data is None:
            result["error"] = NO_ANSWER
        else:
            result["data"] = data
        return result

    async def extract(self, text: str) -> BaseModel | None:
        """The LLM's reply to ``text`` as a schema instance, trying ``attempts`` times,
        or None when no reply fit.

        A literal ``</page>`` in the text is broken up, since it would end the fence
        early and leave the rest of the page outside it.
        """
        prompt = PAGE_PROMPT.format(markdown=text.replace("</page>", "</ page>"))
        schema = self.model.schema
        for attempt in range(1, self.settings.attempts + 1):
            reply = await ask(self.model, prompt, schema, SYSTEM_PROMPT)
            if reply is not None:
                return (
                    reply if isinstance(reply, schema) else schema.model_validate(reply)
                )
            if attempt < self.settings.attempts:
                logger.debug("No usable answer; asking again (%d)", attempt + 1)
        return None

    def _text(self, html: str) -> tuple[str, str | None]:
        if self.settings.content == "article":
            article = self._article(html)
            if article:
                return "article", article
        return "page", self._page(html)

    def _article(self, html: str) -> str | None:
        return trafilatura.extract(
            html,
            output_format="markdown",
            include_tables=True,
            include_links=not self.settings.strip_links,
            include_images=not self.settings.strip_links,
            include_comments=True,
            include_formatting=True,
            prune_xpath=self._prune_xpath or None,
        )

    def _page(self, html: str) -> str | None:
        markdown = htm.convert(html, self._page_options).content
        markdown = "\n".join(line.rstrip() for line in markdown.splitlines()).strip()
        return markdown or None

    async def close(self) -> None:
        if self.model is not None:
            await self.model.close()


def _metadata(html: str) -> dict:
    found = trafilatura.extract_metadata(html)
    if found is None:
        return {"title": None, "author": None, "date": None}
    return {"title": found.title, "author": found.author, "date": found.date}


def _xpaths(selectors: list[str]) -> list[str]:
    """CSS selectors as XPath, the form trafilatura prunes by.

    Raises:
        ValueError: When a selector is not valid CSS.
    """
    translator = GenericTranslator()
    xpaths = []
    for selector in selectors:
        try:
            xpaths.append(translator.css_to_xpath(selector))
        except SelectorError as exc:
            raise ValueError(f"exclude_selectors has invalid CSS {selector!r}: {exc}")
    return xpaths
