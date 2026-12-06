import os
from dataclasses import KW_ONLY, dataclass
from typing import Any, Literal, Optional

PROVIDERS = ("openai", "google", "ollama", "anthropic")

# Read when no api_key is given, so a key need not be written into code.
API_KEY_VARIABLE = "ONECRAWLER_API_KEY"


@dataclass
class LLM:
    """A language model, set once and shared by every feature that needs one.

    Attributes:
        name (str): The model name the server knows, such as ``"gpt-4o-mini"``.
        base_url (Optional[str]): The server. Any OpenAI-compatible URL works with
            the ``"openai"`` provider: llama.cpp, vLLM, LM Studio, z.ai and others.
        api_key (Optional[str]): The key; falls back to the ``ONECRAWLER_API_KEY``
            environment variable. A keyless server needs none.
        provider (Literal["openai", "google", "ollama", "anthropic"]): How to talk to
            the server.
        timeout (Optional[float]): Seconds for one call, retries on 429 and 5xx
            errors included. ``None`` sets no limit.
        think (bool): Whether to ask a reasoning model to think first.
        options (Optional[dict[str, Any]]): Sent with every call:
            ``temperature`` and ``reasoning_effort``.
    """

    name: str
    _: KW_ONLY
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    provider: Literal["openai", "google", "ollama", "anthropic"] = "openai"
    timeout: Optional[float] = 120
    think: bool = False
    options: Optional[dict[str, Any]] = None

    def __post_init__(self):
        if not self.name:
            raise ValueError("LLM needs a model name, such as LLM('gpt-4o-mini')")
        if self.provider not in PROVIDERS:
            raise ValueError(
                f"provider must be one of {PROVIDERS}, got {self.provider!r}"
            )
        if self.timeout is not None and self.timeout <= 0:
            raise ValueError(f"timeout must be > 0 seconds, got {self.timeout}")
        if self.api_key is None:
            self.api_key = os.environ.get(API_KEY_VARIABLE)
