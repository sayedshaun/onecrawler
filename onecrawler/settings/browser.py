from dataclasses import dataclass, field

WAIT_UNTIL = ("commit", "domcontentloaded", "load", "networkidle")

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/122.0.0.0 Safari/537.36"
)


@dataclass(kw_only=True)
class Browser:
    """How the browser loads a page.

    Attributes:
        headless (bool): Whether to hide the browser window.
        human (bool): Whether to scroll, pause and move the mouse like a person,
            which loads lazy and infinite lists.
        wait_until (str): The load event a page load waits for: ``"commit"``,
            ``"domcontentloaded"``, ``"load"`` or ``"networkidle"``.
        settle (float): Seconds to wait after the load for scripts to finish, so
            prices and listings that a page fills in with JavaScript are there. ``0``
            skips the wait, which is faster on static sites.
        user_agent (str | None): The user agent string.
        locale (str): The browser's locale, such as ``"en-US"``.
        timezone (str | None): The timezone, such as ``"Europe/Berlin"``.
            ``None`` uses the machine's own.
        headers (dict[str, str] | None): HTTP headers sent with every request.
        viewport (dict[str, int] | None): The page size in pixels.
        args (list[str]): Command-line arguments for Chromium.
        channel (str | None): A browser channel instead of the bundled Chromium,
            such as ``"chrome"`` or ``"msedge"``.
        executable_path (str | None): A browser executable instead of the bundled
            Chromium.
        storage_state (str | None): A Playwright storage-state file with cookies
            and local storage, for pages behind a login. Keep it private.
    """

    headless: bool = True
    human: bool = False
    wait_until: str = "domcontentloaded"
    settle: float = 1.5
    user_agent: str | None = DEFAULT_USER_AGENT
    locale: str = "en-US"
    timezone: str | None = None
    headers: dict[str, str] | None = None
    viewport: dict[str, int] | None = field(
        default_factory=lambda: {"width": 1366, "height": 768}
    )
    args: list[str] = field(
        default_factory=lambda: [
            "--no-sandbox",
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
        ]
    )
    channel: str | None = None
    executable_path: str | None = None
    storage_state: str | None = None

    def __post_init__(self):
        if self.wait_until not in WAIT_UNTIL:
            raise ValueError(
                f"wait_until must be one of {WAIT_UNTIL}, got {self.wait_until!r}"
            )
        if self.settle < 0:
            raise ValueError(f"settle must be >= 0 seconds, got {self.settle}")
        if self.settle > 60:
            raise ValueError(
                f"settle is in seconds; {self.settle} is over a minute "
                "(any value over 60)"
            )
