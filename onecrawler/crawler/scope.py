"""Which pages a crawl visits: the arguments ``run()`` and ``stream()`` take."""

import sys
from typing import List, Optional

from ..settings.navigator import Navigator

FOLLOW = ("site", "page")


class _DefaultCap(int):
    """The cap a crawl keeps when no ``max_pages`` is given: an int of its own, so a
    ``50`` passed on purpose can be told apart from it."""


# Pages a crawl keeps when no max_pages is given, and the cap that means none.
DEFAULT_MAX_PAGES = _DefaultCap(50)
NO_LIMIT = sys.maxsize


def check_scope(
    max_pages: Optional[int],
    follow: str,
    navigator: Optional[Navigator] = None,
    include_urls: Optional[List[str]] = None,
    exclude_urls: Optional[List[str]] = None,
) -> int:
    """Checks a crawl's arguments, before any page loads, and returns its page cap.

    ``max_pages`` None means no cap. Left at its default it is 50, or no cap when
    ``navigator`` names a page range, since the range already says where to stop.

    Raises:
        ValueError: When an argument cannot work, with what would.
    """
    if follow not in FOLLOW:
        raise ValueError(f'follow must be "site" or "page", got {follow!r}')
    for name, patterns in (
        ("include_urls", include_urls),
        ("exclude_urls", exclude_urls),
    ):
        if isinstance(patterns, str):
            raise ValueError(
                f"{name} must be a list of patterns, such as [{patterns!r}]"
            )
    if max_pages is None:
        return NO_LIMIT
    if max_pages is DEFAULT_MAX_PAGES:
        return NO_LIMIT if navigator and navigator.pages else int(max_pages)
    if max_pages < 0:
        raise ValueError(f"max_pages must be >= 0, got {max_pages}")
    return max_pages
