"""汇率的共用模型：提供方接口、单条汇率与汇率批次。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol


class ProviderError(Exception):
    """汇率提供方这一次请求失败，整个请求涉及的货币都没有汇率。"""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class Quote:
    """提供方返回的一条原始汇率。``rate`` 为 ``None`` 表示提供方给的值无效。"""

    currency: str
    rate: Decimal | None
    as_of: date | None


class ExchangeProvider(Protocol):
    """汇率提供方的统一接口：给定基准货币与报价货币集合，返回每种货币的汇率与日期。"""

    name: str

    async def fetch_rates(self, base: str, quotes: Sequence[str]) -> list[Quote]: ...

    async def list_currencies(self) -> list[str]:
        """提供方支持的货币（法币），代码大写、升序。"""
        ...


@dataclass(frozen=True)
class Rate:
    """一种货币的汇率：1 基准货币等于 ``rate`` 单位的该货币。

    ``stale`` 表示汇率日期比获取日期早了超过提醒间隔，仍然可以用于换算。
    """

    currency: str
    rate: Decimal
    as_of: date
    stale: bool = False


@dataclass(frozen=True)
class RateBatch:
    """一次比价绑定的汇率批次。

    ``missing`` 记录没有可用汇率的货币及可读原因；``error`` 是整个请求失败时的原因。
    批次不可变，缓存命中时原样返回，所以获取时间不会被改写。
    """

    provider: str
    base_currency: str
    fetched_at: datetime
    rates: Mapping[str, Rate] = field(default_factory=dict)
    missing: Mapping[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def mixed_dates(self) -> bool:
        """各货币的汇率日期不一致。"""
        return len({rate.as_of for rate in self.rates.values()}) > 1

    def convert(self, amount: Decimal, currency: str) -> Decimal | None:
        """把本地金额折算成基准货币；没有可用汇率时返回 ``None``，不按 1 换算。"""
        code = currency.upper()
        if code == self.base_currency:
            return amount
        rate = self.rates.get(code)
        return amount / rate.rate if rate is not None else None

    def failure_reason(self, currency: str) -> str | None:
        """该货币没有可用汇率时的原因；有汇率时为 ``None``。"""
        return self.missing.get(currency.upper())
