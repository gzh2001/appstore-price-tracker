"""离线链路入口的端到端测试：页面与汇率进去，比价结果与未匹配清单出来。

覆盖 AC-04～10、13、14 与 AC-23 的判定部分。
"""

import asyncio
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from appstore_tracker.domain import MatchMethod, PriceStatus, RegionStatus
from appstore_tracker.exchange import ExchangeService, Quote, Rate, RateBatch
from appstore_tracker.matching import (
    CONFLICT_REASON,
    EMPTY_GROUPS,
    SINGLETON_REASON,
    attach_to_product,
    create_group,
    member,
)
from appstore_tracker.service import (
    BASELINE_UNAVAILABLE,
    ComparisonRun,
    ProductComparison,
    RegionPage,
    RegionPrice,
    run_offline,
)
from appstore_tracker.storefronts import StorefrontCatalog, UnknownStorefrontError
from page_factory import CLASS, fixture, with_names, with_prices

APP = "6475594930"
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)
CATALOG = StorefrontCatalog.load(
    Path(__file__).resolve().parents[2] / "config" / "storefronts.yaml"
)
JUNO_REGIONS = "au br cn de gb hk id in jp kr my ph pk ru th tr tw ua us vn".split()  # 共 20 个
JUNO_PRODUCTS = sorted(["Engineer Bundle", "Sandbox Bundle", "Remove Ads", "Career Bundle"])
NAME = MatchMethod.NORMALIZED_NAME
VALID = PriceStatus.VALID
URL = f"https://apps.apple.com/{{}}/app/id{APP}"

# 示例汇率：1 CNY 等于多少本地货币。只为测试，不是真实汇率。
RATES = {
    "USD": "0.14",
    "AUD": "0.21",
    "TWD": "4.40",
    "HKD": "1.10",
    "JPY": "20",
    "KRW": "200",
    "INR": "12",
    "IDR": "2000",
    "VND": "3550",
    "PHP": "7.90",
    "MYR": "0.60",
    "THB": "4.90",
    "PKR": "39",
    "BRL": "0.78",
    "GBP": "0.11",
    "EUR": "0.13",
    "TRY": "10",
    "RUB": "12.5",
}
FIXTURE_FOR_REGION = {"cn": "juno_404_shell"}  # Juno 在中国大陆返回的是 404 空壳页


def page(
    region: str,
    html: str | None = None,
    *,
    status: RegionStatus | None = None,
    product_ids: dict[str, str] | None = None,
) -> RegionPage:
    """构造一个地区的页面；默认取 Juno 在该地区的样例。"""
    if html is None:
        html = fixture(FIXTURE_FOR_REGION.get(region, f"juno_{region}"))
    return RegionPage(region, html, URL.format(region), NOW, status, product_ids or {})


def batch(rates: dict[str, str] | None = None, **changes: object) -> RateBatch:
    """构造以 CNY 为基准的汇率批次；``changes`` 透传给 ``RateBatch``。"""
    table = RATES if rates is None else rates
    quotes = {code: Rate(code, Decimal(rate), TODAY) for code, rate in table.items()}
    return RateBatch("test", "CNY", NOW, rates=quotes, **changes)  # type: ignore[arg-type]


def run(
    pages: Sequence[RegionPage], rates: RateBatch | None = None, **options: object
) -> ComparisonRun:
    return run_offline(APP, pages, CATALOG, rates if rates is not None else batch(), **options)


def product(result: ComparisonRun, name: str) -> ProductComparison:
    return next(p for p in result.products if p.display_name == name)


def entry(result: ProductComparison, region: str) -> RegionPrice:
    return next(e for e in result.entries if e.region == region)


def valid_regions(result: ProductComparison) -> list[str]:
    return [e.region for e in result.entries if e.status is VALID]


def local(
    result: ComparisonRun, name: str, region: str
) -> tuple[str | None, str | None, str | None]:
    """某个商品在某个地区的（原始价格文本, 本地金额, 本地货币）。"""
    price = entry(product(result, name), region)
    return price.raw_price, price.local_amount_text, price.local_currency


class TestAc04Extraction:
    def test_names_prices_currencies_and_sources(self) -> None:
        result = run([page("us"), page("tr"), page("jp")])

        assert [p.display_name for p in result.products] == [
            "Engineer Bundle",
            "Sandbox Bundle",
            "Remove Ads",
            "Career Bundle",
        ]
        assert result.unmatched == ()
        assert local(result, "Engineer Bundle", "us") == ("$0.99", "0.99", "USD")
        assert local(result, "Engineer Bundle", "tr") == ("₺49,99", "49.99", "TRY")
        assert local(result, "Engineer Bundle", "jp") == ("¥150", "150", "JPY")
        for item in result.products:
            assert (item.method, item.requested_regions, item.valid_regions) == (NAME, 3, 3)
            for price in item.entries:
                assert price.source_url == URL.format(price.region)
                assert price.fetched_at == NOW
                assert price.raw_price is not None
                assert price.rate_date == TODAY


class TestAc05NumberFormats:
    @pytest.mark.parametrize(
        ("region", "name", "expected"),
        [
            ("tr", "Engineer Bundle", ("₺49,99", "49.99", "TRY")),
            ("id", "Engineer Bundle", ("Rp\u00a019ribu", "19000", "IDR")),
            ("kr", "Engineer Bundle", ("￦1,100", "1100", "KRW")),
            ("br", "Sandbox Bundle", ("R$\u00a019,90", "19.90", "BRL")),
            ("vn", "Engineer Bundle", ("29.000đ", "29000", "VND")),
            ("pk", "Career Bundle", ("Rs\u00a01,300.00", "1300.00", "PKR")),
            ("ua", "Engineer Bundle", ("0,99\u00a0USD", "0.99", "USD")),
            ("tw", "Engineer Bundle", ("$30.00", "30.00", "TWD")),
            ("au", "Engineer Bundle", ("$1.99", "1.99", "AUD")),
            ("hk", "Engineer Bundle", ("HK$\u00a08.00", "8.00", "HKD")),
            ("gb", "Engineer Bundle", ("£0.99", "0.99", "GBP")),
            ("my", "Engineer Bundle", ("RM4.90", "4.90", "MYR")),
            ("ph", "Engineer Bundle", ("₱\u00a049.00", "49.00", "PHP")),
        ],
    )
    def test_local_price_is_normalized(
        self, region: str, name: str, expected: tuple[str, str, str]
    ) -> None:
        result = run([page(region), page("de")])  # 至少两个地区有同名商品，才谈得上比价

        assert local(result, name, region) == expected
        assert entry(product(result, name), region).status is VALID


class TestAc06AmbiguousCurrencyAndUnparsablePrice:
    def test_raw_text_is_kept_and_the_price_is_not_ranked(self) -> None:
        broken = with_prices(
            fixture("juno_us"), {"Engineer Bundle": "Free", "Sandbox Bundle": "Rs 300.00"}
        )

        result = run([page("us", broken), page("gb")])

        unparsable = entry(product(result, "Engineer Bundle"), "us")
        assert unparsable.status is PriceStatus.PARSE_ERROR
        assert (unparsable.raw_price, unparsable.local_amount, unparsable.converted) == (
            "Free",
            None,
            None,
        )
        ambiguous = entry(product(result, "Sandbox Bundle"), "us")
        assert ambiguous.status is PriceStatus.PARSE_ERROR
        assert (ambiguous.raw_price, ambiguous.local_amount_text, ambiguous.local_currency) == (
            "Rs 300.00",
            "300.00",
            None,
        )
        assert ambiguous.converted is None
        assert [e.region for e in product(result, "Engineer Bundle").items] == [
            "gb",
            "us",
        ]  # 失败的排后面
        assert all(e.converted != 0 for p in result.products for e in p.entries)
        assert entry(product(result, "Remove Ads"), "us").status is VALID


class TestAc07Conversion:
    def test_two_hundred_yen_at_rate_twenty_is_ten_yuan(self) -> None:
        cheaper = with_prices(fixture("juno_jp"), {"Sandbox Bundle": "¥200"})

        result = run([page("us"), page("jp", cheaper)], batch({"JPY": "20", "USD": "0.14"}))

        price = entry(product(result, "Sandbox Bundle"), "jp")
        assert (price.local_amount, price.rate, price.converted) == (
            Decimal(200),
            Decimal(20),
            Decimal(10),
        )
        assert price.converted_text == "10.00"  # 展示时按人民币的两位小数

    def test_same_currency_is_not_requested(self) -> None:
        calls: list[tuple[str, tuple[str, ...]]] = []

        class Provider:
            name = "fake"

            async def fetch_rates(self, base: str, quotes: Sequence[str]) -> list[Quote]:
                calls.append((base, tuple(quotes)))
                return [Quote(code, Decimal(RATES[code]), TODAY) for code in quotes]

        yuan = {
            "Engineer Bundle": "¥6.00",
            "Sandbox Bundle": "¥18.00",
            "Remove Ads": "¥12.00",
            "Career Bundle": "¥30.00",
        }
        currencies = [
            c for region in ("us", "jp", "cn") for c in CATALOG.get(region).currency_codes
        ]
        rates = asyncio.run(ExchangeService(Provider()).get_rates("CNY", currencies))  # type: ignore[arg-type]

        assert calls == [("CNY", ("JPY", "USD"))]  # CNY 与基准货币相同，不请求
        result = run(
            [page("us"), page("jp"), page("cn", with_prices(fixture("juno_us"), yuan))], rates
        )
        price = entry(product(result, "Engineer Bundle"), "cn")

        assert price.status is VALID
        assert price.converted == price.local_amount == Decimal("6.00")
        assert (price.rate, price.rate_date) == (Decimal(1), None)


class TestAc08MissingRate:
    def test_a_currency_without_a_rate(self) -> None:
        result = run([page("us"), page("jp")], batch({"USD": "0.14"}))

        price = entry(product(result, "Engineer Bundle"), "jp")
        assert price.status is PriceStatus.FX_UNAVAILABLE
        assert (price.raw_price, price.local_amount_text) == ("¥150", "150")
        assert price.converted is None
        assert "缺汇率" in price.notes[0]
        assert entry(product(result, "Engineer Bundle"), "us").status is VALID

    def test_whole_provider_failure(self) -> None:
        result = run([page("us"), page("jp")], batch({}, error="汇率提供方返回 HTTP 500"))

        for item in result.products:
            assert item.valid_regions == 0
            assert all(e.status is PriceStatus.FX_UNAVAILABLE for e in item.entries)
            assert all(e.local_amount is not None for e in item.entries)  # 本地价格不受影响
            assert all(e.converted is None for e in item.entries)


class TestAc09SameProductId:
    RENAMED = {"Engineer Bundle": "エンジニア バンドル"}

    def test_same_id_with_different_names(self) -> None:
        result = run(
            [
                page("us", product_ids={"engineer bundle": "bundle.engineer"}),
                page(
                    "jp",
                    with_names(fixture("juno_jp"), self.RENAMED),
                    product_ids={"エンジニア バンドル": "bundle.engineer"},
                ),
            ]
        )

        bundle = next(p for p in result.products if p.product_key == "apple:bundle.engineer")
        assert (bundle.method, sorted(valid_regions(bundle))) == (
            MatchMethod.APPLE_ID,
            ["jp", "us"],
        )

    def test_without_verified_ids_the_translated_name_stays_unmatched(self) -> None:
        result = run([page("us"), page("jp", with_names(fixture("juno_jp"), self.RENAMED))])

        assert all(not p.product_key.startswith("apple:") for p in result.products)
        renamed = [u for u in result.unmatched if u.reason == SINGLETON_REASON]
        assert sorted(u.item.region for u in renamed) == ["jp", "us"]


class TestAc10NoWrongMerges:
    def test_same_name_conflict(self) -> None:
        result = run([page("us", fixture("pokemon_us"))], batch({"USD": "0.14"}))

        tickets = [u for u in result.unmatched if u.item.name == "Event Ticket"]
        assert len(tickets) == 2
        assert {u.reason for u in tickets} == {CONFLICT_REASON}

    def test_translated_name_without_confirmation(self) -> None:
        pages = [page("us", fixture("pokemon_us")), page("jp", fixture("pokemon_jp"))]

        result = run(pages, batch({"USD": "0.14", "JPY": "20"}))

        coins = [u for u in result.unmatched if u.item.name in ("100 PokéCoins", "100 ポケコイン")]
        assert sorted(u.item.region for u in coins) == ["jp", "us"]  # 译名没有被自动并进去
        assert all(u.reason == SINGLETON_REASON for u in coins)
        assert all("ポケコイン" not in p.display_name for p in result.products)

    def test_a_similar_unmatched_name_is_reported_as_unmatched(self) -> None:
        similar = with_names(fixture("juno_jp"), {"Remove Ads": "Remove Banner Ads"})

        result = run([page("us"), page("gb"), page("jp", similar)])

        assert valid_regions(product(result, "Remove Ads")) == ["gb", "us"]
        assert entry(product(result, "Remove Ads"), "jp").status is PriceStatus.UNMATCHED

    def test_a_translation_the_system_cannot_recognise_is_not_listed(self) -> None:
        translated = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})

        result = run([page("us"), page("gb"), page("jp", translated)])

        # 名称毫无字面关联时系统认不出它可能对应哪个商品，但条目留在未匹配清单里供人工分组
        assert entry(product(result, "Remove Ads"), "jp").status is PriceStatus.PRODUCT_NOT_LISTED
        leftover = next(u for u in result.unmatched if u.item.name == "広告削除")
        assert leftover.candidates == ()

    def test_different_subscription_periods(self) -> None:
        periods = {"Engineer Bundle": "1 个月会员", "Sandbox Bundle": "12 个月会员"}
        pages = [
            page("us", with_names(fixture("juno_us"), periods)),
            page("gb", with_names(fixture("juno_gb"), periods)),
        ]

        result = run(pages)

        monthly, yearly = product(result, "1 个月会员"), product(result, "12 个月会员")
        assert monthly.product_key != yearly.product_key
        assert [sorted(valid_regions(p)) for p in (monthly, yearly)] == [["gb", "us"], ["gb", "us"]]


class TestAc13StructureChanged:
    def test_broken_pages_are_not_mistaken_for_no_in_app_purchases(self) -> None:
        result = run([page("cn"), page("us", fixture("broken_structure"))])

        assert result.products == ()
        assert {s.status for s in result.snapshots.values()} == {RegionStatus.PARSE_ERROR}
        assert all(p.status is not PriceStatus.NO_IAP for p in result.pages.values())

    def test_one_broken_region(self) -> None:
        result = run([page("us"), page("gb"), page("cn")])

        price = entry(product(result, "Remove Ads"), "cn")
        assert price.status is PriceStatus.PARSE_ERROR
        assert price.converted is None
        assert price.local_amount is None
        assert valid_regions(product(result, "Remove Ads")) == ["gb", "us"]


class TestAc14RankingEdges:
    def test_tied_lowest_prices(self) -> None:
        us = with_prices(fixture("juno_us"), {"Engineer Bundle": "$7.00"})
        gb = with_prices(fixture("juno_gb"), {"Engineer Bundle": "£7.00"})

        result = run([page("us", us), page("gb", gb)], batch({"USD": "1", "GBP": "1"}))

        bundle = product(result, "Engineer Bundle")
        assert bundle.lowest_regions == ("gb", "us")
        assert bundle.lowest == Decimal(7)
        assert [e.is_lowest for e in bundle.entries] == [True, True]

    def test_zero_prices_mean_no_percentages(self) -> None:
        free = with_prices(fixture("juno_us"), {"Engineer Bundle": "$0.00"})

        result = run([page("us", free), page("gb")], batch({"USD": "1", "GBP": "1"}))

        bundle = product(result, "Engineer Bundle")
        assert bundle.lowest == Decimal(0)
        assert all(e.premium_vs_lowest is None for e in bundle.entries)

    def test_missing_values_are_not_zeroes_and_sort_last(self) -> None:
        result = run([page("us"), page("jp")], batch({"USD": "0.14"}))

        bundle = product(result, "Engineer Bundle")
        assert [e.region for e in bundle.items] == ["us", "jp"]
        assert bundle.items[1].converted is None
        assert bundle.incomparable_regions == 1


class TestAc23RateDates:
    def test_stale_rate_keeps_working_and_is_flagged(self) -> None:
        old = TODAY - timedelta(days=5)
        quotes = {
            "USD": Rate("USD", Decimal("0.14"), TODAY),
            "JPY": Rate("JPY", Decimal(20), old, stale=True),
        }

        result = run([page("us"), page("jp")], RateBatch("test", "CNY", NOW, rates=quotes))

        price = entry(product(result, "Engineer Bundle"), "jp")
        assert price.status is VALID
        assert price.rate_date == old
        assert str(old) in price.notes[0]
        assert f"JPY 的汇率已过期：汇率日期是 {old}" in result.rate_notes

    def test_mixed_dates_are_flagged_with_each_date(self) -> None:
        yesterday = TODAY - timedelta(days=1)
        quotes = {
            "USD": Rate("USD", Decimal("0.14"), TODAY),
            "JPY": Rate("JPY", Decimal(20), yesterday),
        }

        result = run([page("us"), page("jp")], RateBatch("test", "CNY", NOW, rates=quotes))

        assert result.rate_notes == (f"各货币的汇率日期不一致：JPY {yesterday}、USD {TODAY}",)


class TestTwentyRegionsOfOneApp:
    def test_every_region_of_the_catalog_runs_end_to_end(self) -> None:
        pages = [page("cn", status=RegionStatus.UNAVAILABLE)]
        pages += [page(region) for region in JUNO_REGIONS if region != "cn"]

        result = run(pages, baseline_region="cn")

        assert (result.app_id, result.target_currency) == (APP, "CNY")
        assert sorted(p.display_name for p in result.products) == JUNO_PRODUCTS
        assert result.unmatched == ()
        for item in result.products:
            assert (item.requested_regions, item.valid_regions) == (20, 19)
            assert item.status_counts == {"VALID": 19, "APP_UNAVAILABLE": 1}
            assert item.baseline_note == BASELINE_UNAVAILABLE
            assert len(item.lowest_regions) == 1
            assert all(e.saving_vs_baseline is None for e in item.entries)

    def test_page_currencies_match_the_storefront_defaults(self) -> None:
        result = run([page(region) for region in JUNO_REGIONS if region != "cn"])

        seen = {e.region: e.local_currency for e in product(result, "Remove Ads").entries}

        assert len(seen) == 19
        assert all(seen[code] == CATALOG.get(code).default_currency for code in seen)

    def test_the_404_shell_alone_is_a_parse_failure_not_an_availability_verdict(self) -> None:
        result = run([page("cn")])

        assert result.snapshots["cn"].status is RegionStatus.PARSE_ERROR  # 可用性要靠抓取方判定


class TestManualGroupsFlow:
    def test_grouping_translated_names_makes_them_comparable(self) -> None:
        pages = [page("us", fixture("pokemon_us")), page("jp", fixture("pokemon_jp"))]
        rates = batch({"USD": "0.14", "JPY": "20"})
        assert run(pages, rates).unmatched  # 译名各自成不了商品

        members = [member("jp", "100 ポケコイン"), member("us", "100 PokéCoins")]
        groups, group = create_group(EMPTY_GROUPS, members)

        result = run(pages, rates, groups=groups)

        coins = next(p for p in result.products if p.product_key == group.group_id)
        assert (coins.method, sorted(valid_regions(coins))) == (
            MatchMethod.MANUAL_GROUP,
            ["jp", "us"],
        )

    def test_attaching_an_item_to_an_existing_product(self) -> None:
        translated = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
        pages = [page("us"), page("gb"), page("jp", translated)]

        groups, _ = attach_to_product(EMPTY_GROUPS, [member("jp", "広告削除")], "name:remove ads")

        result = run(pages, groups=groups)

        ads = product(result, "Remove Ads")
        assert (ads.method, sorted(valid_regions(ads))) == (
            MatchMethod.MANUAL_GROUP,
            ["gb", "jp", "us"],
        )

    def test_a_new_group_reserves_its_name(self) -> None:
        members = [member("us", "Remove Ads"), member("jp", "Remove Ads")]
        groups, _ = create_group(EMPTY_GROUPS, members, new_id=lambda: "group:ads")

        result = run([page("us"), page("jp"), page("gb")], groups=groups)

        ads = next(p for p in result.products if p.product_key == "group:ads")
        assert (ads.method, ads.valid_regions) == (MatchMethod.MANUAL_GROUP, 2)
        # 英国区的 Remove Ads 不在分组里：不自动并入
        assert entry(ads, "gb").status is PriceStatus.UNMATCHED


class TestInputChecks:
    def test_the_same_region_twice_is_rejected(self) -> None:
        with pytest.raises(ValueError):
            run([page("us"), page("us")])

    def test_unknown_region_is_rejected(self) -> None:
        with pytest.raises(UnknownStorefrontError):
            run([RegionPage("zz", fixture("juno_us"))])

    def test_class_names_do_not_matter(self) -> None:
        result = run([page("us", CLASS.sub("", fixture("juno_us"))), page("gb")])

        assert sorted(valid_regions(product(result, "Remove Ads"))) == ["gb", "us"]
        assert result.unmatched == ()
