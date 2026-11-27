"""exchange-rates 规格：批量获取、方向与公式、有效汇率、批次、缓存、合并与限流、缺失与过期。"""

import asyncio
import json
from collections.abc import Awaitable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest

from appstore_tracker.exchange import (
    DEFAULT_BASE_URL,
    ExchangeService,
    FrankfurterProvider,
    ProviderError,
    Quote,
    RateBatch,
)

NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = NOW.date()


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def go[T](awaitable: Awaitable[T]) -> T:
    return asyncio.run(awaitable)


def provider_with(handler) -> FrankfurterProvider:
    return FrankfurterProvider(httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def body(*rows: dict, base: str = "CNY") -> str:
    return json.dumps([{"date": TODAY.isoformat(), "base": base, **row} for row in rows])


class TestFrankfurterProvider:
    def test_one_request_for_the_whole_set(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200, text=body({"quote": "JPY", "rate": 20}, {"quote": "TRY", "rate": 5.5})
            )

        quotes = go(provider_with(handler).fetch_rates("CNY", ["JPY", "TRY"]))

        assert len(seen) == 1
        assert seen[0].url == f"{DEFAULT_BASE_URL}/rates?base=CNY&quotes=JPY%2CTRY"
        assert quotes == [
            Quote("JPY", Decimal("20"), TODAY),
            Quote("TRY", Decimal("5.5"), TODAY),
        ]

    def test_numbers_are_parsed_as_decimal(self) -> None:
        provider = provider_with(
            lambda request: httpx.Response(200, text=body({"quote": "USD", "rate": 0.15}))
        )

        rate = go(provider.fetch_rates("CNY", ["USD"]))[0].rate

        assert type(rate) is Decimal
        assert rate == Decimal("0.15")
        assert str(rate) == "0.15"
        assert rate != Decimal(0.15)  # 不等于二进制浮点转出来的近似值

    def test_error_status(self) -> None:
        provider = provider_with(lambda request: httpx.Response(503, text="later"))

        with pytest.raises(ProviderError) as excinfo:
            go(provider.fetch_rates("CNY", ["USD"]))

        assert "HTTP 503" in excinfo.value.reason

    def test_cannot_connect(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        with pytest.raises(ProviderError) as excinfo:
            go(provider_with(handler).fetch_rates("CNY", ["USD"]))

        assert "无法连接" in excinfo.value.reason

    @pytest.mark.parametrize("text", ["not json", '{"rates": []}', "[", ""])
    def test_unparsable_body(self, text: str) -> None:
        provider = provider_with(lambda request: httpx.Response(200, text=text))

        with pytest.raises(ProviderError):
            go(provider.fetch_rates("CNY", ["USD"]))

    @pytest.mark.parametrize("rate", ["0", "-1", "NaN", "Infinity", '"0.15"', "null", "true"])
    def test_invalid_rates(self, rate: str) -> None:
        text = f'[{{"base": "CNY", "quote": "USD", "date": "2026-11-24", "rate": {rate}}}]'
        provider = provider_with(lambda request: httpx.Response(200, text=text))

        quote = go(provider.fetch_rates("CNY", ["USD"]))[0]

        assert quote == Quote("USD", None, TODAY)

    def test_integer_rate_is_accepted(self) -> None:
        provider = provider_with(
            lambda request: httpx.Response(200, text=body({"quote": "JPY", "rate": 20}))
        )

        quotes = go(provider.fetch_rates("CNY", ["JPY"]))

        assert quotes == [Quote("JPY", Decimal(20), TODAY)]

    def test_entries_that_cannot_be_used_are_dropped(self) -> None:
        text = json.dumps(
            [
                "junk",
                {"base": "USD", "quote": "JPY", "rate": 1, "date": TODAY.isoformat()},
                {"base": "CNY", "quote": "", "rate": 1, "date": TODAY.isoformat()},
                {"base": "CNY", "quote": "TRY", "rate": 1, "date": "not a date"},
            ]
        )
        provider = provider_with(lambda request: httpx.Response(200, text=text))

        quotes = go(provider.fetch_rates("CNY", ["TRY", "JPY"]))

        assert quotes == [Quote("TRY", Decimal(1), None)]

    def test_currencies_are_fiat_only_sorted_and_uppercased(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(
                200,
                json=[
                    {"iso_code": "usd", "type": "currency", "name": "US Dollar"},
                    {"iso_code": "JPY", "type": "currency", "name": "Japanese Yen"},
                    {"iso_code": "BTC", "type": "crypto", "name": "Bitcoin"},
                    {"iso_code": "XAU", "type": "metal", "name": "Gold"},
                    {"iso_code": "", "type": "currency"},
                    {"type": "currency"},
                    {"iso_code": "EURO", "type": "currency"},
                ],
            )

        assert go(provider_with(handler).list_currencies()) == ["JPY", "USD"]
        assert seen[0].url == f"{DEFAULT_BASE_URL}/currencies"

    def test_currency_list_error_status(self) -> None:
        provider = provider_with(lambda request: httpx.Response(503))

        with pytest.raises(ProviderError, match="HTTP 503"):
            go(provider.list_currencies())

    def test_currency_list_must_be_an_array(self) -> None:
        provider = provider_with(lambda request: httpx.Response(200, json={"currencies": []}))

        with pytest.raises(ProviderError, match="不是数组"):
            go(provider.list_currencies())


class FakeProvider:
    """记录调用与在途数量。``omit`` 里的货币不返回，``quotes`` 非空时直接返回它。"""

    name = "fake"

    def __init__(
        self,
        *,
        days_old: dict[str, int] | None = None,
        hold: float = 0,
        omit: tuple[str, ...] = (),
        quotes: tuple[Quote, ...] = (),
    ) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.days_old = days_old or {}
        self.hold = hold
        self.omit = omit
        self.preset = quotes
        self.error: Exception | None = None
        self.currencies: list[str] | Exception = ["JPY", "USD", "CNY"]
        self.currency_calls = 0
        self.active = 0
        self.peak = 0

    async def list_currencies(self) -> list[str]:
        self.currency_calls += 1
        if isinstance(self.currencies, Exception):
            raise self.currencies
        return list(self.currencies)

    async def fetch_rates(self, base: str, quotes: Sequence[str]) -> list[Quote]:
        self.calls.append((base, tuple(quotes)))
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            await asyncio.sleep(self.hold)
            if self.error is not None:
                raise self.error
            if self.preset:
                return list(self.preset)
            wanted = [code for code in quotes if code not in self.omit]
            return [
                Quote(code, Decimal(20), TODAY - timedelta(days=self.days_old.get(code, 0)))
                for code in wanted
            ]
        finally:
            self.active -= 1


def service_with(provider: FakeProvider, clock: Clock | None = None, **options) -> ExchangeService:
    return ExchangeService(provider, clock=clock or Clock(), **options)


def get(service: ExchangeService, *currencies: str) -> RateBatch:
    return go(service.get_rates("CNY", currencies))


class TestBatchingAndConversion:
    def test_same_currency_is_not_requested(self) -> None:
        provider = FakeProvider()

        batch = get(service_with(provider), "CNY")

        assert provider.calls == []
        assert batch.convert(Decimal("12.50"), "CNY") == Decimal("12.50")

    def test_one_request_for_the_currency_set(self) -> None:
        provider = FakeProvider()
        currencies = ["USD", "JPY", "TRY"] * 14  # 42 个价格，3 种货币

        batch = get(service_with(provider), *currencies)

        assert provider.calls == [("CNY", ("JPY", "TRY", "USD"))]
        assert set(batch.rates) == {"USD", "JPY", "TRY"}

    def test_rate_means_units_of_local_currency_per_base(self) -> None:
        batch = get(service_with(FakeProvider()), "JPY")

        assert batch.rates["JPY"].rate == 20
        assert batch.convert(Decimal(200), "JPY") == Decimal(10)

    def test_deduplicates_and_ignores_case(self) -> None:
        provider = FakeProvider()

        go(service_with(provider).get_rates("cny", ["usd", "USD", " JPY "]))

        assert provider.calls == [("CNY", ("JPY", "USD"))]

    def test_batch_records_its_origin(self) -> None:
        provider = FakeProvider(days_old={"JPY": 0, "UAH": 1})

        batch = get(service_with(provider, Clock()), "JPY", "UAH")

        assert batch.provider == "fake"
        assert batch.base_currency == "CNY"
        assert batch.fetched_at == NOW
        assert batch.rates["JPY"].as_of == TODAY
        assert batch.rates["UAH"].as_of == TODAY - timedelta(days=1)

    def test_mixed_dates_are_flagged_and_each_date_kept(self) -> None:
        provider = FakeProvider(days_old={"JPY": 0, "UAH": 1})

        batch = get(service_with(provider), "JPY", "UAH")

        assert batch.mixed_dates is True
        assert batch.rates["JPY"].as_of == date(2026, 11, 24)
        assert batch.rates["UAH"].as_of == date(2026, 11, 23)

    def test_uniform_dates_are_not_flagged(self) -> None:
        assert get(service_with(FakeProvider()), "JPY", "USD").mixed_dates is False


class TestCache:
    def test_hit_within_ttl_keeps_the_original_fetch_time(self) -> None:
        provider = FakeProvider()
        clock = Clock()
        service = service_with(provider, clock)

        first = get(service, "USD")
        clock.now += timedelta(hours=5)
        second = get(service, "USD")

        assert len(provider.calls) == 1
        assert second is first
        assert second.fetched_at == NOW

    def test_expired_cache_is_refreshed(self) -> None:
        provider = FakeProvider()
        clock = Clock()
        service = service_with(provider, clock)

        get(service, "USD")
        clock.now += timedelta(hours=6, seconds=1)
        second = get(service, "USD")

        assert len(provider.calls) == 2
        assert second.fetched_at == clock.now

    def test_ttl_is_configurable(self) -> None:
        provider = FakeProvider()
        clock = Clock()
        service = service_with(provider, clock, cache_ttl=timedelta(minutes=1))

        get(service, "USD")
        clock.now += timedelta(minutes=2)
        get(service, "USD")

        assert len(provider.calls) == 2

    def test_a_different_quote_set_is_not_stitched_from_the_cache(self) -> None:
        provider = FakeProvider()
        service = service_with(provider)

        get(service, "USD", "JPY")
        batch = get(service, "USD", "TRY")

        assert provider.calls == [("CNY", ("JPY", "USD")), ("CNY", ("TRY", "USD"))]
        assert set(batch.rates) == {"USD", "TRY"}

    def test_cache_is_per_base(self) -> None:
        provider = FakeProvider()
        service = service_with(provider)

        get(service, "USD")
        go(service.get_rates("USD", ["CNY"]))

        assert provider.calls == [("CNY", ("USD",)), ("USD", ("CNY",))]


class TestCoalescingAndThrottling:
    def test_identical_concurrent_requests_share_one_call(self) -> None:
        provider = FakeProvider(hold=0.01)
        service = service_with(provider)

        async def scenario() -> list[RateBatch]:
            return await asyncio.gather(*(service.get_rates("CNY", ["USD"]) for _ in range(5)))

        batches = go(scenario())

        assert len(provider.calls) == 1
        assert len({id(batch) for batch in batches}) == 1

    def test_in_flight_requests_never_exceed_the_limit(self) -> None:
        provider = FakeProvider(hold=0.01)
        service = service_with(provider)
        sets = [["USD"], ["JPY"], ["TRY"], ["UAH"]]

        async def scenario() -> list[RateBatch]:
            return await asyncio.gather(*(service.get_rates("CNY", codes) for codes in sets))

        batches = go(scenario())

        assert provider.peak == 2
        assert all(batch.error is None for batch in batches)

    def test_limit_is_configurable(self) -> None:
        provider = FakeProvider(hold=0.01)
        service = service_with(provider, max_concurrency=3)

        async def scenario() -> list[RateBatch]:
            return await asyncio.gather(
                *(service.get_rates("CNY", [code]) for code in ("USD", "JPY", "TRY", "UAH", "GBP"))
            )

        go(scenario())

        assert provider.peak == 3

    def test_different_sets_are_not_merged(self) -> None:
        provider = FakeProvider(hold=0.01)
        service = service_with(provider)

        async def scenario() -> list[RateBatch]:
            return await asyncio.gather(
                service.get_rates("CNY", ["USD"]), service.get_rates("CNY", ["JPY"])
            )

        go(scenario())

        assert len(provider.calls) == 2


class TestMissingAndStaleRates:
    def test_a_currency_without_a_rate(self) -> None:
        provider = FakeProvider(omit=("TRY",))

        batch = get(service_with(provider), "JPY", "TRY")

        assert batch.convert(Decimal(10), "TRY") is None
        assert batch.convert(Decimal(10), "JPY") == Decimal("0.5")
        assert "没有返回" in batch.failure_reason("TRY")
        assert batch.failure_reason("JPY") is None

    def test_invalid_rate_is_missing(self) -> None:
        batch = get(service_with(FakeProvider(quotes=(Quote("USD", None, TODAY),))), "USD")

        assert batch.rates == {}
        assert batch.missing == {"USD": "提供方返回的汇率无效"}

    def test_undated_rate_is_missing(self) -> None:
        batch = get(service_with(FakeProvider(quotes=(Quote("USD", Decimal(2), None),))), "USD")

        assert "日期" in batch.failure_reason("USD")

    def test_provider_error_means_no_rates_for_the_whole_request(self) -> None:
        provider = FakeProvider()
        provider.error = ProviderError("汇率提供方返回 HTTP 500")
        clock = Clock()
        service = service_with(provider, clock)

        batch = get(service, "USD", "JPY")

        assert batch.error == "汇率提供方返回 HTTP 500"
        assert set(batch.missing.values()) == {"汇率提供方返回 HTTP 500"}
        assert set(batch.missing) == {"USD", "JPY"}
        assert batch.convert(Decimal(10), "USD") is None
        assert batch.convert(Decimal(10), "CNY") == Decimal(10)

        clock.now += timedelta(minutes=1)
        get(service, "USD", "JPY")
        assert len(provider.calls) == 2  # 失败不进缓存

    def test_unexpected_provider_exception_is_contained(self) -> None:
        provider = FakeProvider()
        provider.error = RuntimeError("boom")

        assert "RuntimeError" in get(service_with(provider), "USD").error

    @pytest.mark.parametrize(
        ("days_old", "stale", "usable"),
        [
            (0, False, True),
            (3, False, True),
            (4, True, True),
            (5, True, True),
            (7, True, True),
            (8, False, False),
        ],
    )
    def test_age_thresholds(self, days_old: int, stale: bool, usable: bool) -> None:
        batch = get(service_with(FakeProvider(days_old={"JPY": days_old})), "JPY")
        as_of = TODAY - timedelta(days=days_old)

        if usable:
            assert batch.rates["JPY"].stale is stale
            assert batch.rates["JPY"].as_of == as_of
            assert batch.convert(Decimal(200), "JPY") == Decimal(10)
        else:
            assert "JPY" not in batch.rates
            assert "超过 7 天" in batch.failure_reason("JPY")
            assert str(as_of) in batch.failure_reason("JPY")

    def test_thresholds_are_configurable(self) -> None:
        provider = FakeProvider(days_old={"JPY": 2})
        service = service_with(provider, stale_after=timedelta(days=1))

        assert get(service, "JPY").rates["JPY"].stale is True

    def test_reminder_interval_must_be_below_the_maximum(self) -> None:
        with pytest.raises(ValueError):
            service_with(FakeProvider(), stale_after=timedelta(days=7), max_age=timedelta(days=7))


class TestTargetCurrencySwitch:
    def test_each_target_currency_gets_its_own_conversions(self) -> None:
        local = Decimal(200)
        service = service_with(FakeProvider())

        async def scenario() -> tuple[RateBatch, RateBatch]:
            return await service.get_rates("CNY", ["JPY"]), await service.get_rates("USD", ["JPY"])

        in_cny, in_usd = go(scenario())
        converted = [batch.convert(local, "JPY") for batch in (in_cny, in_usd)]

        assert converted == [Decimal(10), Decimal(10)]
        assert (in_cny.base_currency, in_usd.base_currency) == ("CNY", "USD")
        assert local == Decimal(200)


class TestReplaceableProvider:
    def test_another_provider_implementation(self) -> None:
        class Other(FakeProvider):
            name = "other"

        batch = get(service_with(Other()), "JPY")

        assert batch.provider == "other"
        assert batch.convert(Decimal(20), "JPY") == Decimal(1)

    def test_cache_is_per_provider(self) -> None:
        class Other(FakeProvider):
            name = "other"

        first, other = FakeProvider(), Other()

        get(service_with(first), "USD")
        second = get(service_with(other), "USD")

        assert (first.calls, other.calls) == ([("CNY", ("USD",))], [("CNY", ("USD",))])
        assert (first.name, second.provider) == ("fake", "other")


class TestSupportedCurrencies:
    def test_the_list_is_cached_and_sorted(self) -> None:
        provider = FakeProvider()
        provider.currencies = ["usd", "JPY"]
        service = service_with(provider)

        first, second = go(service.supported_currencies()), go(service.supported_currencies())

        assert first == second == ["JPY", "USD"]
        assert provider.currency_calls == 1

    def test_the_list_expires_with_the_cache_ttl(self) -> None:
        clock = Clock()
        provider = FakeProvider()
        service = service_with(provider, clock)

        go(service.supported_currencies())
        clock.now += timedelta(hours=6, seconds=1)
        provider.currencies = ["EUR"]
        later = go(service.supported_currencies())

        assert later == ["EUR"]
        assert provider.currency_calls == 2

    def test_refresh_bypasses_the_cache(self) -> None:
        provider = FakeProvider()
        service = service_with(provider)

        go(service.supported_currencies())
        provider.currencies = ["EUR"]
        later = go(service.supported_currencies(refresh=True))

        assert later == ["EUR"]
        assert provider.currency_calls == 2

    def test_an_unavailable_provider_gives_no_list_and_is_not_cached(self) -> None:
        provider = FakeProvider()
        provider.currencies = ProviderError("down")
        service = service_with(provider)

        assert go(service.supported_currencies()) is None  # 拿不到就没有清单
        provider.currencies = ["USD"]
        assert go(service.supported_currencies()) == ["USD"]  # 失败没有进缓存
        assert provider.currency_calls == 2

    def test_unexpected_provider_exception_is_contained(self) -> None:
        provider = FakeProvider()
        provider.currencies = RuntimeError("boom")

        assert go(service_with(provider).supported_currencies()) is None

    def test_concurrent_calls_share_one_request(self) -> None:
        provider = FakeProvider(hold=0.02)
        service = service_with(provider)

        async def scenario() -> list[list[str] | None]:
            return await asyncio.gather(*(service.supported_currencies() for _ in range(4)))

        results = go(scenario())

        assert all(result == ["CNY", "JPY", "USD"] for result in results)
        assert provider.currency_calls == 1


def test_bad_currency_codes_are_rejected() -> None:
    with pytest.raises(ValueError):
        get(service_with(FakeProvider()), "EURO")
