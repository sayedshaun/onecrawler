"""Proxy URLs, and ProxyPool: rotation, and leaving out a proxy that keeps failing."""

import logging

import pytest

from onecrawler.proxy.pool import ProxyPool
from onecrawler.proxy.proxy import Proxy


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _pool(count=3, **kwargs):
    proxies = [Proxy.from_url(f"http://proxy-{n}.test:8080") for n in range(count)]
    return proxies, ProxyPool(proxies, clock=kwargs.pop("clock", Clock()), **kwargs)


class TestProxyUrl:
    def test_credentials_are_split_from_the_server(self):
        proxy = Proxy.from_url("http://us%40er:p%3Ass@proxy.test:8080")

        assert proxy.server == "http://proxy.test:8080"
        assert proxy.username == "us@er"
        assert proxy.password == "p:ss"
        assert proxy.as_playwright() == {
            "server": "http://proxy.test:8080",
            "username": "us@er",
            "password": "p:ss",
        }

    def test_a_proxy_without_credentials_sends_only_its_server(self):
        proxy = Proxy.from_url("socks5://proxy.test:1080")

        assert proxy.as_playwright() == {"server": "socks5://proxy.test:1080"}

    def test_an_http_client_gets_the_whole_url(self):
        url = "http://u:p@proxy.test:8080"

        assert Proxy.from_url(url).as_requests_proxies() == {"http": url, "https": url}

    @pytest.mark.parametrize("url", ["proxy.test:8080", "http://", ""])
    def test_a_url_without_scheme_or_host_is_refused(self, url):
        with pytest.raises(ValueError, match="a proxy must be a URL"):
            Proxy.from_url(url)


class TestRotation:
    def test_proxies_are_used_in_turn(self):
        (a, b, c), pool = _pool()

        assert [pool.next() for _ in range(4)] == [a, b, c, a]

    def test_an_empty_pool_gives_no_proxy(self):
        assert ProxyPool.from_urls(None).next() is None

    def test_a_pool_reads_its_urls(self):
        pool = ProxyPool.from_urls(["http://a.test:1", "http://b.test:2"])

        assert [pool.next().server for _ in range(3)] == [
            "http://a.test:1",
            "http://b.test:2",
            "http://a.test:1",
        ]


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
