"""数据表里用的两个列类型：十进制金额与 UTC 时间。

金额以不带指数的十进制文本存储，读回 ``Decimal``，读写往返无损；排序与计算在内存里
用 ``Decimal`` 做，不依赖文本的字典序。
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Text
from sqlalchemy.types import TypeDecorator


def decimal_text(value: Decimal) -> str:
    """金额的规范化文本：不带指数，保留原有位数（``19.90`` 不会变成 ``19.9``）。"""
    if not value.is_finite():
        raise ValueError("金额必须是有限的十进制数")
    return format(value, "f")


def sorted_by_amount(amounts: Iterable[Decimal]) -> list[Decimal]:
    """按数值大小给金额排序。金额在库里是文本，不要用 SQL 按文本列排序。"""
    return sorted(amounts, key=Decimal)


class Amount(TypeDecorator[Decimal]):
    """十进制金额与汇率，存成规范化十进制文本。"""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, float):  # 二进制浮点不能直接当金额
            raise TypeError("金额必须用 Decimal，不能用 float")
        return decimal_text(value if isinstance(value, Decimal) else Decimal(str(value)))

    def process_result_value(self, value: str | None, dialect: Any) -> Decimal | None:
        return Decimal(value) if value is not None else None


class UTCDateTime(TypeDecorator[datetime]):
    """UTC 时间：库里不带时区，读回时补上 UTC。"""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None
