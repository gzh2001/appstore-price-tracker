"""导出：JSON 与 CSV。CSV 做公式注入防护，缺失金额是空字段，默认包含不可用地区。"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence

from appstore_tracker.domain import PriceStatus
from appstore_tracker.format import day, money, when
from appstore_tracker.matching import Product, UnmatchedItem
from appstore_tracker.models import CrawlResult, CrawlTask
from appstore_tracker.service.comparison import ProductComparison, RegionSnapshot

CSV_COLUMNS = (
    "app_id",
    "product_id",
    "product_name",
    "country_code",
    "region_status",
    "price_status",
    "local_name",
    "raw_price",
    "currency",
    "amount",
    "converted_price",
    "target_currency",
    "fx_rate",
    "fx_rate_date",
    "match_method",
    "collected_at",
    "availability_reason",
    "error_code",
    "source_url",
)
Row = dict[str, str | None]
Exported = tuple[Product, str, ProductComparison]
"""一个导出项：标准商品、它在库里的 ID、它在全部请求地区的比价结果。"""

EXTERNAL_TEXT = (
    "product_name",
    "local_name",
    "raw_price",
    "availability_reason",
    "error_code",
    "source_url",
)
"""来自页面、内容不由本系统决定的文本列。其余列要么是程序算出的数字，要么是枚举值。"""

FORMULA_PREFIXES = ("=", "+", "-", "@")


def guard(text: str | None) -> str | None:
    """以 ``=``、``+``、``-``、``@`` 开头的外部文本前面加一个单引号。

    表格软件因此把它当成普通文本，不会执行成公式。前面带空白、制表符或换行的也算。
    数值列不经过这里，保持数值语义。
    """
    if text is None:
        return None
    stripped = text.lstrip(" \t\r\n")
    return f"'{text}" if stripped[:1] in FORMULA_PREFIXES else text


def export_rows(
    task: CrawlTask, results: Sequence[CrawlResult], exported: Sequence[Exported]
) -> list[Row]:
    """导出的行：每个地区的每个商品一行。没有商品时每个地区一行，商品相关的列留空。"""
    records = {result.country_code: result for result in results}

    def region_columns(code: str) -> Row:
        record = records.get(code)
        if record is None:
            return {"country_code": code}
        return {
            "country_code": code,
            "region_status": record.status,
            "availability_reason": record.availability_reason,
            "error_code": record.error_code,
        }

    rows: list[Row] = []
    for product, product_id, comparison in exported:
        names = {item.region: item.name for item in product.items}
        # items 是筛选之后的那一部分（导出不分页）；entries 是全部请求地区
        for entry in comparison.items:
            priced = entry.status is PriceStatus.VALID
            rows.append(
                {
                    "app_id": task.app_id,
                    "product_id": product_id,
                    "product_name": product.display_name,
                    **region_columns(entry.region),
                    "price_status": entry.status.value,
                    "local_name": names.get(entry.region),
                    "raw_price": entry.raw_price,
                    "currency": entry.local_currency,
                    "amount": money(entry.local_amount),
                    "converted_price": money(entry.converted),
                    "target_currency": comparison.target_currency,
                    # 与目标货币相同的地区没有用到汇率，不报一个“1”出来
                    "fx_rate": money(entry.rate)
                    if priced and entry.rate_date is not None
                    else None,
                    "fx_rate_date": day(entry.rate_date),
                    "match_method": entry.method.value if entry.method is not None else None,
                    "collected_at": when(entry.fetched_at),
                    "source_url": entry.source_url,
                }
            )
    return rows


def region_rows(task: CrawlTask, results: Sequence[CrawlResult]) -> list[Row]:
    """地区执行清单：每个地区一行，商品相关的列留空。任务还没有任何比价结果时用它。"""
    return [
        {
            "app_id": task.app_id,
            "country_code": result.country_code,
            "region_status": result.status,
            "availability_reason": result.availability_reason,
            "error_code": result.error_code,
            "source_url": result.source_url,
        }
        for result in sorted(results, key=lambda result: result.country_code)
    ]


def unmatched_rows(
    task: CrawlTask,
    unmatched: Sequence[UnmatchedItem],
    regions: Mapping[str, RegionSnapshot],
    records: Mapping[str, CrawlResult],
    wanted: frozenset[str] = frozenset(),
) -> list[Row]:
    """未匹配的商品也各占一行：商品相关的列留空，价格状态是 UNMATCHED。"""
    rows: list[Row] = []
    for entry in sorted(unmatched, key=lambda entry: (entry.item.region, entry.item.name)):
        item, record = entry.item, records.get(entry.item.region)
        region = regions.get(item.region)
        if wanted and item.region not in wanted:
            continue
        rows.append(
            {
                "app_id": task.app_id,
                "country_code": item.region,
                "region_status": record.status if record else None,
                "price_status": "UNMATCHED",
                "local_name": item.name,
                "raw_price": item.price.raw_text,
                "currency": item.price.currency,
                "amount": money(item.price.amount),
                "collected_at": when(region.fetched_at) if region else None,
                "availability_reason": record.availability_reason if record else None,
                "error_code": record.error_code if record else None,
                "source_url": region.source_url if region else None,
            }
        )
    return rows


def to_csv(rows: Sequence[Row]) -> str:
    """CSV 文本（UTF-8，不带 BOM）。缺失的值是空字段。"""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    for row in rows:
        writer.writerow(
            guard(row.get(column)) if column in EXTERNAL_TEXT else row.get(column)
            for column in CSV_COLUMNS
        )
    return buffer.getvalue()


def to_json(
    task: CrawlTask, version_id: str | None, rows: Sequence[Row], scope: Mapping[str, object]
) -> dict:
    """JSON 文档：与 CSV 相同的行，外加任务、结果版本与导出范围的说明。"""
    return {
        "task": {
            "task_id": task.id,
            "app_id": task.app_id,
            "status": task.status,
            "result_status": task.result_status,
            "requested_regions": list(task.requested_regions),
            "target_currency": task.target_currency,
            "created_at": when(task.created_at),
            "finished_at": when(task.finished_at),
        },
        "result_version": version_id,
        "scope": dict(scope),
        "columns": list(CSV_COLUMNS),
        "rows": [dict(row) for row in rows],
    }
