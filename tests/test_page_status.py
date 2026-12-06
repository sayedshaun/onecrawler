"""Which error statuses are worth trying again, and how long to wait first."""

import types

import pytest

from onecrawler.crawler import navigation
from onecrawler.crawler.navigation import PageStatusError, check_status
from tests.test_scraper_engine import _make_scraper


def _response(status, **headers):
    return types.SimpleNamespace(status=status, headers=headers)


def _raised(response) -> PageStatusError:
    with pytest.raises(PageStatusError) as caught:
        check_status(response)
    return caught.value


@pytest.mark.parametrize("status", [400, 403, 404, 410])
def test_most_4xx_answers_last(status):
    assert _raised(_response(status)).lasting


@pytest.mark.parametrize("status", [500, 502, 503])
def test_5xx_answers_are_worth_trying_again(status):
    assert not _raised(_response(status)).lasting


@pytest.mark.parametrize("status", [408, 429])
def test_try_later_answers_wait_as_the_server_asks(status):
    error = _raised(_response(status, **{"retry-after": "12"}))

    assert not error.lasting
    assert error.retry_after == 12


def test_without_a_retry_after_a_short_wait_is_taken():
    assert _raised(_response(429)).retry_after == navigation.RETRY_AFTER
    assert _raised(_response(429, **{"retry-after": "soon"})).retry_after == 5


def test_a_wait_too_long_to_make_leaves_the_page_out():
    error = _raised(_response(429, **{"retry-after": "3600"}))

    assert error.lasting


def test_a_good_status_raises_nothing():
    check_status(_response(200))
    check_status(None)


@pytest.mark.asyncio
async def test_the_scraper_tries_a_429_again(monkeypatch):
    monkeypatch.setattr(navigation, "RETRY_AFTER", 0)
    scraper = _make_scraper({"https://example.com/a": [429, 200]}, retries=1)

    (result,) = await scraper.run(["https://example.com/a"])

    assert result["error"] is None
    assert len(scraper.browser.timeouts) == 2
