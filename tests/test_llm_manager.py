"""ModelManager: the deepharness provider it builds, and how it asks for and reads a
structured reply."""

import asyncio
import logging

import pytest
from deepharness import Anthropic, Gemini, Ollama, OpenAI
from deepharness.providers import CompletionResponse
from pydantic import BaseModel, ValidationError

from onecrawler.crawler.scraper.genai.model import ModelManager


class Output(BaseModel):
    title: str


class FakeLLM:
    """Records the messages sent and answers with ``reply``."""

    def __init__(self, reply: str = '{"title": "Hello"}', delay: float = 0):
        self.reply = reply
        self.delay = delay
        self.sent = []

    async def agenerate(self, messages, *, tools=None, output_schema=None):
        self.sent.append(messages)
        self.output_schema = output_schema
        await asyncio.sleep(self.delay)
        return CompletionResponse(content=self.reply)

    async def aclose(self):
        self.closed = True


def _manager(llm: FakeLLM, **kwargs) -> ModelManager:
    manager = ModelManager(
        schema=Output, model_provider="openai", model_name="m", base_url="http://x/v1"
    )
    for name, value in kwargs.items():
        setattr(manager, name, value)
    manager.model = llm
    return manager


class TestProviders:
    def test_openai_compatible_server_needs_no_key(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        manager = ModelManager(None, "openai", "local", base_url="http://x:8080/v1")

        assert isinstance(manager.model, OpenAI)
        assert not manager.model._http._config["headers"]

    def test_openai_without_key_or_server_is_refused(self, monkeypatch):
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        with pytest.raises(ValueError, match="api_key is required"):
            ModelManager(None, "openai", "gpt-4o-mini")

    @pytest.mark.parametrize("provider", ["google", "gemini"])
    def test_google_is_gemini(self, provider):
        manager = ModelManager(None, provider, "gemini-2.5-flash", api_key="k")

        assert isinstance(manager.model, Gemini)

    def test_anthropic_is_claude(self):
        manager = ModelManager(None, "anthropic", "claude-haiku-5-5", api_key="k")

        assert isinstance(manager.model, Anthropic)
        assert manager.model._http._config["headers"]["x-api-key"] == "k"

    def test_anthropic_names_the_settings_it_does_not_take(self, caplog):
        with caplog.at_level(logging.WARNING):
            ModelManager(
                None,
                "anthropic",
                "claude-haiku-5-5",
                api_key="k",
                base_url="http://x",
                provider_kwargs={"temperature": 0},
            )

        assert "base_url is not used with Anthropic" in caplog.text
        assert "temperature is not sent to Anthropic" in caplog.text

    @pytest.mark.parametrize(
        "base_url", [None, "http://localhost:11434", "http://localhost:11434/v1"]
    )
    def test_ollama_is_reached_on_its_openai_endpoint(self, base_url):
        manager = ModelManager(None, "ollama", "qwen3", base_url=base_url)

        assert isinstance(manager.model, Ollama)
        assert manager.model._http._config["base_url"] == "http://localhost:11434/v1"

    def test_unknown_provider_is_refused(self):
        with pytest.raises(ValueError, match="Unsupported provider"):
            ModelManager(None, "nope", "m")


class TestOptions:
    def test_temperature_and_reasoning_effort_reach_the_model(self):
        manager = ModelManager(
            None,
            "openai",
            "m",
            base_url="http://x/v1",
            provider_kwargs={"temperature": 0, "reasoning_effort": "high"},
        )

        assert manager.model._temperature == 0
        assert manager.model._reasoning_effort == "high"

    def test_timeout_reaches_the_provider(self):
        manager = ModelManager(None, "openai", "m", base_url="http://x/v1", timeout=7)

        assert manager.model._http._config["timeout"] == 7

    def test_think_asks_for_reasoning(self):
        manager = ModelManager(None, "openai", "m", base_url="http://x/v1", think=True)

        assert manager.model._reasoning_effort == "medium"

    def test_other_options_are_named_as_not_sent(self, caplog):
        with caplog.at_level(logging.WARNING):
            ModelManager(
                None,
                "openai",
                "m",
                base_url="http://x/v1",
                provider_kwargs={"top_p": 1},
            )

        assert "['top_p'] are not sent" in caplog.text


class TestGenerate:
    async def test_the_rules_and_the_json_format_go_in_the_system_message(self):
        llm = FakeLLM()

        result = await _manager(llm).generate("the page", system="the rules")

        system, user = llm.sent[0]
        assert system["role"] == "system"
        assert system["content"].startswith("the rules\n\nReply with one JSON object")
        assert '"title"' in system["content"]
        assert user == {"role": "user", "content": "the page"}
        assert result == Output(title="Hello")

    @pytest.mark.parametrize(
        "reply",
        [
            '```json\n{"title": "Hello"}\n```',
            'Here it is:\n{"title": "Hello"}\nDone.',
        ],
    )
    async def test_json_wrapped_in_text_is_read(self, reply):
        assert await _manager(FakeLLM(reply)).generate("p") == Output(title="Hello")

    async def test_a_reply_wrapped_in_one_key_is_read_from_inside_it(self):
        reply = '{"output": {"title": "Hello"}}'

        assert await _manager(FakeLLM(reply)).generate("p") == Output(title="Hello")

    async def test_the_schema_is_sent_without_the_class_name_as_its_title(self):
        llm = FakeLLM()

        await _manager(llm).generate("p")

        assert '"Output"' not in llm.sent[0][0]["content"]
        assert "title" not in llm.output_schema
        assert llm.output_schema["properties"] == {
            "title": {"title": "Title", "type": "string"}
        }

    async def test_without_a_schema_no_output_schema_is_sent(self):
        llm = FakeLLM("plain words")

        await _manager(llm, schema=None).generate("p")

        assert llm.output_schema is None

    async def test_a_reply_that_does_not_fit_the_schema_is_an_error(self):
        with pytest.raises(ValidationError):
            await _manager(FakeLLM('{"name": "x"}')).generate("p")

    async def test_no_text_is_an_error(self):
        with pytest.raises(RuntimeError, match="no text"):
            await _manager(FakeLLM("")).generate("p")

    async def test_a_call_longer_than_the_timeout_is_given_up(self):
        manager = _manager(FakeLLM(delay=1), timeout=0.01)

        with pytest.raises(TimeoutError):
            await manager.generate("p")

    async def test_without_a_schema_the_text_comes_back(self):
        manager = _manager(FakeLLM("plain words"), schema=None)

        assert await manager.generate("p") == "plain words"
