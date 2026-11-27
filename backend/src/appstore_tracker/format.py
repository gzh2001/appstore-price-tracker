"""对外输出的文本格式：金额、比例、时间。

金额与汇率用十进制文本原样输出，不舍入；排序与计算仍然用 ``Decimal``，只在展示时才舍入。
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal


def money(value: Decimal | None) -> str | None:
    """金额或汇率：十进制文本，不舍入。"""
    return format(value, "f") if value is not None else None


def percent(value: Decimal | None) -> str | None:
    """比例换成百分数，保留两位小数。"""
    return format(value * 100, ".2f") if value is not None else None


def when(value: datetime | None) -> str | None:
    """UTC 时间：ISO 8601，以 Z 结尾。"""
    if value is None:
        return None
    precise = value.astimezone(UTC)
    text = precise.isoformat(timespec="microseconds" if precise.microsecond else "seconds")
    return text.replace("+00:00", "Z")


def day(value: date | None) -> str | None:
    """日期：ISO 8601。"""
    return value.isoformat() if value is not None else None
