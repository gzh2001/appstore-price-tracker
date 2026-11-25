"""product-matching 规格：名称标准化、地区内整理、三级归并、人工分组与候选提示。"""

from decimal import Decimal
from pathlib import Path

import pytest

from appstore_tracker.domain import MatchMethod, PriceParseStatus
from appstore_tracker.matching import (
    CONFLICT_REASON,
    EMPTY_GROUPS,
    RESERVED_REASON,
    SINGLETON_REASON,
    GroupError,
    LocalItem,
    MatchResult,
    add_members,
    attach_to_product,
    create_group,
    items_from_page,
    match_items,
    member,
    normalize_name,
    remove_group,
    tidy_region,
)
from appstore_tracker.parser import parse_page
from appstore_tracker.pricing import Price
from appstore_tracker.storefronts import StorefrontCatalog

FIXTURES = Path(__file__).parent / "fixtures" / "poc"
REPO_ROOT = Path(__file__).resolve().parents[2]
CATALOG = StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")
OK = PriceParseStatus.OK
ID, GROUP, NAME = MatchMethod.APPLE_ID, MatchMethod.MANUAL_GROUP, MatchMethod.NORMALIZED_NAME


def item(
    region: str, name: str, price: str = "0.99 USD", *, product_id: str | None = None
) -> LocalItem:
    """构造一条价格正常的条目；``price`` 写成 ``金额 货币``。"""
    price_text, currency = price.split(" ")
    parsed = Price(price_text, Decimal(price_text), currency, OK)
    return LocalItem(region, name, parsed, product_id)


def page_items(name: str, region: str) -> list[LocalItem]:
    storefront = CATALOG.get(region)
    page = parse_page((FIXTURES / f"{name}.html").read_text(encoding="utf-8"))
    return items_from_page(
        page,
        region,
        currencies=storefront.currency_codes,
        default_currency=storefront.default_currency,
    )


def names(result: MatchResult) -> list[str]:
    """未匹配条目的名称。"""
    return [entry.item.name for entry in result.unmatched]


def reasons(result: MatchResult) -> list[str]:
    return [entry.reason for entry in result.unmatched]


def outline(result: MatchResult) -> list[tuple[str, MatchMethod, tuple[str, ...]]]:
    """结果的概要：（标识, 归并方法, 各地区）。"""
    return [(p.product_key, p.method, p.regions) for p in result.products]


class TestNormalize:
    def test_only_case_and_whitespace_differ(self) -> None:
        assert normalize_name("Remove  Ads") == normalize_name("remove ads") == "remove ads"

    @pytest.mark.parametrize(
        "name",
        [
            "  Remove\tAds ",
            "Remove\nAds",
            "Remove\u00a0Ads",
            "Remove\u202fAds",
            "Remove\u3000Ads",
        ],
    )
    def test_every_kind_of_whitespace_is_folded(self, name: str) -> None:
        assert normalize_name(name) == "remove ads"

    def test_compatibility_normalization(self) -> None:
        assert normalize_name("Ｒｅｍｏｖｅ Ａｄｓ") == "remove ads"
        assert normalize_name("PoKe\u0301Coins") == normalize_name("PokéCoins")

    def test_key_content_is_never_removed(self) -> None:
        assert normalize_name("100 PokéCoins") != normalize_name("550 PokéCoins")
        assert normalize_name("1 个月会员") != normalize_name("12 个月会员")
        assert normalize_name("Bundle (Small)") != normalize_name("Bundle")
        assert normalize_name("Offer-") != normalize_name("Offer")
        assert normalize_name("A+B") != normalize_name("A B")

    def test_members_use_the_same_normalization(self) -> None:
        assert member("US", "Remove  Ads") == member("us", "remove ads")
        assert member("JP", "１００ ポケコイン") == member("jp", "100 ポケコイン")

    def test_region_items_use_the_same_normalization(self) -> None:
        us, gb = item("us", "Remove  Ads"), item("gb", "remove ads")

        assert us.normalized_name == gb.normalized_name == member("us", "Remove Ads").name


class TestTidyRegion:
    def test_identical_entries_become_one_with_a_repeat_count(self) -> None:
        kept, conflicts = tidy_region(page_items("bilibili_cn", "cn"))

        assert conflicts == []
        assert len(kept) == 7
        repeated = next(entry for entry in kept if entry.name == "连续包月大会员")
        assert repeated.repeat_count == 4  # 页面上实际有 4 条一模一样的

    def test_exactly_three_identical_entries(self) -> None:
        items = [item("cn", "连续包月大会员", "15 CNY") for _ in range(3)]

        kept, conflicts = tidy_region(items)

        assert conflicts == []
        assert len(kept) == 1
        assert kept[0].repeat_count == 3

    def test_same_name_different_price_is_a_conflict_for_the_whole_group(self) -> None:
        items = page_items("pokemon_us", "us")
        tickets = [entry.price.amount_text for entry in items if entry.name == "Event Ticket"]
        assert sorted(tickets) == ["1.99", "4.99"]

        kept, conflicts = tidy_region(items)

        assert [entry.item.name for entry in conflicts] == ["Event Ticket", "Event Ticket"]
        assert {entry.reason for entry in conflicts} == {CONFLICT_REASON}
        assert "Event Ticket" not in [entry.name for entry in kept]

    def test_partial_overlap_is_still_a_conflict(self) -> None:
        items = [
            item("us", "Ticket", "4.99 USD"),
            item("us", "Ticket", "1.99 USD"),
            item("us", "ticket", "4.99 USD"),
        ]

        kept, conflicts = tidy_region(items)

        assert kept == []
        assert len(conflicts) == 3

    def test_different_currency_is_a_conflict(self) -> None:
        items = [item("us", "Gem", "1.00 USD"), item("us", "Gem", "1.00 EUR")]

        kept, conflicts = tidy_region(items)

        assert kept == []
        assert len(conflicts) == 2

    def test_same_name_with_different_product_ids_is_not_a_conflict(self) -> None:
        items = [
            item("us", "Bundle", "1.00 USD", product_id="a"),
            item("us", "Bundle", "2.00 USD", product_id="b"),
        ]

        kept, conflicts = tidy_region(items)

        assert conflicts == []
        assert len(kept) == 2

    def test_case_only_difference_merges(self) -> None:
        items = [item("us", "Remove Ads", "1.00 USD"), item("us", "remove ads", "1.00 USD")]

        kept, conflicts = tidy_region(items)

        assert conflicts == []
        assert kept[0].repeat_count == 2
        assert kept[0].name == "Remove Ads"


class TestCascade:
    def test_same_product_id_wins_over_different_names(self) -> None:
        items = [
            item("us", "100 Coins", product_id="coin100"),
            item("jp", "100 コイン", "300 JPY", product_id="coin100"),
        ]

        assert outline(match_items(items)) == [("apple:coin100", ID, ("us", "jp"))]

    def test_same_name_with_different_product_ids_stays_apart(self) -> None:
        items = [item("us", "Bundle", product_id="a"), item("jp", "Bundle", product_id="b")]

        assert [p.product_key for p in match_items(items).products] == ["apple:a", "apple:b"]

    def test_same_name_in_three_regions_is_one_product(self) -> None:
        result = match_items([item(region, "Remove Ads") for region in ("us", "gb", "de")])

        assert outline(result) == [("name:remove ads", NAME, ("us", "gb", "de"))]
        assert result.unmatched == ()
        assert result.group_version == 0

    def test_manual_group_beats_name(self) -> None:
        groups, group = create_group(
            EMPTY_GROUPS,
            [
                member("jp", "100 ポケコイン"),
                member("us", "100 PokéCoins"),
                member("kr", "100 PokéCoins"),
            ],
        )
        items = [
            item("jp", "100 ポケコイン", "140 JPY"),
            item("us", "100 PokéCoins"),
            item("kr", "100 PokéCoins", "1300 KRW"),
            item("us", "550 PokéCoins", "4.99 USD"),
        ]

        result = match_items(items, groups)

        assert outline(result) == [(group.group_id, GROUP, ("jp", "us", "kr"))]
        assert names(result) == ["550 PokéCoins"]  # 只有一个地区有它，归不到任何商品
        assert result.group_version == 1

    def test_translated_name_without_a_group_is_unmatched_with_a_candidate(self) -> None:
        items = [
            item("jp", "100 ポケコイン", "140 JPY"),
            item("us", "100 PokéCoins"),
            item("gb", "100 PokéCoins"),
        ]

        result = match_items(items)

        assert names(result) == ["100 ポケコイン"]
        assert result.unmatched[0].reason == SINGLETON_REASON
        assert [c.product_key for c in result.unmatched[0].candidates] == ["name:100 pokécoins"]

    def test_order_and_price_are_not_evidence(self) -> None:
        items = [item("us", "Small Pack", "0.99 USD"), item("de", "Kleines Paket", "0.99 EUR")]

        result = match_items(items)

        assert result.products == ()
        assert sorted(names(result)) == ["Kleines Paket", "Small Pack"]
        assert all(entry.candidates == () for entry in result.unmatched)

    def test_matching_is_per_application(self) -> None:
        items = [item("us", "Remove Ads"), item("gb", "Remove Ads")]

        # 两个应用各自归并，互不影响
        assert (
            outline(match_items(items))
            == outline(match_items(items))
            == [("name:remove ads", NAME, ("us", "gb"))]
        )

    def test_same_name_as_a_manual_product_but_outside_its_group(self) -> None:
        groups, group = create_group(
            EMPTY_GROUPS, [member("us", "Remove Ads"), member("jp", "広告削除")], label="去广告"
        )
        items = [
            item("us", "Remove Ads"),
            item("jp", "広告削除", "160 JPY"),
            item("gb", "Remove Ads"),
        ]

        result = match_items(items, groups)

        assert [p.product_key for p in result.products] == [group.group_id]
        assert names(result) == ["Remove Ads"]
        assert reasons(result) == [RESERVED_REASON]

    def test_same_name_as_an_id_product_but_without_an_id(self) -> None:
        items = [item("us", "Bundle", product_id="x"), item("gb", "Bundle")]

        result = match_items(items)

        assert [p.product_key for p in result.products] == ["apple:x"]
        assert reasons(result) == [RESERVED_REASON]

    def test_conflicting_entries_stay_unmatched_even_inside_a_group(self) -> None:
        groups, _ = create_group(EMPTY_GROUPS, [member("us", "Ticket"), member("gb", "Ticket")])
        items = [
            item("us", "Ticket", "4.99 USD"),
            item("us", "Ticket", "1.99 USD"),
            item("gb", "Ticket"),
        ]

        result = match_items(items, groups)

        assert names(result) == ["Ticket", "Ticket"]
        assert reasons(result) == [CONFLICT_REASON, CONFLICT_REASON]
        assert [p.regions for p in result.products] == [("gb",)]

    def test_subscription_periods_stay_apart(self) -> None:
        items = [item("cn", "1 个月会员", "6 CNY"), item("cn", "12 个月会员", "68 CNY")]

        result = match_items(items)

        assert result.products == ()
        assert len(result.unmatched) == 2

    def test_every_product_carries_a_stable_key_and_name(self) -> None:
        items = [
            item("us", "Remove Ads"),
            item("gb", "remove  ads"),
            item("jp", "広告削除", "160 JPY"),
            item("us", "Coin Pack", product_id="pack1"),
            item("de", "Münzenpaket", "0.99 EUR", product_id="pack1"),
        ]

        first, second = match_items(items), match_items(list(items))

        assert first == second
        assert [(p.product_key, p.display_name) for p in first.products] == [
            ("name:remove ads", "Remove Ads"),
            ("apple:pack1", "Coin Pack"),
        ]

    def test_results_distinguish_methods_and_reasons(self) -> None:
        groups, _ = create_group(
            EMPTY_GROUPS, [member("us", "Starter"), member("jp", "スターター")]
        )
        items = [
            item("us", "Remove Ads"),
            item("gb", "Remove Ads"),
            item("us", "Starter"),
            item("jp", "スターター", "160 JPY"),
            item("de", "Bundle", product_id="b1"),
            item("kr", "번들", "1300 KRW", product_id="b1"),
            item("kr", "보석", "2200 KRW"),
            item("tr", "Coin", "9.99 TRY"),
            item("tr", "coin", "19.99 TRY"),
        ]

        result = match_items(items, groups)

        assert {p.method for p in result.products} == {ID, GROUP, NAME}
        assert reasons(result) == [CONFLICT_REASON, CONFLICT_REASON, SINGLETON_REASON]


class TestManualGroups:
    def test_create_a_group(self) -> None:
        groups, group = create_group(
            EMPTY_GROUPS,
            [
                member("jp", "100 ポケコイン"),
                member("us", "100 PokéCoins"),
                member("kr", "100 PokéCoins"),
            ],
            new_id=lambda: "group:coins100",
        )

        assert groups.version == 1
        assert group.group_id == "group:coins100"
        assert len(group.members) == 3
        assert group.target is None

    def test_attaching_to_a_name_matched_product_keeps_its_key(self) -> None:
        items = [
            item("us", "Remove Ads"),
            item("gb", "Remove Ads"),
            item("jp", "広告削除", "160 JPY"),
        ]
        before = match_items(items)
        assert names(before) == ["広告削除"]

        groups, _ = attach_to_product(EMPTY_GROUPS, [member("jp", "広告削除")], "name:remove ads")
        after = match_items(items, groups)

        assert before.product("name:remove ads").regions == ("us", "gb")
        assert after.product("name:remove ads").method is GROUP
        assert after.product("name:remove ads").regions == ("us", "gb", "jp")
        assert after.group_version == 1

    def test_member_already_in_another_group_is_rejected(self) -> None:
        groups, _ = create_group(
            EMPTY_GROUPS, [member("jp", "100 ポケコイン")], new_id=lambda: "group:a"
        )
        snapshot = groups

        with pytest.raises(GroupError) as excinfo:
            create_group(
                groups,
                [member("us", "100 PokéCoins"), member("jp", "100 ポケコイン")],
                new_id=lambda: "group:b",
            )

        assert "已属于分组 group:a" in str(excinfo.value)
        assert groups == snapshot  # 两个分组都不变
        with pytest.raises(GroupError):
            remove_group(groups, "group:b")

    def test_adding_an_existing_member_to_the_same_group_is_a_no_op(self) -> None:
        groups, group = create_group(EMPTY_GROUPS, [member("us", "A")])

        updated = add_members(groups, group.group_id, [member("us", "a")])

        assert updated.groups[0].members == group.members
        assert updated.version == groups.version + 1

    def test_attaching_a_member_that_already_belongs_to_a_group_is_rejected(self) -> None:
        groups, _ = create_group(EMPTY_GROUPS, [member("jp", "広告削除")], new_id=lambda: "group:a")

        with pytest.raises(GroupError):
            attach_to_product(groups, [member("jp", "広告削除")], "name:remove ads")

    def test_unknown_group_and_empty_membership_are_rejected(self) -> None:
        with pytest.raises(GroupError):
            add_members(EMPTY_GROUPS, "group:nope", [member("us", "A")])
        with pytest.raises(GroupError):
            create_group(EMPTY_GROUPS, [])

    def test_version_increases_and_is_recorded_in_results(self) -> None:
        items = [item("jp", "100 ポケコイン", "140 JPY"), item("us", "100 PokéCoins")]
        groups, group = create_group(EMPTY_GROUPS, [member("us", "100 PokéCoins")])
        first = match_items(items, groups)

        grown = add_members(groups, group.group_id, [member("jp", "100 ポケコイン")])
        second = match_items(items, grown)

        versions = (groups.version, grown.version, first.group_version, second.group_version)
        assert versions == (1, 2, 1, 2)
        assert grown.groups[0].members == (
            member("jp", "100 ポケコイン"),
            member("us", "100 PokéCoins"),
        )
        assert len(second.product(group.group_id).items) == 2

    def test_regrouping_does_not_overwrite_the_previous_result(self) -> None:
        items = [
            item("jp", "100 ポケコイン", "140 JPY"),
            item("us", "100 PokéCoins"),
            item("kr", "100 PokéCoins", "1300 KRW"),
        ]
        members = [member("jp", "100 ポケコイン"), member("us", "100 PokéCoins")]
        groups, group = create_group(EMPTY_GROUPS, members)
        first = match_items(items, groups)
        frozen = match_items(items, groups)

        grown = add_members(groups, group.group_id, [member("kr", "100 PokéCoins")])
        second = match_items(items, grown)

        assert first == frozen  # 此前的结果没有变
        assert first.product(group.group_id).regions == ("jp", "us")
        assert second.product(group.group_id).regions == ("jp", "us", "kr")

    def test_removing_a_group_restores_automatic_matching(self) -> None:
        items = [item("jp", "100 ポケコイン", "140 JPY"), item("us", "100 PokéCoins")]
        members = [member("jp", "100 ポケコイン"), member("us", "100 PokéCoins")]
        groups, group = create_group(EMPTY_GROUPS, members)

        restored = match_items(items, remove_group(groups, group.group_id))

        assert restored.products == ()
        assert len(restored.unmatched) == 2

    def test_group_ids_do_not_collide(self) -> None:
        ids = iter(["group:x", "group:x", "group:y"])
        groups, first = create_group(EMPTY_GROUPS, [member("us", "A")], new_id=lambda: next(ids))
        _, second = create_group(groups, [member("gb", "B")], new_id=lambda: next(ids))

        assert (first.group_id, second.group_id) == ("group:x", "group:y")

    def test_default_ids_are_unique(self) -> None:
        groups, first = create_group(EMPTY_GROUPS, [member("us", "A")])
        _, second = create_group(groups, [member("gb", "B")])

        assert first.group_id.startswith("group:")
        assert first.group_id != second.group_id

    def test_group_label_becomes_the_display_name(self) -> None:
        members = [member("jp", "100 ポケコイン"), member("us", "100 PokéCoins")]
        groups, _ = create_group(EMPTY_GROUPS, members, label="100 coins")

        result = match_items([item("jp", "100 ポケコイン"), item("us", "100 PokéCoins")], groups)

        assert result.products[0].display_name == "100 coins"

    def test_a_single_present_member_still_forms_a_product(self) -> None:
        members = [member("jp", "100 ポケコイン"), member("us", "100 PokéCoins")]
        groups, _ = create_group(EMPTY_GROUPS, members)

        result = match_items([item("jp", "100 ポケコイン")], groups)

        assert [p.method for p in result.products] == [GROUP]
        assert result.unmatched == ()

    def test_invalid_members_are_rejected(self) -> None:
        with pytest.raises(ValueError):
            member("usa", "A")
        with pytest.raises(ValueError):
            member("us", "   ")


class TestCandidates:
    def test_candidate_by_shared_words(self) -> None:
        items = [
            item("us", "Remove Ads"),
            item("gb", "Remove Ads"),
            item("de", "Remove Banner Ads"),
        ]

        result = match_items(items)

        (entry,) = result.unmatched
        assert [c.product_key for c in entry.candidates] == ["name:remove ads"]

    def test_candidates_are_capped(self) -> None:
        items = [item("cn", "Remove Ads")]
        for suffix in ("Free", "Pro", "Plus", "Lite", "Max"):
            items += [item("us", f"Remove Ads {suffix}"), item("gb", f"Remove Ads {suffix}")]

        result = match_items(items)

        assert len(result.products) == 5
        (entry,) = result.unmatched
        assert len(entry.candidates) == 3


class TestRealPages:
    def test_bilibili_duplicates(self) -> None:
        result = match_items(page_items("bilibili_cn", "cn"))

        repeated = [e for e in result.unmatched if e.item.name == "连续包月大会员"]
        assert repeated[0].item.repeat_count == 4

    def test_pokemon_us_same_name_different_price(self) -> None:
        result = match_items(page_items("pokemon_us", "us"))

        tickets = [e for e in result.unmatched if e.item.name == "Event Ticket"]
        assert len(tickets) == 2
        assert {entry.reason for entry in tickets} == {CONFLICT_REASON}
        assert "Event Ticket" not in [p.display_name for p in result.products]
