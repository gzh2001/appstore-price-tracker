"""Frankfurter V2 提供方：``GET {base_url}/rates?base=…&quotes=A,B``，一次返回全部报价。

返回体是数组，每条含 ``date``、``base``、``quote``、``rate``。数字按十进制解析，
不经过二进制浮点；汇率无效时只让该货币没有汇率，不让整个请求失败。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from http import HTTPStatus

import httpx

from .models import ProviderError, Quote

DEFAULT_BASE_URL = "https://api.frankfurter.dev/v2"


class FrankfurterProvider:
    name = "frankfurter"

    def __init__(self, client: httpx.AsyncClient, base_url: str = DEFAULT_BASE_URL) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")

    async def fetch_rates(self, base: str, quotes: Sequence[str]) -> list[Quote]:
        try:
            response = await self._client.get(
                f"{self._base_url}/rates", params={"base": base, "quotes": ",".join(quotes)}
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接汇率提供方：{type(exc).__name__}") from exc
        if response.status_code != HTTPStatus.OK:
            raise ProviderError(f"汇率提供方返回 HTTP {response.status_code}")
        try:
            payload = json.loads(response.content, parse_float=Decimal)
        except ValueError as exc:
            raise ProviderError("汇率提供方的返回体无法解析") from exc
        if not isinstance(payload, list):
            raise ProviderError("汇率提供方的返回体不是汇率数组")
        return [quote for item in payload if (quote := _to_quote(item, base)) is not None]


def _to_quote(item: object, base: str) -> Quote | None:
    if not isinstance(item, dict):
        return None
    currency = item.get("quote")
    if not isinstance(currency, str) or not currency.strip():
        return None
    if item.get("base") != base:
        return None
    return Quote(currency.strip().upper(), _positive(item.get("rate")), _to_date(item.get("date")))


def _positive(value: object) -> Decimal | None:
    """只接受正数且有限的十进制数字；其余一律视为无效。"""
    if isinstance(value, bool) or not isinstance(value, int | Decimal):
        return None
    number = Decimal(value)
    return number if number.is_finite() and number > 0 else None


def _to_date(value: object) -> date | None:
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None
