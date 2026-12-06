from dataclasses import dataclass
from typing import Dict, Optional
from urllib.parse import unquote, urlsplit


@dataclass(frozen=True)
class Proxy:
    """One proxy server, read from a URL such as ``http://user:pass@host:8080``.

    Attributes:
        url (str): The URL as given, credentials included.
        server (str): The URL without credentials, as Playwright takes it.
        username (Optional[str]): The decoded user name, if any.
        password (Optional[str]): The decoded password, if any.
    """

    url: str
    server: str
    username: Optional[str] = None
    password: Optional[str] = None

    @classmethod
    def from_url(cls, url: str) -> "Proxy":
        """Reads a proxy URL; a user name or password holding ``@`` or ``:`` must be
        percent-encoded in it, as in any URL.

        Raises:
            ValueError: If the URL has no scheme or no host.
        """
        parts = urlsplit(url)
        if not parts.scheme or not parts.hostname:
            raise ValueError(
                f"a proxy must be a URL such as 'http://host:8080', got {url!r}"
            )
        server = f"{parts.scheme}://{parts.hostname}"
        if parts.port:
            server += f":{parts.port}"
        return cls(
            url=url,
            server=server,
            username=unquote(parts.username) if parts.username else None,
            password=unquote(parts.password) if parts.password else None,
        )

    def as_playwright(self) -> Dict[str, str]:
        """The proxy as Playwright's ``proxy`` argument takes it."""
        proxy = {"server": self.server}
        if self.username:
            proxy["username"] = self.username
        if self.password:
            proxy["password"] = self.password
        return proxy

    def as_requests_proxies(self) -> Dict[str, str]:
        """The proxy as an HTTP client's ``proxies`` mapping takes it."""
        return {"http": self.url, "https": self.url}
