"""比价计算（FR-07）：以单个标准商品为单位比较各地区的价格。

比价是一个纯函数：输入请求地区及其状态、归并结果、汇率批次、基准地区与筛选条件，
输出每个地区的价格条目、范围统计与汇总。价格状态按“地区状态优先，其次是匹配结果
与价格”的顺序派生；最低价、最高价、涨幅在全部有效地区上计算，然后才应用筛选、
排序与分页。金额全程用 ``Decimal``，不中途舍入。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from appstore_tracker.domain import MatchMethod, PriceParseStatus, PriceStatus, RegionStatus
from appstore_tracker.exchange import RateBatch
from appstore_tracker.matching import MatchedItem, Product, UnmatchedItem
from appstore_tracker.pricing import NOTE_LABELS, format_amount

RATE_DIRECTION = "LOCAL_PER_TARGET"
"""汇率方向：1 目标货币等于 rate 单位的本地货币，折算金额等于本地金额除以 rate。"""

BASELINE_UNAVAILABLE = "基准地区不可用，无法计算差价"


class SortOrder(StrEnum):
    CONVERTED_ASC = "CONVERTED_ASC"
    CONVERTED_DESC = "CONVERTED_DESC"


@dataclass(frozen=True)
class RegionSnapshot:
    """一个请求地区在一次比价里的抓取结果：地区状态与溯源信息。"""

    region: str
    status: RegionStatus
    source_url: str | None = None
    fetched_at: datetime | None = None


@dataclass(frozen=True)
class ComparisonFilter:
    """筛选条件，各维度同时满足才保留。留空的维度不参与筛选。"""

    regions: frozenset[str] = frozenset()
    currencies: frozenset[str] = frozenset()
    region_statuses: frozenset[RegionStatus] = frozenset()
    methods: frozenset[MatchMethod] = frozenset()
    min_converted: Decimal | None = None
    max_converted: Decimal | None = None


@dataclass(frozen=True)
class RegionPrice:
    """某商品在一个请求地区的价格条目。未知的字段为 ``None``，不填成零。"""

    region: str
    status: PriceStatus
    target_currency: str
    local_amount: Decimal | None = None
    local_currency: str | None = None
    raw_price: str | None = None
    method: MatchMethod | None = None
    converted: Decimal | None = None  # 未舍入的折算金额
    rate: Decimal | None = None
    rate_direction: str | None = None
    rate_date: date | None = None
    source_url: str | None = None
    fetched_at: datetime | None = None
    premium_vs_lowest: Decimal | None = None  # 当前折算金额 / 最低折算金额 - 1
    saving_vs_baseline: Decimal | None = None  # (基准折算金额 - 当前折算金额) / 基准折算金额
    baseline_difference: Decimal | None = None  # 当前折算金额 - 基准折算金额
    is_lowest: bool = False
    is_highest: bool = False
    notes: tuple[str, ...] = ()

    @property
    def local_amount_text(self) -> str | None:
        """本地金额，保留页面写出的位数。"""
        return format(self.local_amount, "f") if self.local_amount is not None else None

    @property
    def converted_text(self) -> str | None:
        """展示用的折算金额，按目标货币的小数位四舍五入。"""
        if self.converted is None:
            return None
        return format_amount(self.converted, self.target_currency)


@dataclass(frozen=True)
class ProductComparison:
    """一个标准商品的比价结果。

    ``entries`` 是全部请求地区的状态；``items`` 是筛选、排序、分页之后的当前页。
    汇总与统计在全部有效地区上计算，不受筛选与分页影响。
    """

    product_key: str
    display_name: str
    method: MatchMethod
    rates: RateBatch
    entries: tuple[RegionPrice, ...]
    items: tuple[RegionPrice, ...]
    total: int
    lowest: Decimal | None
    lowest_regions: tuple[str, ...]
    highest: Decimal | None
    highest_regions: tuple[str, ...]
    baseline_region: str | None
    baseline_note: str | None

    @property
    def target_currency(self) -> str:
        return self.rates.base_currency

    @property
    def requested_regions(self) -> int:
        return len(self.entries)

    @property
    def valid_regions(self) -> int:
        return sum(1 for entry in self.entries if entry.status is PriceStatus.VALID)

    @property
    def incomparable_regions(self) -> int:
        return self.requested_regions - self.valid_regions

    @property
    def status_counts(self) -> dict[str, int]:
        """各价格状态上的地区数，只列非零的；互斥，之和等于请求地区数。"""
        counts: dict[str, int] = {}
        for status in PriceStatus:
            count = sum(1 for entry in self.entries if entry.status is status)
            if count:
                counts[status.value] = count
        return counts

    @property
    def spread(self) -> Decimal | None:
        """最高价与最低价之差。"""
        if self.lowest is None or self.highest is None:
            return None
        return self.highest - self.lowest


# 地区没有该商品的条目时，地区状态对应的商品价格状态
_STATUS_WITHOUT_ITEM = {
    RegionStatus.PENDING: PriceStatus.PENDING,
    RegionStatus.FETCHING: PriceStatus.PENDING,
    RegionStatus.RETRY_WAIT: PriceStatus.PENDING,
    RegionStatus.CANCELLED: PriceStatus.CANCELLED,
    RegionStatus.UNAVAILABLE: PriceStatus.APP_UNAVAILABLE,
    RegionStatus.NO_IAP: PriceStatus.NO_IAP,
    RegionStatus.NOT_LISTED: PriceStatus.UNKNOWN,  # 列表没有展示出来，无法确认
    RegionStatus.AVAILABILITY_UNKNOWN: PriceStatus.UNKNOWN,
    RegionStatus.REGION_MISMATCH: PriceStatus.FETCH_FAILED,
    RegionStatus.RATE_LIMITED: PriceStatus.FETCH_FAILED,
    RegionStatus.ACCESS_DENIED: PriceStatus.FETCH_FAILED,
    RegionStatus.NETWORK_ERROR: PriceStatus.FETCH_FAILED,
    RegionStatus.PARSE_ERROR: PriceStatus.PARSE_ERROR,
}
_REGIONS_WITH_ENTRIES = frozenset({RegionStatus.SUCCESS, RegionStatus.PARTIAL_PARSE})


def compare_product(
    product: Product,
    unmatched: Iterable[UnmatchedItem],
    snapshots: Mapping[str, RegionSnapshot],
    rates: RateBatch,
    *,
    baseline_region: str | None = None,
    filters: ComparisonFilter | None = None,
    sort: SortOrder = SortOrder.CONVERTED_ASC,
    page: int = 1,
    page_size: int | None = None,
) -> ProductComparison:
    """比较一个标准商品在全部请求地区的价格。"""
    _check_paging(page, page_size)
    related = {
        (candidate.product_key, entry.item.region)
        for entry in unmatched
        for candidate in entry.candidates
    }
    items_by_region: dict[str, MatchedItem] = {}
    for item in product.items:
        items_by_region.setdefault(item.region, item)

    entries = tuple(
        _entry(snapshots[region], product, items_by_region.get(region), related, rates)
        for region in sorted(snapshots)
    )
    valid = [entry for entry in entries if entry.status is PriceStatus.VALID]
    lowest = min((entry.converted for entry in valid), default=None)
    highest = max((entry.converted for entry in valid), default=None)
    baseline = next((entry for entry in entries if entry.region == baseline_region), None)
    baseline_note = _baseline_note(baseline_region, baseline)
    entries = tuple(_with_summary(entry, lowest, highest, baseline) for entry in entries)

    listed = [entry for entry in entries if _matches(entry, filters, snapshots)]
    ordered = sorted(listed, key=lambda entry: _sort_key(entry, sort))
    start = (page - 1) * page_size if page_size is not None else 0
    window = ordered[start:] if page_size is None else ordered[start : start + page_size]
    return ProductComparison(
        product_key=product.product_key,
        display_name=product.display_name,
        method=product.method,
        rates=rates,
        entries=entries,
        items=tuple(window),
        total=len(listed),
        lowest=lowest,
        lowest_regions=_regions_at(valid, lowest),
        highest=highest,
        highest_regions=_regions_at(valid, highest),
        baseline_region=baseline_region,
        baseline_note=baseline_note,
    )


def compare_app(
    products: Iterable[Product],
    unmatched: Iterable[UnmatchedItem],
    snapshots: Mapping[str, RegionSnapshot],
    rates: RateBatch,
    **options: object,
) -> list[ProductComparison]:
    """比较一个应用的全部标准商品，商品的顺序与归并结果一致。"""
    unmatched = list(unmatched)
    return [compare_product(p, unmatched, snapshots, rates, **options) for p in products]


def _entry(
    snapshot: RegionSnapshot,
    product: Product,
    item: MatchedItem | None,
    related: set[tuple[str, str]],
    rates: RateBatch,
) -> RegionPrice:
    """派生一个地区的价格条目：地区状态优先，其次是匹配结果与价格。"""
    region, status = snapshot.region, snapshot.status
    traced = {
        "region": region,
        "target_currency": rates.base_currency,
        "source_url": snapshot.source_url,
        "fetched_at": snapshot.fetched_at,
    }
    if status not in _REGIONS_WITH_ENTRIES:
        return RegionPrice(status=_STATUS_WITHOUT_ITEM[status], **traced)
    if item is None:
        if (product.product_key, region) in related:
            return RegionPrice(status=PriceStatus.UNMATCHED, **traced)
        if status is RegionStatus.PARTIAL_PARSE:
            return RegionPrice(status=PriceStatus.UNKNOWN, **traced)
        return RegionPrice(status=PriceStatus.PRODUCT_NOT_LISTED, **traced)

    price = item.price
    entry = RegionPrice(
        status=PriceStatus.PARSE_ERROR,
        local_currency=price.currency,
        raw_price=price.raw_text,
        method=product.method,
        notes=tuple(NOTE_LABELS[note] for note in price.notes),
        **traced,
    )
    if price.status is PriceParseStatus.AMOUNT_UNPARSED:
        return entry
    entry = replace(entry, local_amount=price.amount)
    if price.status is PriceParseStatus.CURRENCY_UNRESOLVED:
        return replace(entry, notes=(*entry.notes, "价格文本的货币无法确定"))
    converted = rates.convert(price.amount, price.currency)
    if converted is None:
        reason = rates.failure_reason(price.currency)
        return replace(
            entry, status=PriceStatus.FX_UNAVAILABLE, notes=(*entry.notes, f"缺汇率：{reason}")
        )
    return _valid(entry, converted, price.currency, rates)


def _valid(entry: RegionPrice, converted: Decimal, currency: str, rates: RateBatch) -> RegionPrice:
    notes = list(entry.notes)
    rate, rate_date = Decimal(1), None
    if currency != rates.base_currency:
        quote = rates.rates[currency]
        rate, rate_date = quote.rate, quote.as_of
        if quote.stale:
            notes.append(f"汇率已过期：汇率日期是 {quote.as_of}")
    return replace(
        entry,
        status=PriceStatus.VALID,
        converted=converted,
        rate=rate,
        rate_direction=RATE_DIRECTION,
        rate_date=rate_date,
        notes=tuple(notes),
    )


def _with_summary(
    entry: RegionPrice,
    lowest: Decimal | None,
    highest: Decimal | None,
    baseline: RegionPrice | None,
) -> RegionPrice:
    if entry.status is not PriceStatus.VALID:
        return entry
    premium = None  # 最低折算价为 0 时不算涨幅
    if lowest > 0:
        premium = entry.converted / lowest - 1
    saving = difference = None
    if baseline is not None and baseline.status is PriceStatus.VALID and baseline.converted > 0:
        saving = (baseline.converted - entry.converted) / baseline.converted
        difference = entry.converted - baseline.converted
    return replace(
        entry,
        premium_vs_lowest=premium,
        saving_vs_baseline=saving,
        baseline_difference=difference,
        is_lowest=entry.converted == lowest,
        is_highest=entry.converted == highest,
    )


def _baseline_note(baseline_region: str | None, baseline: RegionPrice | None) -> str | None:
    if baseline_region is None:
        return None
    if baseline is None:
        return f"基准地区 {baseline_region} 不在本次请求的地区内，无法计算差价"
    if baseline.status is not PriceStatus.VALID:
        return BASELINE_UNAVAILABLE
    if not baseline.converted:
        return "基准地区的折算价为 0，无法计算差价"
    return None


def _regions_at(valid: list[RegionPrice], value: Decimal | None) -> tuple[str, ...]:
    if value is None:
        return ()
    return tuple(entry.region for entry in valid if entry.converted == value)


def _matches(
    entry: RegionPrice, filters: ComparisonFilter | None, snapshots: Mapping[str, RegionSnapshot]
) -> bool:
    """价格范围只保留范围内的有效地区；其余维度按条目上的字段筛选。"""
    if filters is None:
        return True
    if filters.regions and entry.region not in filters.regions:
        return False
    if filters.currencies and entry.local_currency not in filters.currencies:
        return False
    if filters.region_statuses and snapshots[entry.region].status not in filters.region_statuses:
        return False
    if filters.methods and entry.method not in filters.methods:
        return False
    if filters.min_converted is not None or filters.max_converted is not None:
        if entry.converted is None:
            return False
        if filters.min_converted is not None and entry.converted < filters.min_converted:
            return False
        if filters.max_converted is not None and entry.converted > filters.max_converted:
            return False
    return True


def _sort_key(entry: RegionPrice, sort: SortOrder) -> tuple[int, Decimal, str]:
    """有效价格按未舍入的折算价排序，其余地区按状态、地区代码排在后面。"""
    if entry.status is PriceStatus.VALID:
        converted = -entry.converted if sort is SortOrder.CONVERTED_DESC else entry.converted
        return (0, converted, entry.region)
    return (1, Decimal(_STATUS_RANK[entry.status]), entry.region)


_STATUS_RANK = {status: index for index, status in enumerate(PriceStatus)}


def _check_paging(page: int, page_size: int | None) -> None:
    if page < 1:
        raise ValueError("页码从 1 开始")
    if page_size is not None and page_size < 1:
        raise ValueError("每页条数必须大于 0")
