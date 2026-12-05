"""AI navigation: the model plans how to crawl each kind of listing page, once."""

from .navigator import Navigator, Visit, page_url, url_shape
from .plan import NavigationPlan

__all__ = ["NavigationPlan", "Navigator", "Visit", "page_url", "url_shape"]
