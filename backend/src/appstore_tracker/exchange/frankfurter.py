"""Frankfurter V2 提供方：``GET {base_url}/rates?base=…&quotes=A,B``，一次返回全部报价，
``GET {base_url}/currencies`` 列出支持的货币。

汇率的返回体是数组，每条含 ``date``、``base``、``quote``、``rate``。数字按十进制解析，
不经过二进制浮点；汇率无效时只让该货币没有汇率，不让整个请求失败。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date
from decimal import Decimal
from http import HTTPStatus
from typing import Any

import httpx

from .models import ProviderError, Quote

DEFAULT_BASE_URL = "https://api.frankfurter.dev/v2"


class FrankfurterProvider:
    name = "frankfurter"

    def __init__(self, client: httpx.AsyncClient, base_url: str = DEFAULT_BASE_URL) -> None:
        self._client = client
        self._base_url = base_url.rstrip("/")

    async def fetch_rates(self, base: str, quotes: Sequence[str]) -> list[Quote]:
        payload = await self._get_json(
            f"{self._base_url}/rates", {"base": base, "quotes": ",".join(quotes)}
        )
        return [quote for item in payload if (quote := _to_quote(item, base)) is not None]

    async def list_currencies(self) -> list[str]:
        """提供方支持的货币（法币），代码大写、升序。加密资产等其他类型不算货币。"""
        payload = await self._get_json(f"{self._base_url}/currencies")
        return sorted(
            {
                code
                for item in payload
                if item.get("type") == "currency" and (code := _code(item.get("iso_code")))
            }
        )

    async def _get_json(self, url: str, params: Mapping[str, str] | None = None) -> list[Any]:
        """请求一个返回数组的接口；连不上、状态不对、返回体不是数组都算这次请求失败。"""
        try:
            response = await self._client.get(url, params=params)
        except httpx.HTTPError as exc:
            raise ProviderError(f"无法连接汇率提供方：{type(exc).__name__}") from exc
        if response.status_code != HTTPStatus.OK:
            raise ProviderError(f"汇率提供方返回 HTTP {response.status_code}")
        try:
            payload = json.loads(response.content, parse_float=Decimal)
        except ValueError as exc:
            raise ProviderError("汇率提供方的返回体无法解析") from exc
        if not isinstance(payload, list):
            raise ProviderError("汇率提供方的返回体不是数组")
        return payload


def _code(value: object) -> str | None:
    """货币代码：去掉首尾空白后必须是三位字母。"""
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    return code if len(code) == 3 and code.isalpha() else None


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
