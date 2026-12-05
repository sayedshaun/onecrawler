"""``onecrawler extract``: loading the schema, saving records, and exit status."""

import json
from unittest.mock import patch

import pytest
import typer
from pydantic import BaseModel
from typer.testing import CliRunner

from onecrawler import LLMConfigurationError
from onecrawler.cli import app
from onecrawler.cli import extract as cli

runner = CliRunner()

SCHEMA = """
from pydantic import BaseModel

class Article(BaseModel):
    title: str

NOT_A_MODEL = 1
"""


class FakeExtractor:
    """Stands in for Extractor: one record per page, failing pages named in fail."""

    fail: set = set()
    error: Exception = None
    seen = None

    def __init__(self, settings, concurrency, max_retries):
        FakeExtractor.seen = (settings, concurrency, max_retries)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def stream(self, pages):
        if FakeExtractor.error is not None:
            raise FakeExtractor.error
        schema = FakeExtractor.seen[0].output_schema
        for line in filter(str.strip, pages.read_text().splitlines()):
            url = json.loads(line)["url"]
            if url in FakeExtractor.fail:
                yield {"url": url, "error": "the model gave no usable answer"}
            else:
                yield {"url": url, "result": schema(title=url)}


@pytest.fixture(autouse=True)
def fake_extractor():
    FakeExtractor.fail, FakeExtractor.error = set(), None
    with patch.object(cli, "Extractor", FakeExtractor):
        yield


@pytest.fixture
def files(tmp_path):
    (tmp_path / "schema.py").write_text(SCHEMA)
    pages = tmp_path / "pages.jsonl"
    pages.write_text('{"url": "a", "text": "x"}\n\n{"url": "b", "text": "y"}\n')
    return tmp_path


def invoke(files, *args):
    return runner.invoke(
        app,
        [
            "extract",
            str(files / "pages.jsonl"),
            "--schema",
            f"{files / 'schema.py'}:Article",
            "-m",
            "m",
            *args,
        ],
    )


class TestExtract:
    def test_saves_one_record_per_page(self, files):
        out = files / "out.jsonl"

        result = invoke(files, "-o", str(out))

        assert result.exit_code == 0, result.output
        assert [json.loads(line) for line in out.read_text().splitlines()] == [
            {"url": "a", "result": {"title": "a"}},
            {"url": "b", "result": {"title": "b"}},
        ]
        assert "2 of 2 pages extracted" in result.output

    def test_passes_the_model_options_on(self, files):
        invoke(
            files,
            "-p",
            "ollama",
            "--base-url",
            "http://localhost:11434",
            "--temperature",
            "0",
            "-c",
            "1",
            "--retries",
            "3",
        )

        settings, concurrency, retries = FakeExtractor.seen
        assert settings.provider == "ollama"
        assert settings.base_url == "http://localhost:11434"
        assert settings.provider_kwargs == {"temperature": 0.0}
        assert settings.output_schema.__name__ == "Article"
        assert (concurrency, retries) == (1, 3)

    def test_failed_pages_are_saved_with_a_warning(self, files):
        FakeExtractor.fail = {"b"}

        result = invoke(files, "--json")

        assert result.exit_code == 0
        assert '"error": "the model gave no usable answer"' in result.output
        assert "1 of 2 pages extracted" in result.output
        assert "1 failed" in result.output

    def test_nothing_extracted_is_a_failure(self, files):
        FakeExtractor.fail = {"a", "b"}

        assert invoke(files).exit_code == 1

    def test_a_refused_key_stops_with_its_reason(self, files):
        FakeExtractor.error = LLMConfigurationError("401 Unauthorized; check api_key")

        result = invoke(files)

        assert result.exit_code == 1
        assert "401 Unauthorized" in result.output

    def test_a_broken_pages_file_is_named(self, files):
        FakeExtractor.error = ValueError("pages.jsonl:2 is not valid JSON")

        result = invoke(files)

        assert result.exit_code == 1
        assert "pages.jsonl:2" in result.output


class TestLoadSchema:
    def test_loads_a_model_from_a_file(self, files):
        assert cli.load_schema(f"{files / 'schema.py'}:Article").__name__ == "Article"

    def test_loads_a_model_from_a_module(self):
        assert cli.load_schema("pydantic:BaseModel") is BaseModel

    @pytest.mark.parametrize(
        "spec, message",
        [
            ("Article", "is not FILE.py:CLASS"),
            ("missing.py:Article", "could not be imported"),
            ("{dir}/schema.py:NOT_A_MODEL", "is not a pydantic model"),
            ("{dir}/schema.py:Nope", "is not a pydantic model"),
        ],
    )
    def test_names_what_is_wrong(self, files, spec, message):
        with pytest.raises(typer.BadParameter, match=message):
            cli.load_schema(spec.format(dir=files))
