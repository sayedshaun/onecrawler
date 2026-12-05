from dataclasses import dataclass
from enum import Enum
from typing import Any, Literal, Optional, Type

from pydantic import BaseModel


class LLMProvider(str, Enum):
    """AI service provider for GenAI-based content extraction.

    Subclasses ``str``, so it's interchangeable with the plain string values
    (``"google"``, ``"openai"``, ``"ollama"``) this has always accepted.
    """

    GOOGLE = "google"
    OPENAI = "openai"
    OLLAMA = "ollama"


@dataclass
class LLMSettings:
    """Configuration for Generative AI providers and models.

    Calls go through deepharness, which retries a 429 or 5xx response with
    backoff. Ollama is reached through its OpenAI-compatible endpoint, which
    ignores ``num_ctx``: set a larger context on the Ollama model or server.

    Attributes:
        provider (Literal["google", "openai", "ollama"]): The AI service provider.
            Use "openai" with a custom ``base_url`` to target any
            OpenAI-compatible server (llama.cpp, vLLM, LM Studio, LocalAI, ...);
            ``api_key`` is optional for those keyless endpoints.
        model_name (str): The name of the specific model to use (e.g., "gemini-1.5-flash").
        api_key (Optional[str]): API key for the provider. Required for the real
            OpenAI/Gemini endpoints; optional when ``base_url`` points at a
            keyless OpenAI-compatible server.
        output_schema (Optional[Type[BaseModel]]): Pydantic model for structured output.
        base_url (Optional[str]): Base URL for Ollama, an OpenAI-compatible
            server, or any custom endpoint.
        provider_kwargs (Optional[dict[str, Any]]): ``temperature`` and
            ``reasoning_effort`` (``"low"``, ``"medium"`` or ``"high"``). Other keys
            are not sent, and a warning names them.
        timeout (Optional[float]): Seconds for one model call, retries on 429 and
            5xx errors included. ``None`` sets no limit.
        think (bool): Whether to ask a reasoning model to think first: a
            ``reasoning_effort`` of ``"medium"`` unless ``provider_kwargs`` sets
            one. The reasoning stays apart from the reply.
    """

    provider: Literal["google", "openai", "ollama"]
    model_name: str
    api_key: Optional[str] = None
    output_schema: Optional[Type[BaseModel]] = None
    base_url: Optional[str] = None
    provider_kwargs: Optional[dict[str, Any]] = None
    timeout: Optional[float] = None
    think: bool = False
