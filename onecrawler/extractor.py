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
from collections.abc import AsyncIterator, Iterable, Iterator
from pathlib import Path
from typing import Self

from .crawler.scraper.genai.calls import LLMConfigurationError
from .crawler.scraper.reader import PageReader, failed_result
from .settings.crawler import Settings

logger = logging.getLogger(__name__)

Pages = str | Path | Iterable[dict]

_KEPT_KEYS = ("title", "author", "date", "content")


class Extractor:
    """Fills ``settings.schema`` in from pages a crawl already saved.

    A page is a dict with its ``url`` and either the ``html`` a crawl kept
    (``Settings(keep_html=True)``), which is read as ``settings.content`` says, or its
    ``text``. ``Crawler`` and ``Scraper`` results, and the JSON Lines files the CLI
    writes, can be passed as they are.

    Each page gives one result, with the same keys as a ``Crawler`` result: the
    schema instance under ``"data"``, or under ``"error"`` why there is none.

    Example:
        >>> settings = Settings(llm=LLM("gpt-4o-mini"), schema=Article, concurrency=2)
        >>> async with Extractor(settings) as extractor:
        ...     results = await extractor.run("pages.jsonl")
    """

    def __init__(self, settings: Settings):
        """
        Args:
            settings: The ``llm`` and ``schema``, and ``concurrency``: pages sent to
                the model at once. A local server with one slot wants 1.

        Raises:
            ValueError: When ``settings.schema`` is missing.
        """
        if settings.schema is None:
            raise ValueError(
                "Extractor needs schema=: Settings(llm=LLM(...), schema=...)"
            )
        self.settings = settings
        self.reader = PageReader(settings)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    async def close(self) -> None:
        await self.reader.close()

    async def run(self, pages: Pages) -> list[dict]:
        """Extracts every page; results come back in the order of ``pages``.

        Raises:
            LLMConfigurationError: When the provider refuses the key, model or URL;
                every page would fail alike, so the run stops.
        """
        indexed = [item async for item in self._extract_all(pages)]
        return [record for _, record in sorted(indexed, key=lambda item: item[0])]

    async def stream(self, pages: Pages) -> AsyncIterator[dict]:
        """Yields each page's result as it completes.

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
                if len(pending) >= self.settings.concurrency:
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
        html = page.get("html")
        try:
            if isinstance(html, str) and html.strip():
                result = await self.reader.read(url, html)
            else:
                result = await self.reader.read_text(url, page.get("text"))
                for key in _KEPT_KEYS:
                    result[key] = page.get(key)
        except LLMConfigurationError:
            raise
        except Exception as exc:
            logger.warning("Extraction failed for %s: %s", url, exc, exc_info=True)
            return index, failed_result(url, f"{type(exc).__name__}: {exc}")
        return index, result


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
                raise ValueError(  # noqa: TRY004 - bad file content, not a bad argument
                    f"{path}:{number} is not a JSON object"
                )
            yield page


def to_json(record: dict) -> dict:
    """Returns ``record`` with its ``data`` as plain JSON values, ready to save."""
    data = record.get("data")
    if hasattr(data, "model_dump"):
        return {**record, "data": data.model_dump(mode="json")}
    return record


__all__ = ["Extractor", "read_pages", "to_json"]
