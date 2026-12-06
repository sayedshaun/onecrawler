"""``onecrawler extract``: loading the schema, saving records, and exit status."""

import json
from typing import ClassVar
from unittest.mock import patch

import pytest
import typer
from pydantic import BaseModel
from typer.testing import CliRunner

from onecrawler import LLMConfigurationError
from onecrawler.cli import app
from onecrawler.cli import extract as cli
from onecrawler.crawler.scraper.reader import NO_ANSWER, new_result

runner = CliRunner()

SCHEMA = """
from pydantic import BaseModel

class Article(BaseModel):
    title: str

NOT_A_MODEL = 1
"""


class FakeExtractor:
    """Stands in for Extractor: one record per page, failing pages named in fail."""

    fail: ClassVar[set] = set()
    error: Exception = None
    seen = None

    def __init__(self, settings):
        FakeExtractor.seen = settings

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def stream(self, pages):
        if FakeExtractor.error is not None:
            raise FakeExtractor.error
        schema = FakeExtractor.seen.schema
        for line in filter(str.strip, pages.read_text().splitlines()):
            url = json.loads(line)["url"]
            if url in FakeExtractor.fail:
                yield new_result(url, error=NO_ANSWER)
            else:
                yield new_result(url, data=schema(title=url))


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
            new_result("a", data={"title": "a"}),
            new_result("b", data={"title": "b"}),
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

        settings = FakeExtractor.seen
        assert settings.llm.name == "m"
        assert settings.llm.provider == "ollama"
        assert settings.llm.base_url == "http://localhost:11434"
        assert settings.llm.options == {"temperature": 0.0}
        assert settings.schema.__name__ == "Article"
        assert settings.content == "article"
        assert (settings.concurrency, settings.retries) == (1, 3)

    def test_defaults(self, files):
        invoke(files)

        settings = FakeExtractor.seen
        assert settings.llm.provider == "openai"
        assert settings.llm.options is None
        assert (settings.concurrency, settings.retries) == (2, 1)
        assert settings.llm.timeout == 120

    def test_content_and_model_timeout_are_passed_on(self, files):
        invoke(files, "--content", "page", "-t", "60")

        assert FakeExtractor.seen.content == "page"
        assert FakeExtractor.seen.llm.timeout == 60

    def test_retries_can_be_none(self, files):
        assert invoke(files, "--retries", "0").exit_code == 0
        assert FakeExtractor.seen.retries == 0

    def test_retries_cannot_be_negative(self, files):
        assert invoke(files, "--retries", "-1").exit_code == 2

    def test_failed_pages_are_saved_with_a_warning(self, files):
        FakeExtractor.fail = {"b"}

        result = invoke(files, "--json")

        assert result.exit_code == 0
        assert json.dumps(NO_ANSWER) in result.output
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
