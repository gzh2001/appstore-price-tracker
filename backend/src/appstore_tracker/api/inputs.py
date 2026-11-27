"""请求参数的解析与校验：不合格的参数一律以 422 拒绝，并说明是哪个参数、什么问题。"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from appstore_tracker.api.errors import ApiError, ErrorCode
from appstore_tracker.api.runtime import Runtime
from appstore_tracker.app_identity import AppInputError, parse_app_input
from appstore_tracker.domain import PriceStatus
from appstore_tracker.storefronts import (
    DisabledStorefrontError,
    StorefrontCatalog,
    UnknownStorefrontError,
)

_CURRENCY = re.compile(r"[A-Z]{3}")
_REGION = re.compile(r"[a-z]{2}")


def app_id(value: str) -> str:
    """App Store 链接或数字 App ID → 数字 App ID。"""
    try:
        return parse_app_input(value.strip()).app_id
    except AppInputError as exc:
        raise ApiError(
            422, ErrorCode.INVALID_APP, "请输入合法的 App Store URL 或数字 App ID"
        ) from exc


def currency_code(value: str, field: str = "target_currency") -> str:
    code = value.strip()
    if not _CURRENCY.fullmatch(code):
        raise ApiError(
            422,
            ErrorCode.INVALID_CURRENCY,
            f"{field} 必须是三位大写字母的 ISO 4217 代码，收到的是 {value!r}",
        )
    return code


async def supported_currency(runtime: Runtime, value: str, field: str = "target_currency") -> str:
    """目标货币：格式必须合法；汇率提供方的清单拿得到时，还必须在清单里。

    提供方暂时不可用时拿不到清单，这时不拒绝提交——价格照常采集，缺汇率的地区在结果里如实标出。
    """
    code = currency_code(value, field)
    known = await runtime.exchange.supported_currencies()
    if known is not None and code not in known:
        raise ApiError(422, ErrorCode.INVALID_CURRENCY, f"汇率提供方不支持目标货币 {code}")
    return code


def requested_regions(mode: str, regions: list[str], catalog: StorefrontCatalog) -> list[str]:
    """按地区模式固化地区集合：去重、小写、升序；每个地区都必须已启用。"""
    if mode == "selected":
        if not any(code.strip() for code in regions):
            raise ApiError(
                422, ErrorCode.INVALID_REGION, "region_mode 为 selected 时 regions 不能为空"
            )
    elif regions:
        raise ApiError(422, ErrorCode.INVALID_REGION, "region_mode 为 all 时不接受 regions")
    if mode == "all":
        wanted = [storefront.country_code for storefront in catalog.all_enabled()]
    else:
        wanted = sorted({code.strip().lower() for code in regions if code.strip()})
    if not wanted:
        raise ApiError(422, ErrorCode.INVALID_REGION, "没有已启用的地区")
    for code in wanted:
        try:
            enabled = _REGION.fullmatch(code) is not None and catalog.get(code).enabled
        except (UnknownStorefrontError, DisabledStorefrontError):
            enabled = False
        if not enabled:
            raise ApiError(422, ErrorCode.INVALID_REGION, f"未知或未启用的地区：{code}")
    return wanted


def csv_set(value: str | None, field: str) -> frozenset[str]:
    """逗号分隔的列表参数。"""
    if value is None:
        return frozenset()
    return frozenset(code.strip() for code in value.split(",") if code.strip())


def region_codes(value: str | None, field: str = "regions") -> frozenset[str]:
    codes = csv_set(value, field)
    for code in codes:
        if not _REGION.fullmatch(code.lower()):
            raise ApiError(422, ErrorCode.INVALID_REGION, f"{field} 里不是合法的地区代码：{code!r}")
    return frozenset(code.lower() for code in codes)


def currency_codes(value: str | None, field: str = "currencies") -> frozenset[str]:
    codes = csv_set(value, field)
    for code in codes:
        if not _CURRENCY.fullmatch(code.upper()):
            raise ApiError(
                422, ErrorCode.INVALID_CURRENCY, f"{field} 里不是合法的货币代码：{code!r}"
            )
    return frozenset(code.upper() for code in codes)


def price_statuses(value: str | None) -> frozenset[PriceStatus] | None:
    """``price_status`` 筛选：逗号分隔的价格状态。没给就是 ``None``，表示不筛。"""
    if value is None:
        return None
    wanted = set()
    for code in csv_set(value, "price_status"):
        try:
            wanted.add(PriceStatus(code.upper()))
        except ValueError as exc:
            raise ApiError(422, ErrorCode.INVALID_ARGUMENT, f"未知的价格状态：{code!r}") from exc
    return frozenset(wanted)


def amount(value: str | None, field: str) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(value.strip())
    except InvalidOperation as exc:
        raise ApiError(
            422, ErrorCode.INVALID_ARGUMENT, f"{field} 必须是十进制数：{value!r}"
        ) from exc
    if not number.is_finite():
        raise ApiError(422, ErrorCode.INVALID_ARGUMENT, f"{field} 必须是有限的十进制数：{value!r}")
    return number
