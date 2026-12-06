import asyncio
import importlib.util
import warnings
from typing import ClassVar

import pytest

from tests._support import (
    ensure_package,
    install_curl_cffi_stub,
    load_link_modules,
    load_module,
    load_settings_modules,
)


def load_sitemap_module():
    if importlib.util.find_spec("lxml") is None:
        pytest.skip("lxml is not installed")

    ensure_package("onecrawler")
    ensure_package("onecrawler.crawler.map")
    load_settings_modules()
    load_link_modules()
    load_module("onecrawler.crawler.map.helper", "onecrawler/crawler/map/helper.py")
    install_curl_cffi_stub()
    return load_module(
        "onecrawler.crawler.map.sitemap", "onecrawler/crawler/map/sitemap.py"
    )


class TestSitemapParser:
    @classmethod
    def setup_class(cls):
        cls.sitemap_module = load_sitemap_module()

    def test_parse_urlset_records_metadata(self):
        parser = self.sitemap_module.SitemapParser(client=None, concurrency=1)
        records, children = parser._parse_xml(
            b"""
            <urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
              <url>
                <loc>https://example.com/a</loc>
                <lastmod>2026-01-01</lastmod>
                <changefreq>daily</changefreq>
                <priority>0.8</priority>
              </url>
            </urlset>
            """,
            "https://example.com/sitemap.xml",
        )

        assert children == []
        assert len(records) == 1
        assert records[0].url == "https://example.com/a"
        assert records[0].lastmod == "2026-01-01"
        assert records[0].changefreq == "daily"
        assert records[0].priority == "0.8"

    def test_parse_sitemap_index_returns_child_sitemaps(self):
        parser = self.sitemap_module.SitemapParser(client=None, concurrency=1)
        records, children = parser._parse_xml(
            b"""
            <sitemapindex>
              <sitemap><loc>https://example.com/child.xml</loc></sitemap>
            </sitemapindex>
            """,
            "https://example.com/sitemap.xml",
        )

        assert records == []
        assert children == ["https://example.com/child.xml"]

    def test_regex_extract_is_used_for_unknown_documents(self):
        parser = self.sitemap_module.SitemapParser(client=None, concurrency=1)
        records, children = parser._parse_xml(
            b'<html><a href="https://example.com/from-html">link</a></html>',
            "https://example.com/not-a-sitemap",
        )

        assert children == []
        assert [record.url for record in records] == ["https://example.com/from-html"]

    @pytest.mark.asyncio
    async def test_robots_parser_extracts_sitemap_directives(self):
        class Client:
            async def get_text(self, url):
                robots_txt = """
                User-agent: *
                Sitemap: https://example.com/sitemap.xml
                Sitemap: https://example.com/news.xml
                """
                return robots_txt

        parser = self.sitemap_module.RobotsParser(Client())

        result = await parser.fetch_sitemaps("https://example.com")

        assert result == [
            "https://example.com/sitemap.xml",
            "https://example.com/news.xml",
        ]

    @pytest.mark.asyncio
    async def test_is_allowed_single_flights_concurrent_robots_fetches(self):
        """is_allowed() is fanned out over many records via asyncio.gather — concurrent
        callers for the same robots.txt must share one fetch instead of each firing a
        redundant request."""

        class Client:
            def __init__(self):
                self.fetch_count = 0

            async def get_text(self, url):
                self.fetch_count += 1
                await asyncio.sleep(0.01)
                return "User-agent: *\nDisallow: /private/"

        client = Client()
        parser = self.sitemap_module.RobotsParser(client)

        results = await asyncio.gather(
            *(
                parser.is_allowed(
                    f"https://example.com/page/{i}", "https://example.com"
                )
                for i in range(50)
            )
        )

        assert client.fetch_count == 1
        assert all(results)

    def test_html_crawler_extracts_same_origin_links(self):
        html = """
        <a href="/a">A</a>
        <a href="https://example.com/b#section">B</a>
        <a href="https://other.com/c">C</a>
        <a href="mailto:test@example.com">Mail</a>
        <a href="javascript:void(0)">JS</a>
        """

        result = self.sitemap_module.HTMLCrawler._extract_links(
            html,
            "https://example.com/start",
            "https://example.com",
        )

        assert result == ["https://example.com/a", "https://example.com/b"]

    def test_universal_sitemap_normalizes_base_url(self):
        assert (
            self.sitemap_module.SiteMap._normalize_base("example.com/path")
            == "https://example.com"
        )
        assert (
            self.sitemap_module.SiteMap._normalize_base("http://example.com/path")
            == "http://example.com"
        )

    @pytest.mark.asyncio
    async def test_http_client_applies_rotating_proxy_to_requests(self):
        class Response:
            status_code = 200
            content = b"ok"
            headers: ClassVar[dict] = {}

        class Session:
            def __init__(self):
                self.calls = []

            async def get(self, url, **kwargs):
                self.calls.append(kwargs)
                return Response()

        client = self.sitemap_module.HTTPClient(
            concurrency=1,
            timeout=10,
            user_agent="test",
            retries=1,
            retry_delay=0,
            proxy_pool=self.sitemap_module.ProxyPool.from_urls(
                [
                    "http://proxy-1.example:8080",
                    "http://user:pass@proxy-2.example:8080",
                ]
            ),
        )
        client._session = Session()

        await client.get("https://example.com/a")
        await client.get("https://example.com/b")

        assert client._session.calls[0]["proxies"] == {
            "http": "http://proxy-1.example:8080",
            "https": "http://proxy-1.example:8080",
        }
        assert client._session.calls[1]["proxies"] == {
            "http": "http://user:pass@proxy-2.example:8080",
            "https": "http://user:pass@proxy-2.example:8080",
        }

    async def test_a_proxy_refused_three_times_is_left_out(self):
        class Response:
            def __init__(self, status):
                self.status_code, self.content, self.headers = status, b"ok", {}

        class Session:
            def __init__(self):
                self.used = []

            async def get(self, url, **kwargs):
                server = kwargs["proxies"]["http"]
                self.used.append(server)
                return Response(403 if "blocked" in server else 200)

        pool = self.sitemap_module.ProxyPool.from_urls(
            ["http://good.example:8080", "http://blocked.example:8080"]
        )
        client = self.sitemap_module.HTTPClient(
            concurrency=1,
            timeout=10,
            user_agent="test",
            retries=2,
            retry_delay=0,
            proxy_pool=pool,
        )
        client._session = Session()

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            for n in range(6):
                await client.get(f"https://example.com/{n}")

        later = client._session.used[-3:]
        assert later == ["http://good.example:8080"] * 3


class TestSitemapParserEarlyExit:
    @classmethod
    def setup_class(cls):
        cls.sitemap_module = load_sitemap_module()

    def _make_client(self, leaf_record_count=20, big_index_children=500):
        """A root sitemapindex fanning out into a small leaf urlset (fast) and a huge
        nested sub-index (slow, only worth fetching if more records are still
        needed)."""
        sitemap_module = self.sitemap_module

        leaf_urls = "\n".join(
            f"<url><loc>https://example.com/leaf/{i}</loc></url>"
            for i in range(leaf_record_count)
        )
        big_children = "\n".join(
            f"<sitemap><loc>https://example.com/big/{i}.xml</loc></sitemap>"
            for i in range(big_index_children)
        )
        root_xml = b"""
            <sitemapindex>
              <sitemap><loc>https://example.com/leaf.xml</loc></sitemap>
              <sitemap><loc>https://example.com/big.xml</loc></sitemap>
            </sitemapindex>
        """
        pages = {
            "https://example.com/root.xml": root_xml,
            "https://example.com/leaf.xml": f"""
                <urlset>{leaf_urls}</urlset>
            """.encode(),
            "https://example.com/big.xml": f"""
                <sitemapindex>{big_children}</sitemapindex>
            """.encode(),
        }
        for i in range(big_index_children):
            pages[f"https://example.com/big/{i}.xml"] = (
                b"<urlset><url><loc>https://example.com/big-leaf/"
                + str(i).encode()
                + b"</loc></url></urlset>"
            )

        class Client:
            def __init__(self):
                self.fetched = []

            async def get(self, url):
                self.fetched.append(url)
                return pages.get(url)

        return sitemap_module, Client()

    @pytest.mark.asyncio
    async def test_target_count_stops_before_the_expensive_subtree(self):
        sitemap_module, client = self._make_client()
        parser = sitemap_module.SitemapParser(client, concurrency=10)

        records, _ = await parser.parse_all(
            ["https://example.com/root.xml"], target_count=10
        )

        assert len(records) >= 10
        # Only root + its two direct children should ever be fetched — the
        # 500 sitemaps nested under big.xml must never be reached.
        assert set(client.fetched) == {
            "https://example.com/root.xml",
            "https://example.com/leaf.xml",
            "https://example.com/big.xml",
        }

    @pytest.mark.asyncio
    async def test_no_target_count_walks_the_full_tree(self):
        sitemap_module, client = self._make_client()
        parser = sitemap_module.SitemapParser(client, concurrency=10)

        records, _ = await parser.parse_all(["https://example.com/root.xml"])

        assert len(records) == 20 + 500
        assert len(client.fetched) == 1 + 2 + 500

    @pytest.mark.asyncio
    async def test_target_count_stops_mid_batch_via_cancellation(self):
        """A wide, single-level sitemap index (e.g. one file per day for years, all
        siblings in the same BFS batch) must also be cut short — not just a deep chain
        of nested indexes."""
        sitemap_module = self.sitemap_module
        n_leaves = 50
        records_per_leaf = 5

        pages = {}
        delays = {"https://example.com/root.xml": 0}
        for i in range(n_leaves):
            url = f"https://example.com/day/{i}.xml"
            delays[url] = i * 0.001
            urls_xml = "".join(
                f"<url><loc>https://example.com/article/{i}-{j}</loc></url>"
                for j in range(records_per_leaf)
            )
            pages[url] = f"<urlset>{urls_xml}</urlset>".encode()

        root_children = "".join(
            f"<sitemap><loc>https://example.com/day/{i}.xml</loc></sitemap>"
            for i in range(n_leaves)
        )
        pages["https://example.com/root.xml"] = (
            f"<sitemapindex>{root_children}</sitemapindex>".encode()
        )

        class Client:
            def __init__(self):
                self.fetched = []

            async def get(self, url):
                await asyncio.sleep(delays.get(url, 0))
                self.fetched.append(url)
                return pages.get(url)

        client = Client()
        parser = sitemap_module.SitemapParser(client, concurrency=5)

        records, _ = await parser.parse_all(
            ["https://example.com/root.xml"], target_count=10
        )

        assert len(records) >= 10
        # All 50 day-files are siblings in one batch. Without mid-batch
        # cancellation every single one gets fetched before the target is
        # even checked; with it, only the handful of fastest completions
        # (needed to reach target_count) should ever be fetched.
        assert len(client.fetched) < n_leaves


class TestLastmodParsing:
    @classmethod
    def setup_class(cls):
        cls.sitemap_module = load_sitemap_module()

    def _parse(self, value):
        return self.sitemap_module.SiteMap._parse_lastmod(value)

    def test_none_returns_none(self):
        assert self._parse(None) is None

    def test_empty_returns_none(self):
        assert self._parse("") is None

    def test_yyyy_mm_dd(self):
        from datetime import date

        assert self._parse("2024-03-15") == date(2024, 3, 15)

    def test_iso_with_time(self):
        from datetime import date

        assert self._parse("2024-03-15T12:30:00") == date(2024, 3, 15)

    def test_iso_with_timezone(self):
        from datetime import date

        assert self._parse("2024-03-15T12:30:00+06:00") == date(2024, 3, 15)

    def test_year_month_precision(self):
        from datetime import date

        assert self._parse("2024-03") == date(2024, 3, 1)

    def test_year_precision(self):
        from datetime import date

        assert self._parse("2024") == date(2024, 1, 1)

    def test_invalid_returns_none(self):
        assert self._parse("not-a-date") is None


SITEMAP_XML = b"""
<urlset>
  <url><loc>https://example.com/news/old</loc><lastmod>2022-06-01</lastmod></url>
  <url><loc>https://example.com/news/mid</loc><lastmod>2023-06-01</lastmod></url>
  <url><loc>https://example.com/news/new</loc><lastmod>2024-06-01</lastmod></url>
  <url><loc>https://example.com/about</loc></url>
</urlset>
"""


class FakeHTTPClient:
    """Serves a made-up site: robots.txt naming one sitemap, and that sitemap."""

    pages: ClassVar[dict] = {
        "https://example.com/robots.txt": b"Sitemap: https://example.com/sitemap.xml",
        "https://example.com/sitemap.xml": SITEMAP_XML,
    }

    def __init__(self, *args):
        self.args = args

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    async def get(self, url):
        return self.pages.get(url)

    async def get_text(self, url):
        data = self.pages.get(url)
        return data.decode() if data else None


class TestSiteMapRun:
    @classmethod
    def setup_class(cls):
        cls.sitemap_module = load_sitemap_module()

    async def _run(self, monkeypatch, **kwargs):
        from onecrawler.settings import Settings

        monkeypatch.setattr(self.sitemap_module, "HTTPClient", FakeHTTPClient)
        sitemap = self.sitemap_module.SiteMap(Settings(), html_fallback=False)
        return await sitemap.run("https://example.com", **kwargs)

    @pytest.mark.asyncio
    async def test_finds_every_url_of_the_sitemap(self, monkeypatch):
        urls = await self._run(monkeypatch)

        assert urls == [
            "https://example.com/news/old",
            "https://example.com/news/mid",
            "https://example.com/news/new",
            "https://example.com/about",
        ]

    @pytest.mark.asyncio
    async def test_max_urls_caps_the_result(self, monkeypatch):
        assert len(await self._run(monkeypatch, max_urls=2)) == 2

    @pytest.mark.asyncio
    async def test_include_urls_keeps_matching_paths(self, monkeypatch):
        urls = await self._run(monkeypatch, include_urls=["/about"])

        assert urls == ["https://example.com/about"]

    @pytest.mark.asyncio
    async def test_a_date_range_keeps_undated_urls(self, monkeypatch):
        from datetime import date

        urls = await self._run(
            monkeypatch, start_date=date(2023, 1, 1), end_date=date(2023, 12, 31)
        )

        assert urls == ["https://example.com/news/mid", "https://example.com/about"]

    @pytest.mark.asyncio
    async def test_strict_dates_leave_out_undated_urls(self, monkeypatch):
        from datetime import date

        urls = await self._run(
            monkeypatch, start_date=date(2023, 1, 1), strict_dates=True
        )

        assert urls == ["https://example.com/news/mid", "https://example.com/news/new"]

    @pytest.mark.parametrize(
        ("kwargs", "error"),
        [({"max_urls": -1}, ValueError), ({"include_urls": "/news/*"}, TypeError)],
    )
    @pytest.mark.asyncio
    async def test_bad_arguments_raise(self, monkeypatch, kwargs, error):
        with pytest.raises(error):
            await self._run(monkeypatch, **kwargs)

    def test_a_negative_max_depth_raises(self):
        from onecrawler.settings import Settings

        with pytest.raises(ValueError):
            self.sitemap_module.SiteMap(Settings(), max_depth=-1)
