"""离线链路入口：若干地区的页面 HTML 与一个汇率批次 → 比价结果与未匹配清单。

本模块不抓取、不落库，是把解析、标准化、匹配与比价串起来的最短路径，也是后续
抓取任务与接口共用的计算入口。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime
from types import MappingProxyType
from typing import Any

from appstore_tracker.domain import REGION_PAGE_STATUSES, PageParseStatus, RegionStatus
from appstore_tracker.exchange import RateBatch
from appstore_tracker.matching import (
    GroupSet,
    LocalItem,
    MatchResult,
    UnmatchedItem,
    items_from_page,
    match_items,
)
from appstore_tracker.parser import PageParseResult, parse_page
from appstore_tracker.service.comparison import ProductComparison, RegionSnapshot, compare_app
from appstore_tracker.storefronts import StorefrontCatalog

# 页面解析结果对应的地区状态。抓取失败、可用性不明等状态由抓取方给出，不从页面推断。
REGION_STATUS_FOR_PAGE = {
    PageParseStatus.OK: RegionStatus.SUCCESS,
    PageParseStatus.PARTIAL_PARSE: RegionStatus.PARTIAL_PARSE,
    PageParseStatus.NO_IAP: RegionStatus.NO_IAP,
    PageParseStatus.NOT_LISTED: RegionStatus.NOT_LISTED,
    PageParseStatus.STRUCTURE_CHANGED: RegionStatus.PARSE_ERROR,
}


@dataclass(frozen=True)
class RegionPage:
    """一个地区的页面。``status`` 留空时按页面解析结果得出地区状态。"""

    region: str
    html: str
    source_url: str | None = None
    fetched_at: datetime | None = None
    status: RegionStatus | None = None
    product_ids: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    """标准化名称 → 已验证稳定的商品 ID。页面本身不提供商品 ID。"""


@dataclass(frozen=True)
class ComparisonRun:
    """一次离线比价的完整输出。"""

    app_id: str
    target_currency: str
    rates: RateBatch
    match: MatchResult
    products: tuple[ProductComparison, ...]
    snapshots: Mapping[str, RegionSnapshot] = field(default_factory=dict)
    pages: Mapping[str, PageParseResult] = field(default_factory=dict)

    @property
    def unmatched(self) -> tuple[UnmatchedItem, ...]:
        return self.match.unmatched

    @property
    def rate_notes(self) -> tuple[str, ...]:
        """汇率批次需要提示的事情：日期不一致、汇率过期。"""
        notes: list[str] = []
        quotes = self.rates.rates
        if len({rate.as_of for rate in quotes.values()}) > 1:
            detail = "、".join(f"{code} {rate.as_of}" for code, rate in sorted(quotes.items()))
            notes.append(f"各货币的汇率日期不一致：{detail}")
        for code, rate in sorted(quotes.items()):
            if rate.stale:
                notes.append(f"{code} 的汇率已过期：汇率日期是 {rate.as_of}")
        return tuple(notes)


def run_offline(
    app_id: str,
    pages: Iterable[RegionPage],
    catalog: StorefrontCatalog,
    rates: RateBatch,
    *,
    groups: GroupSet | None = None,
    baseline_region: str | None = None,
    **options: Any,
) -> ComparisonRun:
    """对同一应用在若干地区的页面跑完整条链路。

    ``options`` 透传给比价：``filters``、``sort``、``page``、``page_size``。
    """
    snapshots: dict[str, RegionSnapshot] = {}
    parsed: dict[str, PageParseResult] = {}
    items: list[LocalItem] = []
    for page in pages:
        if page.region in parsed:
            raise ValueError(f"地区 {page.region} 出现了两个页面")
        result = parse_page(page.html)
        status = page.status if page.status is not None else REGION_STATUS_FOR_PAGE[result.status]
        storefront = catalog.get(page.region)
        parsed[page.region] = result
        snapshots[page.region] = RegionSnapshot(
            page.region, status, page.source_url, page.fetched_at
        )
        if status in REGION_PAGE_STATUSES:
            items.extend(
                _with_ids(
                    items_from_page(
                        result,
                        page.region,
                        currencies=storefront.currency_codes,
                        default_currency=storefront.default_currency,
                    ),
                    page.product_ids,
                )
            )

    match = match_items(items, groups)
    products = compare_app(
        match.products,
        match.unmatched,
        snapshots,
        rates,
        baseline_region=baseline_region,
        **options,
    )
    return ComparisonRun(
        app_id=app_id,
        target_currency=rates.base_currency,
        rates=rates,
        match=match,
        products=tuple(products),
        snapshots=snapshots,
        pages=parsed,
    )


def _with_ids(items: list[LocalItem], product_ids: Mapping[str, str]) -> list[LocalItem]:
    return [
        replace(item, product_id=product_ids[item.normalized_name])
        if item.normalized_name in product_ids
        else item
        for item in items
    ]
