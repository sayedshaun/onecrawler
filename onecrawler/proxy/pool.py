import logging
import random
import time
from typing import Callable, Dict, List, Literal, Optional

from ..settings.proxy import ProxyRotationMethod, ProxySettings

logger = logging.getLogger(__name__)

# Failures in a row after which a proxy is benched, and for how long.
MAX_FAILURES = 3
BENCH_SECONDS = 60.0


class ProxyPool:
    """A pool of proxy servers with rotation support.

    A proxy that fails ``max_failures`` times in a row is benched: left out of the
    rotation for ``bench_seconds``, then tried again. A dead or blocked proxy would
    otherwise fail every page it is given for the whole crawl.

    Attributes:
        proxies (List[ProxySettings]): The list of proxy configurations in the pool.
        strategy (Literal["round_robin", "random"]): The strategy for selecting the next proxy.
    """

    def __init__(
        self,
        proxies: Optional[List[ProxySettings]] = None,
        strategy: Literal["round_robin", "random"] = "round_robin",
        max_failures: int = MAX_FAILURES,
        bench_seconds: float = BENCH_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ):
        """Initializes the ProxyPool.

        Args:
            proxies (Optional[List[ProxySettings]]): Initial list of proxies.
            strategy (Literal["round_robin", "random"]): Rotation strategy to use.
            max_failures (int): Failures in a row that bench a proxy.
            bench_seconds (float): How long a benched proxy is left out.
            clock (Callable[[], float]): Monotonic seconds; replaced in tests.

        Raises:
            ValueError: If an invalid strategy is provided.
        """
        self.proxies = proxies or []
        self.strategy = strategy
        self.max_failures = max_failures
        self.bench_seconds = bench_seconds
        self._clock = clock
        self._turn = 0
        self._failures: Dict[int, int] = {}
        self._benched_until: Dict[int, float] = {}
        self._warned_all_benched = False

        if self.strategy not in (
            ProxyRotationMethod.ROUND_ROBIN,
            ProxyRotationMethod.RANDOM,
        ):
            raise ValueError("proxy_rotation must be 'round_robin' or 'random'")

    def next(self) -> Optional[ProxySettings]:
        """Returns the next proxy from the pool based on the rotation strategy, skipping
        benched ones.

        When every proxy is benched, the one due back soonest is returned rather than
        none, so the crawl goes on and finds out whether it works again.

        Returns:
            Optional[ProxySettings]: The next proxy configuration, or None if the pool is empty.
        """
        if not self.proxies:
            return None

        usable = [i for i in range(len(self.proxies)) if not self._benched(i)]
        if not usable:
            if not self._warned_all_benched:
                logger.warning("Every proxy is failing; trying them again early")
                self._warned_all_benched = True
            soonest = min(self._benched_until, key=self._benched_until.get)
            return self.proxies[soonest]
        self._warned_all_benched = False

        if self.strategy == ProxyRotationMethod.RANDOM:
            return self.proxies[random.choice(usable)]

        for _ in range(len(self.proxies)):
            index = self._turn
            self._turn = (self._turn + 1) % len(self.proxies)
            if index in usable:
                return self.proxies[index]
        return self.proxies[usable[0]]  # unreachable: usable is not empty

    def succeeded(self, proxy: Optional[ProxySettings]) -> None:
        """Records a request through ``proxy`` that worked."""
        index = self._index(proxy)
        if index is not None:
            self._failures.pop(index, None)
            self._benched_until.pop(index, None)

    def failed(self, proxy: Optional[ProxySettings]) -> None:
        """Records a request through ``proxy`` that failed; benches it after
        ``max_failures`` failures in a row."""
        index = self._index(proxy)
        if index is None or len(self.proxies) < 2:
            # With one proxy there is nothing to rotate to.
            return
        self._failures[index] = self._failures.get(index, 0) + 1
        if self._failures[index] >= self.max_failures:
            self._failures.pop(index)
            self._benched_until[index] = self._clock() + self.bench_seconds
            logger.warning(
                "Proxy %s failed %d times in a row; leaving it out for %.0f s",
                proxy.server,
                self.max_failures,
                self.bench_seconds,
            )

    def _benched(self, index: int) -> bool:
        until = self._benched_until.get(index)
        if until is None:
            return False
        if self._clock() >= until:
            del self._benched_until[index]
            return False
        return True

    def _index(self, proxy: Optional[ProxySettings]) -> Optional[int]:
        # By identity: two entries with the same server are still two slots.
        return next((i for i, p in enumerate(self.proxies) if p is proxy), None)
