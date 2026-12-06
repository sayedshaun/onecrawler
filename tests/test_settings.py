import pytest
from pydantic import BaseModel

from tests._support import load_settings_modules

browser_module, llm_module, crawler_module = load_settings_modules()

Settings = crawler_module.Settings
Browser = browser_module.Browser
LLM = llm_module.LLM


class Article(BaseModel):
    title: str


class TestSettings:
    def test_defaults_create_independent_browser_settings(self):
        first = Settings()
        second = Settings()

        first.browser.args.append("--first-only")

        assert "--first-only" in first.browser.args
        assert "--first-only" not in second.browser.args

    def test_fields_are_keyword_only(self):
        with pytest.raises(TypeError):
            Settings("article")

    @pytest.mark.parametrize("old", ["scraping_strategy", "browser_settings", "genai"])
    def test_old_names_are_refused(self, old):
        with pytest.raises(TypeError):
            Settings(**{old: None})

    @pytest.mark.parametrize("content", ["markdown", "json", "xml"])
    def test_content_is_article_or_page(self, content):
        with pytest.raises(ValueError, match="content must be"):
            Settings(content=content)

    def test_schema_needs_an_llm(self):
        with pytest.raises(ValueError, match="schema needs llm="):
            Settings(schema=Article)

    def test_schema_must_be_a_pydantic_model(self):
        with pytest.raises(ValueError, match="Pydantic model class"):
            Settings(llm=LLM("m"), schema=dict)

    def test_schema_with_an_llm_is_accepted(self):
        llm = LLM("m", base_url="http://llm.test/v1")
        settings = Settings(llm=llm, schema=Article)

        assert settings.schema is Article
        assert settings.llm is llm

    def test_timeout_is_seconds(self):
        settings = Settings(timeout=2.5)

        assert settings.timeout_ms == 2500

    def test_a_timeout_in_milliseconds_is_caught(self):
        with pytest.raises(
            ValueError, match="timeout is in seconds; 30000 is over 8 hours"
        ):
            Settings(timeout=30000)

    @pytest.mark.parametrize(
        "field, value", [("concurrency", 0), ("timeout", 0), ("retries", -1)]
    )
    def test_out_of_range_numbers_are_refused(self, field, value):
        with pytest.raises(ValueError, match=field):
            Settings(**{field: value})

    def test_attempts_are_the_first_and_the_retries(self):
        assert Settings().attempts == 2
        assert Settings(retries=0).attempts == 1

    def test_proxies_are_urls(self):
        settings = Settings(proxies=["http://user:pass@proxy.test:8080"])

        assert settings.proxies == ["http://user:pass@proxy.test:8080"]

    def test_a_proxy_that_is_not_a_url_is_refused(self):
        with pytest.raises(ValueError, match="a proxy must be a URL"):
            Settings(proxies=["proxy.test"])

    def test_progress_is_off_by_default(self):
        assert Settings().progress is False


class TestBrowser:
    def test_fields_are_keyword_only(self):
        with pytest.raises(TypeError):
            Browser(False)

    def test_wait_until_must_be_a_load_event(self):
        with pytest.raises(ValueError, match="wait_until"):
            Browser(wait_until="idle")

    def test_settle_in_milliseconds_is_caught(self):
        with pytest.raises(ValueError, match="settle is in seconds"):
            Browser(settle=1500)

    def test_settle_cannot_be_negative(self):
        with pytest.raises(ValueError, match="settle"):
            Browser(settle=-1)


class TestLLM:
    def test_the_name_is_positional_and_the_rest_keyword_only(self):
        llm = LLM("gpt-test", base_url="http://llm.test/v1")

        assert llm.name == "gpt-test"
        with pytest.raises(TypeError):
            LLM("gpt-test", "http://llm.test/v1")

    def test_a_name_is_required(self):
        with pytest.raises(ValueError, match="model name"):
            LLM("")

    def test_an_unknown_provider_is_refused(self):
        with pytest.raises(ValueError, match="provider"):
            LLM("m", provider="anthropic")

    def test_the_key_falls_back_to_the_environment(self, monkeypatch):
        monkeypatch.setenv("ONECRAWLER_API_KEY", "from-env")

        assert LLM("m").api_key == "from-env"
        assert LLM("m", api_key="given").api_key == "given"


class TestNavigator:
    def test_pages_count_from_one(self):
        from onecrawler.settings import Navigator

        with pytest.raises(ValueError, match="pages count from 1"):
            Navigator(llm=LLM("m"), pages=(0, 3))

    def test_pages_run_from_low_to_high(self):
        from onecrawler.settings import Navigator

        with pytest.raises(ValueError, match="low to high"):
            Navigator(llm=LLM("m"), pages=(5, 2))

    def test_needs_an_llm(self):
        from onecrawler.settings import Navigator

        with pytest.raises(TypeError, match="llm"):
            Navigator()
        with pytest.raises(TypeError, match="must be an LLM"):
            Navigator(llm="gpt-4o-mini")
