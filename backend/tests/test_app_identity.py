"""app-identification 规格：三种输入形式、拒绝非法输入、由服务端构造请求地址。"""

import pytest

from appstore_tracker.app_identity import (
    AppInputError,
    AppRef,
    StorefrontUrlError,
    build_storefront_url,
    parse_app_input,
)

FULL = "https://apps.apple.com/tr/app/juno-new-origins/id6475594930"
NO_SLUG = "https://apps.apple.com/us/app/id6475594930"


class TestAcceptedInputs:
    def test_three_forms_resolve_to_the_same_app(self) -> None:
        full = parse_app_input(FULL)
        no_slug = parse_app_input(NO_SLUG)
        bare = parse_app_input("6475594930")

        assert full == AppRef(app_id="6475594930", country_code="tr", slug="juno-new-origins")
        assert no_slug == AppRef(app_id="6475594930", country_code="us")
        assert bare == AppRef(app_id="6475594930")
        assert {full.app_id, no_slug.app_id, bare.app_id} == {"6475594930"}

    def test_query_string_and_fragment_are_ignored(self) -> None:
        with_query = parse_app_input(NO_SLUG + "?platform=iphone")
        with_fragment = parse_app_input(FULL + "#see-all/reviews")

        assert with_query == AppRef(app_id="6475594930", country_code="us")
        assert with_fragment == AppRef(
            app_id="6475594930", country_code="tr", slug="juno-new-origins"
        )

    def test_country_code_is_lowercased(self) -> None:
        assert parse_app_input("https://apps.apple.com/US/app/id6475594930").country_code == "us"

    def test_surrounding_whitespace_is_ignored(self) -> None:
        assert parse_app_input("  6475594930 \n") == AppRef(app_id="6475594930")
        assert parse_app_input(f"\t{NO_SLUG}  ") == AppRef(app_id="6475594930", country_code="us")

    def test_slug_is_kept_as_written(self) -> None:
        ref = parse_app_input("https://apps.apple.com/us/app/pok%C3%A9mon-go/id1139203878")

        assert ref.slug == "pok%C3%A9mon-go"


class TestRejectedInputs:
    @pytest.mark.parametrize(
        "text",
        [
            "https://example.com/us/app/id6475594930",
            "https://apps.apple.com.evil.example/us/app/id1",
            "https://apps.apple.com@evil.example/us/app/id1",
            "https://evil.example/apps.apple.com/us/app/id1",
            "http://apps.apple.com/us/app/id6475594930",
            "https://user:pass@apps.apple.com/us/app/id6475594930",
            "https://apps.apple.com:8443/us/app/id6475594930",
            "64abc75594930",
            "",
            "   ",
            "https://apps.apple.com/us/iphone/story/id1436214772",
            "https://apps.apple.com/us/app/id6475594930/extra",
        ],
    )
    def test_rejected(self, text: str) -> None:
        with pytest.raises(AppInputError):
            parse_app_input(text)

    def test_non_apple_domain_explains_what_is_accepted(self) -> None:
        with pytest.raises(AppInputError) as excinfo:
            parse_app_input("https://example.com/us/app/id6475594930")

        assert "只接受 App Store 链接或数字 App ID" in str(excinfo.value)

    def test_plain_http_explains_https_is_required(self) -> None:
        with pytest.raises(AppInputError) as excinfo:
            parse_app_input("http://apps.apple.com/us/app/id6475594930")

        assert "https" in str(excinfo.value)

    @pytest.mark.parametrize(
        "text",
        [
            "apps.apple.com/us/app/id6475594930",
            "ftp://apps.apple.com/us/app/id1",
            "//apps.apple.com/us/app/id1",
        ],
    )
    def test_other_schemes_are_not_upgraded(self, text: str) -> None:
        with pytest.raises(AppInputError):
            parse_app_input(text)

    @pytest.mark.parametrize(
        "text",
        [
            "https://apps.apple.com/us/app/",
            "https://apps.apple.com/us/app/id",
            "https://apps.apple.com/us/app/id12a",
            "https://apps.apple.com/us/app/a/b/id1",
            "https://apps.apple.com/us/apps/id1",
            "https://apps.apple.com/app/id1",
            "https://apps.apple.com/us/app/id6475594930/",
        ],
    )
    def test_path_must_match_the_app_page_shape(self, text: str) -> None:
        with pytest.raises(AppInputError) as excinfo:
            parse_app_input(text)

        assert "/{地区}/app/[slug/]id{AppID}" in str(excinfo.value)


class TestStorefrontUrl:
    def test_built_for_the_requested_country(self) -> None:
        ref = parse_app_input(FULL)

        assert build_storefront_url(ref.app_id, "us") == NO_SLUG

    def test_with_language(self) -> None:
        assert build_storefront_url("6475594930", "us", "en") == NO_SLUG + "?l=en"

    def test_slug_and_query_from_input_are_not_carried_over(self) -> None:
        ref = parse_app_input(FULL + "?platform=iphone")
        url = build_storefront_url(ref.app_id, "tr")

        assert url == "https://apps.apple.com/tr/app/id6475594930"
        assert "juno-new-origins" not in url
        assert "platform" not in url

    def test_country_code_is_case_insensitive(self) -> None:
        assert build_storefront_url("6475594930", "US") == NO_SLUG

    @pytest.mark.parametrize("code", ["usa", "u1", "us ", "", "us/app"])
    def test_country_code_must_be_two_letters(self, code: str) -> None:
        with pytest.raises(StorefrontUrlError) as excinfo:
            build_storefront_url("6475594930", code)

        assert "两位字母" in str(excinfo.value)

    @pytest.mark.parametrize("app_id", ["64abc", "", "1/../../", "１２３"])
    def test_app_id_must_be_numeric(self, app_id: str) -> None:
        with pytest.raises(StorefrontUrlError):
            build_storefront_url(app_id, "us")

    @pytest.mark.parametrize("language", ["en#", "en?x", "", "en-US/../../", "a"])
    def test_language_must_be_a_plain_tag(self, language: str) -> None:
        with pytest.raises(StorefrontUrlError) as excinfo:
            build_storefront_url("6475594930", "us", language)

        assert "语言参数" in str(excinfo.value)

    @pytest.mark.parametrize("language", ["zh-Hant", "en-GB", "yue-Hant-HK", "zh-Hans-CN"])
    def test_language_tag_shapes(self, language: str) -> None:
        assert build_storefront_url("6475594930", "us", language).endswith(f"?l={language}")
