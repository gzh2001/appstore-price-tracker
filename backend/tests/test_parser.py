"""iap-parsing 规格：内嵌数据优先、DOM 回退、明确无内购、内购未展示、解析失败与页面事实。"""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from appstore_tracker.domain import PUBLIC_PAGE, DataSource, PageParseStatus
from appstore_tracker.parser import PARSER_VERSION, parse_page

FIXTURES = Path(__file__).parent / "fixtures" / "poc"
SCRIPT = re.compile(
    r'(<script type="application/json" id="serialized-server-data">)(.*?)(</script>)', re.S
)
CLASS = re.compile(r'\sclass="[^"]*"')

JUNO_REGIONS = [
    "juno_br",
    "juno_de",
    "juno_id",
    "juno_in",
    "juno_jp",
    "juno_kr",
    "juno_pk",
    "juno_ru",
    "juno_th",
    "juno_tr",
    "juno_tw",
    "juno_tw_l_en",
    "juno_ua",
    "juno_us",
    "juno_vn",
]
JUNO_US_ENTRIES = [
    ("Engineer Bundle", "$0.99"),
    ("Sandbox Bundle", "$2.99"),
    ("Remove Ads", "$1.99"),
    ("Career Bundle", "$4.99"),
]


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def embedded(html: str) -> dict[str, Any]:
    return json.loads(SCRIPT.search(html).group(2))


def with_embedded(html: str, mutate: Callable[[dict[str, Any]], None]) -> str:
    """替换页面里的内嵌数据，其余部分不变。"""
    data = embedded(html)
    mutate(data)
    text = json.dumps(data, ensure_ascii=False)
    return SCRIPT.sub(lambda m: m.group(1) + text + m.group(3), html)


def without_embedded(html: str) -> str:
    """去掉内嵌数据，页面只剩渲染出的 DOM。"""
    return SCRIPT.sub("", html)


def without_list(html: str) -> str:
    """去掉 Information 列表，页面只剩内嵌数据。"""
    head, rest = html.split("<body>", 1)
    return head + "<body>" + rest[rest.index("<script") :]


def iap_item(data: dict[str, Any]) -> dict[str, Any]:
    items = data["data"][0]["data"]["shelfMapping"]["information"]["items"]
    return next(item for item in items if any(c.get("$kind") == "textPair" for c in item["items"]))


def pairs(result: Any) -> list[tuple[str, str]]:
    return [(entry.name, entry.price_text) for entry in result.entries]


class TestEmbeddedJson:
    @pytest.mark.parametrize("name", JUNO_REGIONS)
    def test_real_pages_yield_every_entry(self, name: str) -> None:
        result = parse_page(fixture(name))

        assert result.status is PageParseStatus.OK
        assert result.source is DataSource.EMBEDDED_JSON
        assert len(result.entries) == 4
        assert result.dropped_count == 0

    def test_entries_keep_page_order_and_text(self) -> None:
        assert pairs(parse_page(fixture("juno_us"))) == JUNO_US_ENTRIES

    @pytest.mark.parametrize("name", ["pokemon_jp", "juno_ru", "juno_de", "bilibili_cn"])
    def test_block_is_located_by_structure_not_by_title(self, name: str) -> None:
        result = parse_page(fixture(name))

        assert result.status is PageParseStatus.OK
        assert result.entries

    def test_trailing_space_in_name_is_stripped(self) -> None:
        item = iap_item(embedded(fixture("pokemon_jp")))
        raw = [c["leadingText"] for c in item["items"] if c["$kind"] == "textPair"]
        index = next(i for i, name in enumerate(raw) if name.endswith(" "))
        assert raw[index] == "1,200 ポケコイン "

        assert parse_page(fixture("pokemon_jp")).entries[index].name == "1,200 ポケコイン"

    def test_learn_more_button_is_not_an_entry(self) -> None:
        for name in ("juno_us", "pokemon_us"):
            names = [entry.name for entry in parse_page(fixture(name)).entries]

            assert "Learn More" not in names
            assert all("Learn More" not in n for n in names)

    def test_flag_true(self) -> None:
        assert parse_page(fixture("juno_us")).has_in_app_purchases is True

    def test_flag_false_without_entries_means_no_iap(self) -> None:
        for name in ("spotify_jp", "wikipedia_us"):
            result = parse_page(fixture(name))

            assert result.status is PageParseStatus.NO_IAP
            assert result.entries == ()
            assert result.has_in_app_purchases is False

    def test_missing_price_text_is_dropped_and_counted(self) -> None:
        def drop_price(data: dict[str, Any]) -> None:
            text_pairs = [c for c in iap_item(data)["items"] if c["$kind"] == "textPair"]
            text_pairs[1]["trailingText"] = ""

        result = parse_page(with_embedded(fixture("juno_us"), drop_price))

        assert result.status is PageParseStatus.PARTIAL_PARSE
        assert result.dropped_count == 1
        assert pairs(result) == [JUNO_US_ENTRIES[0], *JUNO_US_ENTRIES[2:]]

    def test_missing_name_is_dropped_too(self) -> None:
        def drop_name(data: dict[str, Any]) -> None:
            iap_item(data)["items"][0].pop("leadingText", None)

        result = parse_page(with_embedded(fixture("juno_us"), drop_name))

        assert result.status is PageParseStatus.PARTIAL_PARSE
        assert result.dropped_count == 1
        assert pairs(result) == JUNO_US_ENTRIES[1:]

    def test_every_entry_incomplete(self) -> None:
        def blank(data: dict[str, Any]) -> None:
            item = iap_item(data)
            item["items"] = [{"$kind": "textPair"} for _ in range(3)]

        result = parse_page(with_embedded(without_list(fixture("juno_us")), blank))

        assert result.status is PageParseStatus.PARTIAL_PARSE
        assert result.entries == ()
        assert result.dropped_count == 3

    def test_learn_more_only_is_not_an_incomplete_entry(self) -> None:
        def keep_button_only(data: dict[str, Any]) -> None:
            item = iap_item(data)
            item["items"] = [c for c in item["items"] if c["$kind"] == "button"]

        result = parse_page(with_embedded(without_list(fixture("juno_us")), keep_button_only))

        assert result.status is PageParseStatus.NOT_LISTED
        assert result.dropped_count == 0


class TestNotListed:
    def test_flag_true_without_entries(self) -> None:
        def remove_block(data: dict[str, Any]) -> None:
            items = data["data"][0]["data"]["shelfMapping"]["information"]["items"]
            items.remove(iap_item(data))

        result = parse_page(with_embedded(without_list(fixture("juno_us")), remove_block))

        assert result.status is PageParseStatus.NOT_LISTED
        assert result.has_in_app_purchases is True

    def test_missing_flag(self) -> None:
        def remove_block_and_flag(data: dict[str, Any]) -> None:
            page = data["data"][0]["data"]
            del page["titleOfferDisplayProperties"]["hasInAppPurchases"]
            page["shelfMapping"]["information"]["items"].remove(iap_item(data))

        result = parse_page(with_embedded(without_list(fixture("juno_us")), remove_block_and_flag))

        assert result.status is PageParseStatus.NOT_LISTED
        assert result.has_in_app_purchases is None

    def test_dom_list_beats_a_false_flag(self) -> None:
        def set_false_without_block(data: dict[str, Any]) -> None:
            page = data["data"][0]["data"]
            page["titleOfferDisplayProperties"]["hasInAppPurchases"] = False
            page["shelfMapping"]["information"]["items"].remove(iap_item(data))

        result = parse_page(with_embedded(fixture("juno_us"), set_false_without_block))

        assert result.status is PageParseStatus.OK
        assert result.source is DataSource.DOM
        assert result.has_in_app_purchases is False
        assert pairs(result) == JUNO_US_ENTRIES


class TestDomFallback:
    def test_page_without_embedded_data(self) -> None:
        result = parse_page(without_embedded(fixture("juno_us")))

        assert result.status is PageParseStatus.OK
        assert result.source is DataSource.DOM
        assert pairs(result) == JUNO_US_ENTRIES
        assert result.has_in_app_purchases is None

    def test_embedded_data_without_rendered_list(self) -> None:
        result = parse_page(fixture("embedded_only"))

        assert result.status is PageParseStatus.OK
        assert result.source is DataSource.EMBEDDED_JSON
        assert pairs(result) == JUNO_US_ENTRIES

    def test_class_names_do_not_matter(self) -> None:
        page = CLASS.sub("", without_embedded(fixture("juno_us")))

        assert pairs(parse_page(page)) == JUNO_US_ENTRIES

    def test_embedded_json_is_preferred_over_dom(self) -> None:
        def rename(data: dict[str, Any]) -> None:
            iap_item(data)["items"][0]["leadingText"] = "From Embedded"

        result = parse_page(with_embedded(fixture("juno_us"), rename))

        assert result.source is DataSource.EMBEDDED_JSON
        assert result.entries[0].name == "From Embedded"

    def test_incomplete_list_item_is_dropped(self) -> None:
        page = without_embedded(fixture("juno_us")).replace("<span>$2.99</span>", "<span></span>")

        result = parse_page(page)

        assert result.status is PageParseStatus.PARTIAL_PARSE
        assert result.source is DataSource.DOM
        assert result.dropped_count == 1
        assert pairs(result) == [JUNO_US_ENTRIES[0], *JUNO_US_ENTRIES[2:]]

    def test_learn_more_link_is_not_an_entry(self) -> None:
        result = parse_page(without_embedded(fixture("pokemon_us")))

        assert "Learn More" not in [entry.name for entry in result.entries]
        assert len(result.entries) == 10


class TestStructureChanged:
    @pytest.mark.parametrize("name", ["juno_404_shell", "broken_structure"])
    def test_shell_pages(self, name: str) -> None:
        result = parse_page(fixture(name))

        assert result.status is PageParseStatus.STRUCTURE_CHANGED
        assert result.entries == ()
        assert result.source is DataSource.NONE

    def test_invalid_json_without_a_list(self) -> None:
        page = without_list(fixture("juno_us"))
        page = SCRIPT.sub(lambda m: m.group(1) + '{"data": [unclosed' + m.group(3), page)

        result = parse_page(page)

        assert result.status is PageParseStatus.STRUCTURE_CHANGED
        assert result.entries == ()
        assert result.has_in_app_purchases is None

    def test_unrecognised_embedded_shape_without_a_list(self) -> None:
        def reshape(data: dict[str, Any]) -> None:
            data["data"][0]["data"] = {"something": "new"}

        result = parse_page(with_embedded(without_list(fixture("juno_us")), reshape))

        assert result.status is PageParseStatus.STRUCTURE_CHANGED

    def test_invalid_json_falls_back_to_dom(self) -> None:
        page = SCRIPT.sub(lambda m: m.group(1) + "not json" + m.group(3), fixture("juno_us"))

        result = parse_page(page)

        assert result.status is PageParseStatus.OK
        assert result.source is DataSource.DOM
        assert pairs(result) == JUNO_US_ENTRIES

    @pytest.mark.parametrize("html", ["", "hello", "<html><body><p>plain</p></body></html>"])
    def test_garbage_input_never_raises(self, html: str) -> None:
        result = parse_page(html)

        assert result.status is PageParseStatus.STRUCTURE_CHANGED
        assert result.entries == ()


class TestPageFacts:
    def test_page_language_comes_from_the_document_element(self) -> None:
        page = fixture("juno_us").replace("<html>", '<html lang="en-GB">')

        assert parse_page(page).page_language == "en-GB"

    def test_missing_language_is_empty_and_entries_are_still_extracted(self) -> None:
        result = parse_page(fixture("juno_us"))

        assert result.page_language is None
        assert len(result.entries) == 4

    def test_app_name_and_canonical_url(self) -> None:
        result = parse_page(fixture("juno_us"))

        assert result.app_name == "Juno: New Origins"
        assert result.canonical_url == "https://apps.apple.com/us/app/juno-new-origins/id6475594930"

    def test_canonical_url_from_the_link_tag_when_embedded_data_is_missing(self) -> None:
        page = without_embedded(fixture("juno_us")).replace(
            "<head>",
            '<head><link rel="canonical" href="https://apps.apple.com/us/app/id6475594930">',
        )

        assert parse_page(page).canonical_url == "https://apps.apple.com/us/app/id6475594930"

    def test_scope_and_version_are_recorded(self) -> None:
        result = parse_page(fixture("juno_us"))

        assert result.data_scope == PUBLIC_PAGE
        assert result.parser_version == PARSER_VERSION

    @pytest.mark.parametrize("name", ["juno_us", "pokemon_jp", "wechat_cn"])
    def test_entries_carry_no_product_id(self, name: str) -> None:
        assert all(entry.product_id is None for entry in parse_page(fixture(name)).entries)
