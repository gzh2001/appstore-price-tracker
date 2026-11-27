"""汇率服务：按货币集合批量获取、缓存、合并相同请求、限制在途请求数。

汇率理解为“1 基准货币等于 rate 单位的本地货币”。缺汇率、过期都如实记录在批次里，
不按 1 换算。时钟可注入，测试不等待真实时间。
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from .models import ExchangeProvider, ProviderError, Quote, Rate, RateBatch

DEFAULT_CACHE_TTL = timedelta(hours=6)
DEFAULT_STALE_AFTER = timedelta(days=3)
DEFAULT_MAX_AGE = timedelta(days=7)
DEFAULT_MAX_CONCURRENCY = 2

_CURRENCY = re.compile(r"^[A-Za-z]{3}$")

_Key = tuple[str, str, tuple[str, ...]]


def utc_now() -> datetime:
    return datetime.now(UTC)


class ExchangeService:
    """按“提供方、基准货币、报价货币集合”缓存汇率，并把相同的并发请求合并成一次。"""

    def __init__(
        self,
        provider: ExchangeProvider,
        *,
        cache_ttl: timedelta = DEFAULT_CACHE_TTL,
        stale_after: timedelta = DEFAULT_STALE_AFTER,
        max_age: timedelta = DEFAULT_MAX_AGE,
        max_concurrency: int = DEFAULT_MAX_CONCURRENCY,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if stale_after >= max_age:
            raise ValueError("提醒间隔必须小于最大间隔")
        self._provider = provider
        self._cache_ttl = cache_ttl
        self._stale_after = stale_after
        self._max_age = max_age
        self._gate = asyncio.Semaphore(max_concurrency)
        self._clock = clock
        self._cache: dict[_Key, RateBatch] = {}
        self._in_flight: dict[_Key, asyncio.Future[RateBatch]] = {}
        self._currencies: tuple[datetime, list[str]] | None = None
        self._currencies_loading: asyncio.Future[list[str] | None] | None = None

    async def supported_currencies(self, *, refresh: bool = False) -> list[str] | None:
        """提供方支持的目标货币（法币），代码大写、升序。

        带缓存，有效期与汇率相同；相同的并发请求合并成一次。提供方不可用时返回
        ``None``，失败不进缓存，下一次调用会再试。
        """
        cached = self._currencies
        if cached is not None and not refresh and self._clock() - cached[0] <= self._cache_ttl:
            return cached[1]
        future = self._currencies_loading
        if future is None:
            future = asyncio.get_running_loop().create_future()
            self._currencies_loading = future
            asyncio.create_task(self._load_currencies(future))
        return await future

    async def _load_currencies(self, future: asyncio.Future[list[str] | None]) -> None:
        try:
            async with self._gate:
                codes = await self._provider.list_currencies()
        except Exception:  # 提供方的任何异常都不该让调用方失败；拿不到就没有清单
            future.set_result(None)
        else:
            clean = sorted({code.strip().upper() for code in codes})
            self._currencies = (self._clock(), clean)
            future.set_result(clean)
        finally:
            self._currencies_loading = None

    async def get_rates(
        self, base_currency: str, currencies: Iterable[str], *, refresh: bool = False
    ) -> RateBatch:
        """取得把若干本地货币折算成 ``base_currency`` 所需的汇率批次。

        与基准货币相同的货币不请求汇率。批次不可变，缓存命中时与上次是同一个对象，
        所以获取时间不会被改写。``refresh`` 为真时不读缓存，重新向提供方获取。
        """
        base = _currency_code(base_currency)
        quotes = tuple(sorted({_currency_code(code) for code in currencies} - {base}))
        if not quotes:
            return RateBatch(self._provider.name, base, self._clock())
        key = (self._provider.name, base, quotes)

        if not refresh:
            cached = self._cache.get(key)
            if cached is not None and self._clock() - cached.fetched_at <= self._cache_ttl:
                return cached
        future = self._in_flight.get(key)
        if future is None:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            self._in_flight[key] = future
            loop.create_task(self._resolve(key, future))
        return await future

    async def _resolve(self, key: _Key, future: asyncio.Future[RateBatch]) -> None:
        try:
            future.set_result(await self._load(key))
        finally:
            self._in_flight.pop(key, None)

    async def _load(self, key: _Key) -> RateBatch:
        _, base, quotes = key
        fetched_at = self._clock()
        error: str | None = None
        returned: dict[str, Quote] = {}
        try:
            async with self._gate:
                items = await self._provider.fetch_rates(base, quotes)
        except ProviderError as exc:
            error = exc.reason
        except Exception as exc:  # 提供方的任何异常都不该让整次比价失败
            error = f"汇率提供方发生错误：{type(exc).__name__}"
        else:
            returned = {quote.currency: quote for quote in items}

        rates: dict[str, Rate] = {}
        missing: dict[str, str] = {}
        for currency in quotes:
            judged = self._judge(returned.get(currency), fetched_at) if error is None else error
            if isinstance(judged, Rate):
                rates[currency] = judged
            else:
                missing[currency] = judged
        batch = RateBatch(
            provider=self._provider.name,
            base_currency=base,
            fetched_at=fetched_at,
            rates=rates,
            missing=missing,
            error=error,
        )
        if error is None:
            self._cache[key] = batch
        return batch

    def _judge(self, quote: Quote | None, fetched_at: datetime) -> Rate | str:
        """判断一条报价能不能用：能用就是汇率，不能用就是原因。"""
        if quote is None:
            return "提供方没有返回该货币的汇率"
        if quote.rate is None:
            return "提供方返回的汇率无效"
        if quote.as_of is None:
            return "汇率没有可识别的日期"
        fetched_on = fetched_at.date()
        age = (fetched_on - quote.as_of).days
        if age > self._max_age.days:
            return f"汇率日期 {quote.as_of} 距获取日期 {fetched_on} 超过 {self._max_age.days} 天"
        return Rate(quote.currency, quote.rate, quote.as_of, stale=age > self._stale_after.days)


def _currency_code(code: str) -> str:
    upper = code.strip().upper()
    if not _CURRENCY.fullmatch(upper):
        raise ValueError(f"货币代码必须是三位字母：{code!r}")
    return upper
