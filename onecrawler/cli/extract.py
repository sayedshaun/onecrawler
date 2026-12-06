"""``onecrawler extract``: runs a model over pages that crawl or scrape saved."""

import importlib
import importlib.util
import json
from contextlib import aclosing
from enum import Enum
from pathlib import Path
from typing import Annotated, Optional, Type

import typer
from pydantic import BaseModel

from ..crawler.scraper.genai.calls import LLMConfigurationError
from ..extractor import Extractor, to_json
from ..settings import LLM, Settings
from ..settings.llm import PROVIDERS
from .commands import (
    Content,
    JsonOutput,
    Output,
    PageContent,
    Quiet,
    Verbose,
    _destination,
    _display,
    app,
)
from .display import error, log_level, setup_logging, short_url
from .errors import CommandFailed, run

_MODEL = "Model"


Provider = Enum("Provider", {name: name for name in PROVIDERS}, type=str)


@app.command()
def extract(
    pages: Annotated[
        Path,
        typer.Argument(
            exists=True,
            dir_okay=False,
            help="Pages saved by crawl or scrape: a .jsonl or .json file. Pages "
            "saved with --html are read best.",
            show_default=False,
        ),
    ],
    schema: Annotated[
        str,
        typer.Option(
            "--schema",
            metavar="FILE.py:CLASS",
            help="The pydantic model to extract, e.g. 'schema.py:Article'.",
            show_default=False,
        ),
    ],
    model: Annotated[
        str,
        typer.Option("--model", "-m", help="Model name.", rich_help_panel=_MODEL),
    ],
    provider: Annotated[
        Provider,
        typer.Option("--provider", "-p", rich_help_panel=_MODEL),
    ] = Provider.openai,
    base_url: Annotated[
        Optional[str],
        typer.Option(
            "--base-url",
            help="Your own server: llama.cpp, vLLM or another OpenAI-compatible "
            "one, or Ollama.",
            rich_help_panel=_MODEL,
        ),
    ] = None,
    api_key: Annotated[
        Optional[str],
        typer.Option(
            "--api-key",
            envvar="ONECRAWLER_API_KEY",
            help="The provider's API key; not needed for a local server.",
            rich_help_panel=_MODEL,
        ),
    ] = None,
    temperature: Annotated[
        Optional[float],
        typer.Option(
            "--temperature",
            help="0 for the same answer every run.",
            rich_help_panel=_MODEL,
        ),
    ] = None,
    model_timeout: Annotated[
        float,
        typer.Option(
            "--timeout",
            "-t",
            min=1,
            metavar="SECONDS",
            help="Give up on a model reply that takes longer than this.",
            rich_help_panel=_MODEL,
        ),
    ] = 120,
    concurrency: Annotated[
        int,
        typer.Option(
            "--concurrency",
            "-c",
            min=1,
            help="Pages sent to the model at once; 1 for a local server with "
            "one slot.",
            rich_help_panel=_MODEL,
        ),
    ] = 2,
    retries: Annotated[
        int,
        typer.Option(
            "--retries",
            min=0,
            help="Times to ask the model again after a reply that does not fit.",
            rich_help_panel=_MODEL,
        ),
    ] = 1,
    content: PageContent = Content.article,
    output: Output = None,
    json_output: JsonOutput = False,
    verbose: Verbose = 0,
    quiet: Quiet = False,
) -> None:
    """Extract structured data from saved pages with a model.

    [dim]onecrawler crawl https://example.com --html -o pages.jsonl
    onecrawler extract pages.jsonl --schema schema.py:Article -m gpt-4o-mini
    -o articles.jsonl[/dim]
    """
    setup_logging(log_level(verbose, quiet))
    llm = LLM(
        model,
        provider=provider.value,
        api_key=api_key,
        base_url=base_url,
        options={"temperature": temperature} if temperature is not None else None,
        timeout=model_timeout,
    )
    settings = Settings(
        llm=llm,
        schema=load_schema(schema),
        content=content.value,
        concurrency=concurrency,
        retries=retries,
    )
    try:
        total = count_pages(pages)
    except (ValueError, json.JSONDecodeError) as exc:
        error(f"{pages} could not be read: {exc}")
        raise CommandFailed() from exc

    sink = _destination(output, json_output)
    display = _display(sink, quiet, verbose)
    failed = 0

    async def go() -> None:
        nonlocal failed
        try:
            with display.track("Extracting", total=total, exact_total=True):
                async with Extractor(settings) as extractor:
                    async with aclosing(extractor.stream(pages)) as records:
                        async for record in records:
                            sink.write(to_json(record))
                            failed += record.get("error") is not None
                            display.advance(_line(record))
        except LLMConfigurationError as exc:
            # The provider refusing the key, model or URL fails every page alike.
            error(str(exc))
            raise CommandFailed() from exc
        except ValueError as exc:
            # A line of the pages file that is not a JSON object.
            error(str(exc))
            raise CommandFailed() from exc
        finally:
            sink.close()
        _finish(sink.count, failed, display, output)

    run(go())


def load_schema(spec: str) -> Type[BaseModel]:
    """Imports the pydantic model ``spec`` names, as ``FILE.py:CLASS`` or
    ``MODULE:CLASS``.

    Raises:
        typer.BadParameter: When it cannot be found or is not a pydantic model.
    """
    where, colon, name = spec.rpartition(":")
    if not colon or not where or not name:
        raise _bad_schema(f"{spec!r} is not FILE.py:CLASS or MODULE:CLASS")

    try:
        module = _import(where)
    except (ImportError, OSError, SyntaxError) as exc:
        raise _bad_schema(f"{where} could not be imported: {exc}") from exc

    model = getattr(module, name, None)
    if not (isinstance(model, type) and issubclass(model, BaseModel)):
        raise _bad_schema(f"{name} in {where} is not a pydantic model")
    return model


def _import(where: str):
    if not where.endswith(".py"):
        return importlib.import_module(where)

    path = Path(where)
    if not path.is_file():
        raise ImportError(f"{path} does not exist")
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bad_schema(message: str) -> typer.BadParameter:
    return typer.BadParameter(message, param_hint="'--schema'")


def count_pages(path: Path) -> int:
    """Counts the pages in a saved file, for the progress bar."""
    if path.suffix.lower() == ".json":
        with path.open(encoding="utf-8") as f:
            pages = json.load(f)
        return len(pages) if isinstance(pages, list) else 1
    with path.open(encoding="utf-8") as f:
        return sum(1 for line in f if line.strip())


def _line(record: dict) -> str:
    url = str(record.get("url") or "(no url)")
    where = short_url(url, url)
    if record.get("error") is not None:
        return f"[red]✗[/] [cyan]{where}[/]  [dim]{record['error']}[/]"
    return f"[green]✓[/] [cyan]{where}[/]"


def _finish(count: int, failed: int, display, output: Optional[Path]) -> None:
    if count == 0:
        error("No pages to extract.")
        raise CommandFailed()

    where = f" → {output}" if output else ""
    extracted = count - failed
    display.success(f"{extracted} of {count} pages extracted{where}")
    if failed:
        display.warning(
            f"{failed} failed; their records say why. -vv shows the model's errors."
        )
    if extracted == 0:
        raise CommandFailed()
