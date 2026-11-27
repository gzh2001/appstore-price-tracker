"""把领域对象整理成接口响应：字符串化的金额与时间、进度计数、比价条目。

这里不做任何业务判断，只负责把别处算好的结论按需求文档 §7.1 的约定摆好。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from appstore_tracker.domain import PriceStatus, RegionStatus
from appstore_tracker.exchange import RateBatch
from appstore_tracker.format import day, money, percent, when
from appstore_tracker.matching import Product
from appstore_tracker.models import CrawlResult, CrawlTask, IapProduct
from appstore_tracker.service.comparison import ProductComparison, RegionPrice
from appstore_tracker.service.executor import RETRYABLE_TASK_REGIONS

Terminal = dict[str, int]
"""一个任务各地区状态的计数：状态 → 个数。"""


# ---------------------------------------------------------------- 任务与地区

_IN_PROGRESS = {
    RegionStatus.PENDING: "pending",
    RegionStatus.FETCHING: "fetching",
    RegionStatus.RETRY_WAIT: "retry_wait",
}
"""还在进行的地区状态各自成一类。"""
_FINISHED = {
    RegionStatus.SUCCESS: "success",
    RegionStatus.PARTIAL_PARSE: "partial_parse",
    RegionStatus.NO_IAP: "no_iap",
    RegionStatus.NOT_LISTED: "not_listed",
    RegionStatus.UNAVAILABLE: "unavailable",
    RegionStatus.AVAILABILITY_UNKNOWN: "availability_unknown",
    # 出了错才算失败：确认不可用是业务结论，不是失败
    RegionStatus.NETWORK_ERROR: "failed",
    RegionStatus.REGION_MISMATCH: "failed",
    RegionStatus.RATE_LIMITED: "failed",
    RegionStatus.ACCESS_DENIED: "failed",
    RegionStatus.PARSE_ERROR: "failed",
    RegionStatus.CANCELLED: "cancelled",
}
"""进入终态的地区状态各自成一类，互斥，加起来等于已完成。"""


def progress_of(statuses: Mapping[str, int], total: int) -> dict[str, int]:
    """进度对象。``statuses`` 是这个任务各地区状态的计数。"""
    counts = dict.fromkeys((*_FINISHED.values(), *_IN_PROGRESS.values()), 0)
    for status, count in statuses.items():
        bucket = _IN_PROGRESS.get(RegionStatus(status)) or _FINISHED.get(RegionStatus(status))
        if bucket is not None:
            counts[bucket] += count
    waiting = counts["pending"] + counts["fetching"] + counts["retry_wait"]
    completed = total - waiting
    return {"total": total, "completed": completed, **counts, "percent": completed * 100 // total}


def task_view(
    task: CrawlTask,
    statuses: Mapping[str, int],
    *,
    has_result: bool,
    queue_position: int | None,
    retry_after: int | None,
) -> dict:
    return {
        "task_id": task.id,
        "app_id": task.app_id,
        "parent_task_id": task.parent_task_id,
        "status": task.status,
        "stage": task.stage,
        "result_status": task.result_status,
        "result_available": has_result,
        "requested_regions": list(task.requested_regions),
        "total_regions": len(task.requested_regions),
        "target_currency": task.target_currency,
        "force_refresh": task.force_refresh,
        "queue_position": queue_position,
        "retry_after_seconds": retry_after,
        "created_at": when(task.created_at),
        "started_at": when(task.started_at),
        "finished_at": when(task.finished_at),
        "progress": progress_of(statuses, len(task.requested_regions)),
    }


def region_view(result: CrawlResult) -> dict:
    status = RegionStatus(result.status)
    return {
        "country_code": result.country_code,
        "status": result.status,
        "availability_reason": result.availability_reason,
        "evidence_type": result.evidence_type,
        "retryable": status in RETRYABLE_TASK_REGIONS,
        "http_status": result.http_status,
        "source_url": result.source_url,
        "final_url": result.final_url,
        "checked_at": when(result.fetched_at),
        "cache_hit": result.cache_source_id is not None,
        "attempts": result.attempts,
        "error_code": result.error_code,
        "next_retry_at": when(result.next_retry_at),
        "cache_expires_at": when(result.cache_expires_at),
    }


# ---------------------------------------------------------------- 比价结果

_SCOPE = {
    "comparable_regions": PriceStatus.VALID,
    "app_unavailable_regions": PriceStatus.APP_UNAVAILABLE,
    "no_iap_regions": PriceStatus.NO_IAP,
    "product_unavailable_regions": PriceStatus.PRODUCT_UNAVAILABLE,
    "product_not_listed_regions": PriceStatus.PRODUCT_NOT_LISTED,
    "unknown_regions": PriceStatus.UNKNOWN,
    "unmatched_regions": PriceStatus.UNMATCHED,
    "parse_error_regions": PriceStatus.PARSE_ERROR,
    "fx_unavailable_regions": PriceStatus.FX_UNAVAILABLE,
    "failed_regions": PriceStatus.FETCH_FAILED,
    "cancelled_regions": PriceStatus.CANCELLED,
    "pending_regions": PriceStatus.PENDING,
}
"""价格状态到 ``scope`` 各分类的对应，覆盖全部价格状态，所以分类之和等于请求地区数。"""


def product_ref(product: Product, product_id: str) -> dict:
    return {
        "id": product_id,
        "key": product.product_key,
        "name": product.display_name,
        "match_method": product.method.value,
    }


def product_view(product: Product, product_id: str, comparison: ProductComparison) -> dict:
    return {
        **product_ref(product, product_id),
        "members": [
            {"country_code": item.region, "local_name": item.name, "raw_price": item.price.raw_text}
            for item in sorted(product.items, key=lambda item: item.region)
        ],
        "comparable_regions": comparison.valid_regions,
    }


def scope_of(comparison: ProductComparison) -> dict[str, int]:
    counts = comparison.status_counts
    return {
        "requested_regions": comparison.requested_regions,
        **{name: counts.get(status.value, 0) for name, status in _SCOPE.items()},
    }


def exchange_view(rates: RateBatch, batch_id: str | None) -> dict:
    return {
        "provider": rates.provider,
        "batch_id": batch_id,
        "target_currency": rates.base_currency,
        "stale": any(rate.stale for rate in rates.rates.values()),
        "mixed_rate_dates": rates.mixed_dates,
        "fetched_at": when(rates.fetched_at),
        "error": rates.error,
    }


def summary_of(comparison: ProductComparison) -> dict:
    baseline = next(
        (entry for entry in comparison.entries if entry.region == comparison.baseline_region), None
    )
    usable = baseline is not None and baseline.status is PriceStatus.VALID
    return {
        "min_price": money(comparison.lowest),
        "min_regions": list(comparison.lowest_regions),
        "max_price": money(comparison.highest),
        "max_regions": list(comparison.highest_regions),
        "spread": money(comparison.spread),
        "baseline_region": comparison.baseline_region,
        "baseline_price": money(baseline.converted) if usable else None,
        "baseline_note": comparison.baseline_note,
    }


def item_view(
    entry: RegionPrice, region_status: RegionStatus, local_names: Mapping[str, str]
) -> dict:
    """一个地区的价格条目。没有价格快照的地区由地区状态派生，金额字段都是 ``None``。"""
    converted = entry.status is PriceStatus.VALID
    return {
        "country_code": entry.region,
        "region_status": region_status.value,
        "price_status": entry.status.value,
        "local_name": local_names.get(entry.region),
        "raw_price": entry.raw_price,
        "amount": money(entry.local_amount),
        "currency": entry.local_currency,
        "converted_price": money(entry.converted),
        # 与目标货币相同的地区没有用到汇率（汇率日期为空），不报一个“1”出来
        "fx_rate": money(entry.rate) if converted and entry.rate_date is not None else None,
        "fx_rate_direction": entry.rate_direction
        if converted and entry.rate_date is not None
        else None,
        "fx_date": day(entry.rate_date),
        "above_min_percent": percent(entry.premium_vs_lowest),
        "saving_vs_baseline_percent": percent(entry.saving_vs_baseline),
        "baseline_difference": money(entry.baseline_difference),
        "match_method": entry.method.value if entry.method is not None else None,
        "is_lowest": entry.is_lowest,
        "source_url": entry.source_url,
        "collected_at": when(entry.fetched_at),
        "notes": list(entry.notes),
    }


def names_of(product: Product) -> dict[str, str]:
    """商品在各地区的当地名称。"""
    return {item.region: item.name for item in product.items}


def product_ids_of(products: Iterable[IapProduct]) -> dict[str, str]:
    """商品的标识 → 商品在库里的 ID。"""
    return {product.product_key: product.id for product in products}


def cells_of(comparison: ProductComparison, local_names: Mapping[str, str]) -> list[dict]:
    """矩阵的一列：按地区代码升序的单元格，带本地价格与折算价。"""
    return [
        {
            "price_status": entry.status.value,
            "local_name": local_names.get(entry.region),
            "raw_price": entry.raw_price,
            "amount": money(entry.local_amount),
            "currency": entry.local_currency,
            "converted_price": money(entry.converted),
            "is_lowest": entry.is_lowest,
        }
        for entry in sorted(comparison.entries, key=lambda entry: entry.region)
    ]
