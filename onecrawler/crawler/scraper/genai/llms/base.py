from abc import ABC, abstractmethod
from typing import Optional, Type, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class BaseLLM(ABC):
    @abstractmethod
    async def generate(
        self,
        prompt: str,
        schema: Optional[Type[T]] = None,
        system: Optional[str] = None,
    ) -> T | str:
        pass

    @abstractmethod
    async def close(self) -> None:
        pass
