"""The LLM behind GenAI extraction and the navigator, reached through deepharness.

deepharness talks to the provider: its request format, the reply's JSON schema
(``response_format`` for OpenAI-compatible servers, ``responseJsonSchema`` for Gemini),
retries on 429 and 5xx with backoff, and reasoning. This module adds what a scraper
needs on top: the schema said in words as well, for servers that ignore it in the
request, a lenient read of a reply that wraps the JSON in a code fence or prose, and
validation against the caller's Pydantic schema.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Optional, Type

from deepharness import Anthropic, Gemini, Ollama, OpenAI
from deepharness.providers import LLM
from pydantic import BaseModel, ValidationError

from ....settings.llm import LLM as LLMSettings

logger = logging.getLogger(__name__)

_JSON_REPLY = (
    "Reply with one JSON object and nothing else, following this JSON schema:\n{schema}"
)

_FENCED = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

# LLM options that reach the model; deepharness takes no others.
_SENT = ("temperature", "reasoning_effort")


def _json_text(content: str) -> str:
    """The JSON object in a reply, from inside a code fence or surrounding text."""
    fenced = _FENCED.search(content)
    if fenced:
        content = fenced.group(1)
    start, end = content.find("{"), content.rfind("}")
    return content[start : end + 1] if 0 <= start < end else content


def _reply_schema(schema: Type[BaseModel]) -> dict:
    """The JSON schema a reply must follow, without the class name as its title: a model
    told ``"title": "Article"`` often nests its answer under ``"article"``."""
    reply = schema.model_json_schema()
    reply.pop("title", None)
    return reply


def _validate(schema: Type[BaseModel], text: str) -> BaseModel:
    """``text`` as an instance of ``schema``, read from inside a single key the model
    wrapped it in, such as ``{"article": {...}}``, when it does not fit as it is."""
    try:
        return schema.model_validate_json(text)
    except ValidationError as error:
        try:
            data = json.loads(text)
        except ValueError:
            raise error from None
        if not (isinstance(data, dict) and len(data) == 1):
            raise
        (inner,) = data.values()
        if not isinstance(inner, dict):
            raise
        return schema.model_validate(inner)


class ModelManager:
    """One model, asked for a reply that fits a Pydantic schema."""

    def __init__(
        self,
        schema: Optional[Type[BaseModel]],
        model_provider: str,
        model_name: str,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        provider_kwargs: Optional[dict[str, Any]] = None,
        timeout: Optional[float] = None,
        think: bool = False,
    ) -> None:
        self.schema = schema
        self.model_provider = model_provider.lower()
        self.model_name = model_name
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.think = think
        self.provider_kwargs = provider_kwargs or {}
        self.model: LLM = self._build_model()

    @classmethod
    def from_llm(
        cls, llm: LLMSettings, schema: Optional[Type[BaseModel]] = None
    ) -> "ModelManager":
        """The model ``llm`` names, asked for replies that fit ``schema``."""
        return cls(
            schema=schema,
            model_provider=llm.provider,
            model_name=llm.name,
            api_key=llm.api_key,
            base_url=llm.base_url,
            provider_kwargs=llm.options,
            timeout=llm.timeout,
            think=llm.think,
        )

    def _build_model(self) -> LLM:
        provider = self.model_provider
        options = self._options()
        if self.timeout:
            options["timeout"] = self.timeout

        if provider == "ollama":
            # Ollama's OpenAI-compatible endpoint lives under /v1.
            base_url = (self.base_url or "http://localhost:11434").rstrip("/")
            if not base_url.endswith("/v1"):
                base_url += "/v1"
            return Ollama(self.model_name, base_url=base_url, **options)

        if provider in {"gemini", "google"}:
            self._leave_out_unsent(options, "Gemini")
            return Gemini(self.model_name, self.api_key, **options)

        if provider == "anthropic":
            self._leave_out_unsent(options, "Anthropic")
            return Anthropic(self.model_name, self.api_key, **options)

        if provider == "openai":
            # A custom base_url means an OpenAI-compatible server (llama.cpp,
            # vLLM, LM Studio, ...), which is typically keyless. Only require a
            # key when targeting the real api.openai.com default.
            if not (self.api_key or self.base_url or os.environ.get("OPENAI_API_KEY")):
                raise ValueError(
                    "api_key is required for OpenAI: pass LLM(api_key=...) or set "
                    "ONECRAWLER_API_KEY. Set base_url to use a "
                    "keyless OpenAI-compatible server (e.g. llama.cpp, vLLM)."
                )
            return OpenAI(
                self.model_name, self.api_key, base_url=self.base_url, **options
            )

        raise ValueError(f"Unsupported provider: {self.model_provider}")

    def _leave_out_unsent(self, options: dict[str, Any], name: str) -> None:
        """Warns of the settings a provider with its own API takes no part of."""
        if self.base_url:
            logger.warning("base_url is not used with %s", name)
        if options.pop("temperature", None) is not None:
            logger.warning("temperature is not sent to %s", name)

    def _options(self) -> dict[str, Any]:
        unsent = sorted(set(self.provider_kwargs) - set(_SENT))
        if unsent:
            logger.warning(
                "LLM options %s are not sent; only %s are", unsent, ", ".join(_SENT)
            )
        options = {
            k: self.provider_kwargs[k] for k in _SENT if k in self.provider_kwargs
        }
        if self.think and "reasoning_effort" not in options:
            options["reasoning_effort"] = "medium"
        return options

    async def generate(
        self,
        prompt: str,
        schema: Optional[Type[BaseModel]] = None,
        system: Optional[str] = None,
    ) -> Any:
        """The model's reply to ``prompt``: an instance of ``schema``, or its text when
        there is no schema.

        Raises:
            TimeoutError: When the call takes longer than ``timeout``.
            pydantic.ValidationError: When the reply does not fit ``schema``.
            deepharness.errors.ProviderError: When the provider refuses the request,
                or fails after deepharness's own retries.
        """
        schema = schema or self.schema
        reply_schema = _reply_schema(schema) if schema is not None else None
        if reply_schema is not None:
            note = _JSON_REPLY.format(schema=json.dumps(reply_schema))
            system = f"{system}\n\n{note}" if system else note

        messages = [{"role": "user", "content": prompt}]
        if system:
            messages.insert(0, {"role": "system", "content": system})

        call = self.model.agenerate(messages, output_schema=reply_schema)
        # deepharness's timeout bounds each request; this bounds the call with its
        # retries, so a model that keeps failing slowly is still given up on.
        response = await (
            asyncio.wait_for(call, self.timeout) if self.timeout else call
        )
        if not response.content:
            raise RuntimeError(
                f"The model returned no text (finish reason: {response.finish_reason})"
            )
        if schema is None:
            return response.content
        return _validate(schema, _json_text(response.content))

    async def close(self) -> None:
        await self.model.aclose()

    async def __aenter__(self) -> "ModelManager":
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()


LLMManager = ModelManager
