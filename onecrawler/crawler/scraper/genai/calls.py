"""One structured LLM call, with the failures every caller must treat alike."""

import logging
from typing import Any, Optional, Type

import httpx
from pydantic import BaseModel

from .model import ModelManager

logger = logging.getLogger(__name__)

# Statuses no retry can fix: a wrong key, a key without access, a wrong model or URL.
_CONFIGURATION_STATUSES = {401, 403, 404}


class LLMConfigurationError(RuntimeError):
    """The LLM provider refused the request in a way no retry can fix.

    Raised instead of skipping the page: every other page would fail the same way, so
    a crawl should stop and say why rather than finish with no results.
    """


async def ask(
    llm: ModelManager, prompt: str, schema: Type[BaseModel], system: str
) -> Optional[Any]:
    """Returns the model's structured reply, or None when this one call failed.

    Raises:
        LLMConfigurationError: When the provider refuses the credentials, model or URL.
    """
    try:
        return await llm.generate(prompt, schema=schema, system=system)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in _CONFIGURATION_STATUSES:
            raise LLMConfigurationError(
                f"The LLM provider refused the request with {status} "
                f"{exc.response.reason_phrase}; check api_key, model_name and "
                "base_url"
            ) from exc
        logger.warning("LLM call failed: %s", exc)
        return None
    except Exception as exc:
        logger.warning("LLM call failed: [%s] %s", type(exc).__name__, exc)
        logger.debug("LLM call failure detail", exc_info=True)
        return None
