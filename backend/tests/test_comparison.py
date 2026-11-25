"""price-comparison 规格：地区价格状态、范围统计、排名与汇总、涨幅与基准、筛选与分页、可追溯。"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from appstore_tracker.domain import MatchMethod, PriceParseStatus, PriceStatus, RegionStatus
from appstore_tracker.exchange import Rate, RateBatch
from appstore_tracker.matching import Candidate, MatchedItem, Product, UnmatchedItem, normalize_name
from appstore_tracker.pricing import Price
from appstore_tracker.service import (
    BASELINE_UNAVAILABLE,
    RATE_DIRECTION,
    ComparisonFilter,
    ProductComparison,
    RegionPrice,
    RegionSnapshot,
    SortOrder,
    compare_product,
)

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)
NAME = MatchMethod.NORMALIZED_NAME
OK = PriceParseStatus.OK
SUCCESS = RegionStatus.SUCCESS
URL = "https://apps.apple.com/{}/app/id6475594930"


def product(
    prices: dict[str, str], *, key: str = "name:remove ads", name: str = "Remove Ads"
) -> Product:
    """构造一个标准商品；``prices`` 是 地区 → ``金额 货币``，顺序即条目顺序。"""
    items = []
    for region, text in prices.items():
        amount, currency = text.split(" ")
        items.append(
            MatchedItem(
                region, name, normalize_name(name), Price(text, Decimal(amount), currency, OK), None
            )
        )
    return Product(key, name, NAME, tuple(items))


def batch(rates: dict[str, str], base: str = "CNY") -> RateBatch:
    """构造汇率批次；``rates`` 是 本地货币 → “1 基准货币等于多少本地货币”。"""
    quotes = {code: Rate(code, Decimal(rate), TODAY) for code, rate in rates.items()}
    return RateBatch("test", base, NOW, rates=quotes)


def snapshots(status: dict[str, RegionStatus]) -> dict[str, RegionSnapshot]:
    return {
        region: RegionSnapshot(region, state, URL.format(region), NOW)
        for region, state in status.items()
    }


def compare(
    item: Product,
    status: dict[str, RegionStatus] | None = None,
    rates: RateBatch | None = None,
    **options: object,
) -> ProductComparison:
    regions = status or dict.fromkeys((entry.region for entry in item.items), SUCCESS)
    return compare_product(item, [], snapshots(regions), rates or batch({}), **options)


def region(result: ProductComparison, code: str) -> RegionPrice:
    return next(entry for entry in result.entries if entry.region == code)


class TestRegionPriceStatus:
    def test_app_unavailable(self) -> None:
        result = compare(product({"us": "1.00 USD"}), {"us": RegionStatus.UNAVAILABLE})

        entry = region(result, "us")
        assert entry.status is PriceStatus.APP_UNAVAILABLE
        assert entry.converted is None
        assert entry.local_amount is None
        assert result.valid_regions == 0

    def test_missing_rate(self) -> None:
        result = compare(product({"jp": "150 JPY"}), rates=batch({"USD": "7"}))

        entry = region(result, "jp")
        assert entry.status is PriceStatus.FX_UNAVAILABLE
        assert entry.local_amount == Decimal(150)
        assert entry.converted is None
        assert "缺汇率" in entry.notes[0]

    def test_partial_parse_without_the_product(self) -> None:
        item = product({"us": "7.00 USD"})
        state = {"us": RegionStatus.PARTIAL_PARSE, "jp": RegionStatus.PARTIAL_PARSE}

        result = compare(item, state, batch({"USD": "1"}))

        assert region(result, "jp").status is PriceStatus.UNKNOWN
        assert region(result, "us").status is PriceStatus.VALID  # 已可靠获取的商品照常比价

    def test_product_not_listed(self) -> None:
        result = compare(product({"us": "7.00 CNY"}), {"us": SUCCESS, "jp": SUCCESS})

        assert region(result, "jp").status is PriceStatus.PRODUCT_NOT_LISTED
        assert region(result, "jp").converted is None

    def test_a_related_unmatched_item_means_unmatched(self) -> None:
        item = product({"us": "7.00 CNY"})
        leftover = MatchedItem(
            "jp", "Remove Ad", "remove ad", Price("¥160", Decimal(160), "JPY", OK), None
        )
        hint = (Candidate(item.product_key, "Remove Ads", 0.5),)
        state = snapshots({"us": SUCCESS, "jp": SUCCESS})

        result = compare_product(
            item, [UnmatchedItem(leftover, "没有其他地区的同名条目", hint)], state, batch({})
        )

        assert region(result, "jp").status is PriceStatus.UNMATCHED

    @pytest.mark.parametrize(
        "state", [RegionStatus.PENDING, RegionStatus.FETCHING, RegionStatus.RETRY_WAIT]
    )
    def test_regions_still_in_progress(self, state: RegionStatus) -> None:
        result = compare(product({"us": "7.00 CNY"}), {"us": SUCCESS, "jp": state})

        assert region(result, "jp").status is PriceStatus.PENDING
        assert region(result, "jp").converted is None
        assert [e.region for e in result.items if e.status is PriceStatus.VALID] == ["us"]

    @pytest.mark.parametrize(
        ("state", "expected"),
        [
            (RegionStatus.CANCELLED, PriceStatus.CANCELLED),
            (RegionStatus.NO_IAP, PriceStatus.NO_IAP),
            (RegionStatus.NOT_LISTED, PriceStatus.UNKNOWN),
            (RegionStatus.AVAILABILITY_UNKNOWN, PriceStatus.UNKNOWN),
            (RegionStatus.REGION_MISMATCH, PriceStatus.FETCH_FAILED),
            (RegionStatus.RATE_LIMITED, PriceStatus.FETCH_FAILED),
            (RegionStatus.ACCESS_DENIED, PriceStatus.FETCH_FAILED),
            (RegionStatus.NETWORK_ERROR, PriceStatus.FETCH_FAILED),
            (RegionStatus.PARSE_ERROR, PriceStatus.PARSE_ERROR),
        ],
    )
    def test_region_status_comes_first(self, state: RegionStatus, expected: PriceStatus) -> None:
        # 地区状态优先：即使留有条目，也按地区状态给出结论
        result = compare(product({"us": "7.00 CNY"}), {"us": state})

        assert region(result, "us").status is expected
        assert region(result, "us").converted is None

    def test_price_that_cannot_be_parsed(self) -> None:
        price = Price("Free", None, None, PriceParseStatus.AMOUNT_UNPARSED)
        broken = MatchedItem("us", "Remove Ads", "remove ads", price, None)
        item = Product("name:remove ads", "Remove Ads", NAME, (broken,))

        entry = region(compare(item), "us")

        assert entry.status is PriceStatus.PARSE_ERROR
        assert entry.raw_price == "Free"
        assert entry.local_amount is None
        assert entry.converted is None

    def test_price_without_a_currency(self) -> None:
        price = Price("300", Decimal(300), None, PriceParseStatus.CURRENCY_UNRESOLVED)
        unclear = MatchedItem("us", "Remove Ads", "remove ads", price, None)
        item = Product("name:remove ads", "Remove Ads", NAME, (unclear,))

        entry = region(compare(item), "us")

        assert entry.status is PriceStatus.PARSE_ERROR
        assert entry.local_amount == Decimal(300)
        assert entry.converted is None

    def test_valid_price(self) -> None:
        entry = region(compare(product({"jp": "150 JPY"}), rates=batch({"JPY": "20"})), "jp")

        assert entry.status is PriceStatus.VALID
        assert entry.converted == Decimal("7.5")
        assert entry.rate == Decimal(20)
        assert entry.rate_direction == RATE_DIRECTION
        assert entry.rate_date == TODAY

    def test_same_currency_needs_no_rate(self) -> None:
        entry = region(compare(product({"cn": "6.50 CNY"})), "cn")

        assert entry.status is PriceStatus.VALID
        assert (entry.converted, entry.rate, entry.rate_date) == (Decimal("6.50"), Decimal(1), None)


class TestScopeCounts:
    def test_counts_add_up(self) -> None:
        item = product({"us": "1.00 USD", "gb": "1.00 GBP"})
        state = {"us": SUCCESS, "gb": SUCCESS, "cn": RegionStatus.UNAVAILABLE, "jp": SUCCESS}

        result = compare(item, state, batch({"USD": "7", "GBP": "9"}))

        assert result.status_counts == {"VALID": 2, "APP_UNAVAILABLE": 1, "PRODUCT_NOT_LISTED": 1}
        assert result.requested_regions == 4
        assert result.valid_regions == 2
        assert result.incomparable_regions == 2

    @pytest.mark.parametrize("state", list(RegionStatus))
    def test_every_region_is_counted_exactly_once(self, state: RegionStatus) -> None:
        result = compare(product({"us": "7.00 CNY"}), {"us": state, "jp": SUCCESS, "cn": SUCCESS})

        assert sum(result.status_counts.values()) == result.requested_regions == 3
        assert result.valid_regions + result.incomparable_regions == 3

    def test_no_valid_prices_at_all(self) -> None:
        state = {"us": RegionStatus.UNAVAILABLE, "cn": RegionStatus.UNAVAILABLE}

        result = compare(product({}), state, batch({}))

        assert result.lowest is result.highest is result.spread is None
        assert result.lowest_regions == ()
        assert {entry.status for entry in result.entries} == {PriceStatus.APP_UNAVAILABLE}
        assert all(entry.status is PriceStatus.APP_UNAVAILABLE for entry in result.items)

    def test_one_unavailable_region_does_not_disturb_the_others(self) -> None:
        item = product({"us": "49 USD", "gb": "18 GBP", "jp": "200 JPY"})  # 折算后 7、2、10
        state = {"us": SUCCESS, "gb": SUCCESS, "jp": SUCCESS, "cn": RegionStatus.UNAVAILABLE}
        result = compare(item, state, batch({"USD": "7", "GBP": "9", "JPY": "20"}))

        assert [e.region for e in result.items if e.status is PriceStatus.VALID] == [
            "gb",
            "us",
            "jp",
        ]
        assert result.incomparable_regions == 1
        assert (result.lowest, result.highest, result.spread) == (
            Decimal(2),
            Decimal(10),
            Decimal(8),
        )


RANKING_RATES = batch({"TRY": "10", "USD": "7", "JPY": "20"})
RANKING_PRICES = {"tr": "60 TRY", "us": "49 USD", "jp": "160 JPY"}  # 折算后 6.00、7.00、8.00


class TestRankingAndSummary:
    def test_default_order_is_ascending(self) -> None:
        result = compare(product(RANKING_PRICES), rates=RANKING_RATES)

        assert [entry.region for entry in result.items] == ["tr", "us", "jp"]
        assert [entry.converted for entry in result.items] == [Decimal(6), Decimal(7), Decimal(8)]

    def test_descending_order(self) -> None:
        result = compare(
            product(RANKING_PRICES), rates=RANKING_RATES, sort=SortOrder.CONVERTED_DESC
        )

        assert [entry.region for entry in result.items] == ["jp", "us", "tr"]

    def test_tied_lowest_prices_are_all_listed(self) -> None:
        result = compare(product({"tr": "60 TRY", "us": "42 USD"}), rates=RANKING_RATES)

        assert result.lowest_regions == ("tr", "us")
        assert region(result, "tr").is_lowest is True
        assert region(result, "us").is_lowest is True

    def test_unrounded_values_decide(self) -> None:
        result = compare(product({"a": "6.664 CNY", "b": "6.661 CNY"}))

        assert [e.converted_text for e in result.items] == ["6.66", "6.66"]
        assert result.lowest_regions == ("b",)
        assert region(result, "a").is_lowest is False
        assert [e.region for e in result.items] == ["b", "a"]

    def test_highest_and_spread(self) -> None:
        result = compare(product(RANKING_PRICES), rates=RANKING_RATES)

        assert result.highest_regions == ("jp",)
        assert (result.highest, result.spread) == (Decimal(8), Decimal(2))
        assert region(result, "jp").is_highest is True

    def test_premium_against_the_lowest_price(self) -> None:
        result = compare(
            product({"tr": "70 TRY", "us": "84 USD"}), rates=batch({"TRY": "10", "USD": "10"})
        )

        assert region(result, "tr").premium_vs_lowest == Decimal(0)
        assert region(result, "us").premium_vs_lowest == Decimal("0.2")  # 20%

    def test_zero_lowest_price_means_no_premium(self) -> None:
        item = product({"tr": "0 TRY", "us": "84 USD"})
        result = compare(item, rates=batch({"TRY": "10", "USD": "10"}))

        assert result.lowest == Decimal(0)
        assert all(entry.premium_vs_lowest is None for entry in result.entries)


class TestBaseline:
    def test_unusable_baseline(self) -> None:
        state = {"us": SUCCESS, "cn": RegionStatus.UNAVAILABLE}

        result = compare(
            product({"us": "7.00 USD"}), state, batch({"USD": "7"}), baseline_region="cn"
        )

        assert region(result, "us").saving_vs_baseline is None
        assert region(result, "us").baseline_difference is None
        assert result.baseline_note == BASELINE_UNAVAILABLE
        assert result.baseline_region == "cn"  # 不自动改用其他地区

    def test_difference_against_the_baseline(self) -> None:
        item = product({"cn": "8.00 CNY", "us": "7.00 CNY", "jp": "10.00 CNY"})

        result = compare(item, baseline_region="cn")

        us, jp = region(result, "us"), region(result, "jp")
        assert us.saving_vs_baseline == Decimal("0.125")  # 比基准省 12.5%
        assert us.baseline_difference == Decimal("-1.00")
        assert jp.saving_vs_baseline == Decimal("-0.25")
        assert jp.baseline_difference == Decimal("2.00")
        assert result.baseline_note is None

    def test_zero_baseline_price(self) -> None:
        result = compare(product({"cn": "0 CNY", "us": "7.00 CNY"}), baseline_region="cn")

        assert region(result, "us").saving_vs_baseline is None
        assert "折算价为 0" in result.baseline_note

    def test_baseline_outside_the_request(self) -> None:
        result = compare(
            product({"us": "7.00 USD"}), rates=batch({"USD": "7"}), baseline_region="cn"
        )

        assert region(result, "us").saving_vs_baseline is None
        assert "不在本次请求的地区内" in result.baseline_note

    def test_no_baseline(self) -> None:
        result = compare(product({"us": "7.00 USD"}), rates=batch({"USD": "7"}))

        assert result.baseline_region is None
        assert result.baseline_note is None
        assert region(result, "us").saving_vs_baseline is None


FILTER_RATES = batch({"TRY": "10", "USD": "7", "JPY": "20", "GBP": "9"})
FILTER_PRICES = {"tr": "60 TRY", "us": "49 USD", "jp": "160 JPY", "gb": "90 GBP"}  # 6、7、8、10


class TestFiltersAndPaging:
    def test_filtering_does_not_change_the_lowest_price(self) -> None:
        only_two = ComparisonFilter(regions=frozenset({"jp", "us"}))

        result = compare(product(FILTER_PRICES), rates=FILTER_RATES, filters=only_two)

        assert [entry.region for entry in result.items] == ["us", "jp"]
        assert result.lowest_regions == ("tr",)  # 土区仍然是最低价
        assert region(result, "us").premium_vs_lowest == Decimal(7) / Decimal(6) - 1
        assert result.total == 2

    def test_price_range(self) -> None:
        between = ComparisonFilter(min_converted=Decimal(5), max_converted=Decimal(9))

        result = compare(product(FILTER_PRICES), rates=FILTER_RATES, filters=between)

        assert [entry.region for entry in result.items] == ["tr", "us", "jp"]  # 6、7、8
        assert result.total == 3

    def test_filter_by_currency_region_status_and_method(self) -> None:
        item = product(FILTER_PRICES)
        state = {code: SUCCESS for code in FILTER_PRICES} | {"de": RegionStatus.UNAVAILABLE}

        by_currency = ComparisonFilter(currencies=frozenset({"TRY"}))
        by_status = ComparisonFilter(region_statuses=frozenset({RegionStatus.UNAVAILABLE}))
        by_method = ComparisonFilter(methods=frozenset({MatchMethod.APPLE_ID}))

        assert [
            e.region for e in compare(item, state, FILTER_RATES, filters=by_currency).items
        ] == ["tr"]
        assert [e.region for e in compare(item, state, FILTER_RATES, filters=by_status).items] == [
            "de"
        ]
        assert compare(item, state, FILTER_RATES, filters=by_method).items == ()

    def test_second_page(self) -> None:
        codes = [f"r{index:02d}" for index in range(25)]
        item = product({code: f"{index + 1} CNY" for index, code in enumerate(codes)})
        state = dict.fromkeys(codes, SUCCESS)

        first = compare(item, state, page=1, page_size=20)
        second = compare(item, state, page=2, page_size=20)

        assert len(second.items) == 5
        assert second.total == 25
        assert [e.region for e in second.items] == codes[20:]
        assert (second.lowest, second.highest, second.status_counts) == (
            first.lowest,
            first.highest,
            first.status_counts,
        )

    def test_a_page_beyond_the_end_is_empty(self) -> None:
        result = compare(product(FILTER_PRICES), rates=FILTER_RATES, page=3, page_size=20)

        assert result.items == ()
        assert result.total == 4

    @pytest.mark.parametrize(("page", "size"), [(0, None), (1, 0), (-1, None)])
    def test_paging_arguments_are_checked(self, page: int, size: int | None) -> None:
        with pytest.raises(ValueError):
            compare(product(FILTER_PRICES), rates=FILTER_RATES, page=page, page_size=size)

    def test_unranked_regions_are_kept_at_the_end(self) -> None:
        item = product({"tr": "60 TRY", "cn": "8.00 CNY"})
        state = {
            "tr": SUCCESS,
            "cn": SUCCESS,
            "us": RegionStatus.UNAVAILABLE,
            "jp": RegionStatus.PENDING,
        }

        result = compare(item, state, batch({"TRY": "10"}))

        # 有效价格在前，其余按状态、地区代码排在后面，不静默删除
        assert [e.region for e in result.items] == ["tr", "cn", "us", "jp"]
        assert [e.status for e in result.items[2:]] == [
            PriceStatus.APP_UNAVAILABLE,
            PriceStatus.PENDING,
        ]


class TestTraceability:
    def test_valid_price(self) -> None:
        entry = region(compare(product({"jp": "150 JPY"}), rates=batch({"JPY": "20"})), "jp")

        assert entry.source_url == URL.format("jp")
        assert entry.fetched_at == NOW
        assert entry.raw_price == "150 JPY"
        assert entry.method is NAME
        assert entry.rate == Decimal(20)
        assert entry.rate_date == TODAY

    def test_missing_rate_keeps_the_other_fields(self) -> None:
        entry = region(compare(product({"jp": "150 JPY"})), "jp")

        assert entry.rate is entry.rate_date is None
        assert entry.rate_direction is None
        assert (entry.source_url, entry.fetched_at) == (URL.format("jp"), NOW)
        assert (entry.raw_price, entry.method) == ("150 JPY", NAME)

    def test_stale_rate_is_flagged(self) -> None:
        old = TODAY - timedelta(days=5)
        rates = RateBatch(
            "test", "CNY", NOW, rates={"JPY": Rate("JPY", Decimal(20), old, stale=True)}
        )

        entry = region(compare(product({"jp": "150 JPY"}), rates=rates), "jp")

        assert entry.status is PriceStatus.VALID
        assert entry.rate_date == old
        assert "汇率已过期" in entry.notes[0]

    def test_amounts_are_decimal_strings(self) -> None:
        entry = region(compare(product({"br": "19.90 BRL"}), rates=batch({"BRL": "3"})), "br")

        assert entry.local_amount_text == "19.90"
        assert entry.converted_text == "6.63"  # 未舍入值是 6.6333…，展示时才舍入

    def test_the_rate_batch_is_bound_to_the_result(self) -> None:
        rates = batch({"JPY": "20"})

        assert compare(product({"jp": "150 JPY"}), rates=rates).rates is rates
