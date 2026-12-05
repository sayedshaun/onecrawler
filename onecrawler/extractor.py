"""GenAI extraction over pages a crawl already saved.

Crawling and extraction fail for different reasons and at different speeds: a page loads
in a second, a model can take a minute, refuse with a 503, or answer badly. Run
separately, a crawl is as fast and dependable as without a model, a page the model fails
on is reported and can be extracted again, and saved pages can be extracted again with a
better model or another schema without crawling the site again.
"""

import asyncio
import json
import logging
from pathlib import Path
from typing import AsyncIterator, Iterable, Iterator, List, Optional, Union

from .crawler.scraper.genai.executor import LLMConfigurationError, LLMStrategy
from .settings.genai import LLMSettings

logger = logging.getLogger(__name__)

Pages = Union[str, Path, Iterable[dict]]

# Keys a saved page's text may be under: Markdown and plain-text crawls write
# "text"; a Scraper result nests it under "result".
_TEXT_KEYS = ("markdown", "text", "content")


class Extractor:
    """Extracts ``settings.output_schema`` from saved pages with a model.

    A page is a dict with its ``url`` and either the ``html`` a crawl kept
    (``Settings(keep_html=True)``), which the model reads best, or its ``text``, as any
    crawl saves it. ``Crawler`` and ``Scraper`` results, and the JSON Lines files the
    CLI writes, can be passed as they are.

    Each page yields one record: ``{"url": ..., "result": <output_schema instance>}``,
    or ``{"url": ..., "error": "..."}`` when the model gave no usable answer, so no
    page goes missing without a reason.

    Example:
        >>> async with Extractor(LLMSettings(..., output_schema=Article)) as ex:
        ...     records = await ex.run("pages.jsonl")
    """

    def __init__(
        self,
        settings: LLMSettings,
        concurrency: int = 2,
        max_retries: int = 2,
        exclude_selectors: Optional[List[str]] = None,
        strip_links: bool = False,
    ):
        """
        Args:
            settings: The model to use and the ``output_schema`` to extract.
            concurrency: Pages sent to the model at once. A local server with one
                slot wants 1.
            max_retries: Model calls per page before it is reported as failed.
            exclude_selectors: CSS selectors to strip from ``html`` before the model
                reads it.
            strip_links: Drop link URLs, images and page chrome from ``html`` before
                the model reads it, as ``Settings.strip_links``.

        Raises:
            ValueError: When ``settings.output_schema`` is missing.
        """
        if settings.output_schema is None:
            raise ValueError("LLMSettings.output_schema is required to extract")
        if concurrency < 1:
            raise ValueError("concurrency must be at least 1")

        self.concurrency = concurrency
        self._strategy = LLMStrategy(
            provider=settings.provider,
            model_name=settings.model_name,
            max_retries=max_retries,
            api_key=settings.api_key,
            base_url=settings.base_url,
            output_schema=settings.output_schema,
            provider_kwargs=settings.provider_kwargs,
            timeout=settings.timeout,
            think=settings.think,
            exclude_selectors=exclude_selectors,
            strip_links=strip_links,
        )

    async def __aenter__(self) -> "Extractor":
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def close(self) -> None:
        await self._strategy.close()

    async def run(self, pages: Pages) -> List[dict]:
        """Extracts every page; records come back in the order of ``pages``.

        Raises:
            LLMConfigurationError: When the provider refuses the key, model or URL;
                every page would fail alike, so the run stops.
        """
        indexed = [item async for item in self._extract_all(pages)]
        return [record for _, record in sorted(indexed, key=lambda item: item[0])]

    async def stream(self, pages: Pages) -> AsyncIterator[dict]:
        """Yields each page's record as it completes.

        Pages are read as they are needed, so a large file is never held whole.

        Raises:
            LLMConfigurationError: As ``run``.
        """

        async for _, record in self._extract_all(pages):
            yield record

    async def _extract_all(self, pages: Pages) -> AsyncIterator[tuple[int, dict]]:
        pending: set = set()
        try:
            for index, page in enumerate(read_pages(pages)):
                pending.add(asyncio.create_task(self._extract(index, page)))
                if len(pending) >= self.concurrency:
                    done, pending = await asyncio.wait(
                        pending, return_when=asyncio.FIRST_COMPLETED
                    )
                    for task in done:
                        yield task.result()
            while pending:
                done, pending = await asyncio.wait(
                    pending, return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    yield task.result()
        finally:
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def _extract(self, index: int, page: dict) -> tuple[int, dict]:
        url = page.get("url")
        html, text = _content(page)
        if html is None and text is None:
            return index, {"url": url, "error": "the page has no html or text"}

        try:
            if html is not None:
                result = await self._strategy.extract(url, html=html)
            else:
                result = await self._strategy.extract_markdown(text)
        except LLMConfigurationError:
            raise
        except Exception as exc:
            logger.warning("Extraction failed for %s: %s", url, exc)
            return index, {"url": url, "error": f"{type(exc).__name__}: {exc}"}

        if result is None:
            return index, {
                "url": url,
                "error": "the model gave no usable answer; the log says why",
            }
        return index, {"url": url, "result": result}


def _content(page: dict) -> tuple[Optional[str], Optional[str]]:
    html = page.get("html")
    if isinstance(html, str) and html.strip():
        return html, None

    for source in (page, page.get("result")):
        if isinstance(source, str) and source.strip():
            return None, source
        if isinstance(source, dict):
            for key in _TEXT_KEYS:
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    return None, value
    return None, None


def read_pages(pages: Pages) -> Iterator[dict]:
    """Yields saved pages from a list, or from a ``.jsonl`` or ``.json`` file.

    Raises:
        ValueError: When a line of a JSON Lines file is not a JSON object.
        TypeError: When a page is not a dict.
    """
    if isinstance(pages, (str, Path)):
        yield from _read_file(Path(pages))
        return

    for page in pages:
        if not isinstance(page, dict):
            raise TypeError(f"a page must be a dict, got {type(page).__name__}")
        yield page


def _read_file(path: Path) -> Iterator[dict]:
    if path.suffix.lower() == ".json":
        with path.open(encoding="utf-8") as f:
            pages = json.load(f)
        yield from read_pages(pages if isinstance(pages, list) else [pages])
        return

    with path.open(encoding="utf-8") as f:
        for number, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                page = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{number} is not valid JSON: {exc}") from exc
            if not isinstance(page, dict):
                raise ValueError(f"{path}:{number} is not a JSON object")
            yield page


def to_json(record: dict) -> dict:
    """Returns ``record`` with its result as plain JSON values, ready to save."""
    result = record.get("result")
    if hasattr(result, "model_dump"):
        return {**record, "result": result.model_dump(mode="json")}
    return record


__all__ = ["Extractor", "read_pages", "to_json"]
