import pytest

from tests._support import load_settings_modules

browser_module, genai_module, crawler_module = load_settings_modules()


class TestCrawlerSettings:
    def test_defaults_create_independent_browser_settings(self):
        first = crawler_module.Settings()
        second = crawler_module.Settings()

        first.browser_settings.args.append("--first-only")

        assert "--first-only" in first.browser_settings.args
        assert "--first-only" not in second.browser_settings.args

    @pytest.mark.parametrize("output_format", ["xml", "xmltei"])
    def test_only_json_and_markdown_are_output_formats(self, output_format):
        with pytest.raises(ValueError, match="scraping_output_format"):
            crawler_module.Settings(scraping_output_format=output_format)

    @pytest.mark.parametrize("pages", [(0, 3), (5, 2)])
    def test_listing_pages_must_count_from_one_upwards(self, pages):
        with pytest.raises(ValueError, match="listing_pages"):
            crawler_module.Settings(listing_pages=pages)

    def test_the_page_limit_defaults_to_50(self):
        assert crawler_module.Settings().link_extraction_limit == 50

    def test_a_page_range_lifts_the_default_limit(self):
        settings = crawler_module.Settings(listing_pages=(245, 250))

        assert settings.link_extraction_limit == crawler_module.NO_LIMIT

    def test_a_limit_given_with_a_page_range_still_caps_it(self):
        settings = crawler_module.Settings(
            listing_pages=(245, 250), link_extraction_limit=30
        )

        assert settings.link_extraction_limit == 30

    def test_genai_strategy_requires_genai_settings(self):
        with pytest.raises(ValueError, match="genai settings is required"):
            crawler_module.Settings(scraping_strategy="genai")

    def test_genai_strategy_requires_json_output(self):
        settings = genai_module.LLMSettings(
            provider="openai",
            model_name="test-model",
            api_key="test-key",
        )

        with pytest.raises(ValueError, match="only supports JSON"):
            crawler_module.Settings(
                scraping_strategy="genai",
                scraping_output_format="markdown",
                genai=settings,
            )

    def test_valid_genai_settings_are_accepted(self):
        genai_settings = genai_module.LLMSettings(
            provider="google",
            model_name="gemini-test",
            api_key="test-key",
        )

        settings = crawler_module.Settings(
            scraping_strategy="genai", genai=genai_settings
        )

        assert settings.genai == genai_settings
        assert settings.scraping_output_format == "json"

    def test_sitemap_date_filters_live_in_sitemap_settings(self):
        from datetime import date

        settings = crawler_module.Settings(
            sitemap=crawler_module.SitemapSettings(
                start_date=date(2024, 1, 1),
                end_date=date(2024, 12, 31),
                strict_date_filter=True,
            )
        )

        assert settings.sitemap.start_date == date(2024, 1, 1)
        assert settings.sitemap.end_date == date(2024, 12, 31)
        assert settings.sitemap.strict_date_filter is True
        assert not hasattr(settings, "start_date")
        assert not hasattr(settings, "end_date")
        assert not hasattr(settings, "strict_date_filter")

    def test_single_proxy_via_one_element_list(self):
        proxy = browser_module.ProxySettings(server="http://proxy.example:8080")

        settings = crawler_module.Settings(proxies=[proxy])
        pool = settings.create_proxy_pool()

        assert pool.next() == proxy

    def test_multiple_proxies_use_round_robin_pool(self):
        first = browser_module.ProxySettings(server="http://proxy-1.example:8080")
        second = browser_module.ProxySettings(server="http://proxy-2.example:8080")

        settings = crawler_module.Settings(proxies=[first, second])
        pool = settings.create_proxy_pool()

        assert pool.next() == first
        assert pool.next() == second
        assert pool.next() == first
