from dataclasses import dataclass
from typing import Optional, Tuple

from .llm import LLM


@dataclass(kw_only=True)
class Navigator:
    """Lets the LLM plan a crawl's listing pages.

    The model is asked, once per kind of listing page, which links are the items to
    keep, which link is the next page, which control loads more, and which links lead
    to more of the list; the crawl then follows that plan without it.

    Attributes:
        llm (LLM): The model that plans. It may differ from ``Settings.llm``: a
            small model plans well, while filling a schema may want a larger one.
        pages (Optional[Tuple[int, int]]): Keep only the items on these pages of the
            start list, first and last included: ``(10, 15)``. Pages are counted
            along the next-page link and "load more" clicks. The crawl then stops at
            the last page, so ``max_pages`` sets no cap unless given.
        max_load_more (int): Clicks, at most, on a list's "load more" control.
    """

    llm: LLM
    pages: Optional[Tuple[int, int]] = None
    max_load_more: int = 20

    def __post_init__(self):
        if not isinstance(self.llm, LLM):
            raise TypeError(
                f"llm must be an LLM, such as LLM('gpt-4o-mini'), got {self.llm!r}"
            )
        if self.pages is not None:
            first, last = self.pages
            if first < 1:
                raise ValueError(f"pages count from 1, got {self.pages!r}")
            if first > last:
                raise ValueError(
                    "pages must run from low to high, such as (10, 15), "
                    f"got {self.pages!r}"
                )
        if self.max_load_more < 0:
            raise ValueError(f"max_load_more must be >= 0, got {self.max_load_more}")
