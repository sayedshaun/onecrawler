"""ProxyPool: rotation, and leaving out a proxy that keeps failing."""

import logging

from onecrawler.proxy.pool import ProxyPool
from onecrawler.settings.proxy import ProxySettings


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _pool(count=3, **kwargs):
    proxies = [
        ProxySettings(server=f"http://proxy-{n}.test:8080") for n in range(count)
    ]
    return proxies, ProxyPool(proxies, clock=kwargs.pop("clock", Clock()), **kwargs)


class TestBenching:
    def test_a_proxy_failing_three_times_in_a_row_is_left_out(self):
        (a, b, c), pool = _pool()
        for _ in range(3):
            pool.failed(b)

        assert [pool.next() for _ in range(4)] == [a, c, a, c]

    def test_a_success_between_failures_starts_the_count_again(self):
        (a, b, c), pool = _pool()
        pool.failed(b)
        pool.failed(b)
        pool.succeeded(b)
        pool.failed(b)

        assert [pool.next() for _ in range(3)] == [a, b, c]

    def test_a_benched_proxy_comes_back_after_its_time(self):
        clock = Clock()
        (a, b, c), pool = _pool(clock=clock, bench_seconds=60)
        for _ in range(3):
            pool.failed(b)

        clock.now = 61

        assert [pool.next() for _ in range(3)] == [a, b, c]

    def test_with_every_proxy_benched_the_one_due_back_first_is_used(self, caplog):
        clock = Clock()
        (a, b), pool = _pool(count=2, clock=clock)
        for proxy in (b, a):
            for _ in range(3):
                pool.failed(proxy)
            clock.now += 10

        with caplog.at_level(logging.WARNING):
            picked = [pool.next(), pool.next()]

        assert picked == [b, b]
        assert caplog.text.count("Every proxy is failing") == 1

    def test_a_single_proxy_is_never_benched(self):
        (only,), pool = _pool(count=1)
        for _ in range(5):
            pool.failed(only)

        assert pool.next() is only

    def test_random_rotation_skips_benched_proxies(self):
        (a, b, c), pool = _pool(strategy="random")
        for proxy in (a, c):
            for _ in range(3):
                pool.failed(proxy)

        assert all(pool.next() is b for _ in range(20))
