"""任务、地区明细、比价结果、换算、重新归并与导出。

接口只做两件事：把请求转交给执行器，把仓储层里已经固定的事实装配成响应。这里不抓取、
不重新归并、不另算汇率。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse

from appstore_tracker.api import inputs
from appstore_tracker.api.dependencies import DEFAULT_PAGE_SIZE, Page, PageSize, RuntimeDep
from appstore_tracker.api.errors import ApiError, ErrorCode, not_found
from appstore_tracker.api.schemas import (
    ComparisonView,
    ConversionRequest,
    CreateTaskRequest,
    ExportFormat,
    MatrixView,
    ProductsView,
    RegionList,
    SortField,
    SortOrder,
    TaskCreated,
    TaskPage,
    TaskView,
    UnmatchedView,
    VersionView,
)
from appstore_tracker.api.views import (
    cells_of,
    exchange_view,
    item_view,
    names_of,
    product_ref,
    product_view,
    region_view,
    scope_of,
    summary_of,
    task_view,
)
from appstore_tracker.domain import TASK_UNFINISHED_STATUSES, PriceStatus, TaskStatus
from appstore_tracker.format import money, when
from appstore_tracker.matching import Product
from appstore_tracker.models import CrawlTask
from appstore_tracker.service.comparison import (
    ComparisonFilter,
    ProductComparison,
    RegionPrice,
)
from appstore_tracker.service.comparison import (
    SortOrder as CoreOrder,
)
from appstore_tracker.service.executor import CapacityError
from appstore_tracker.service.exports import (
    Row,
    export_rows,
    region_rows,
    to_csv,
    to_json,
    unmatched_rows,
)
from appstore_tracker.service.results import (
    ComparisonBundle,
    ResultNotReady,
    ResultVersionNotFound,
    load_latest,
)
from appstore_tracker.service.versions import Published, convert, recompare
from appstore_tracker.storage.repositories import Repositories

router = APIRouter(prefix="/api/v1", tags=["任务与结果"])

ACCEPTED = 202
CREATED = 201
_CAPACITY_ERRORS = frozenset({ErrorCode.QUEUE_FULL, ErrorCode.REGION_CAPACITY_EXCEEDED})

TaskAction = Callable[[str], Awaitable[CrawlTask | None]]
"""执行器里“基于一个任务再建一个任务”的操作：重试或重新检查。没有可做的地区时返回 ``None``。"""
VersionAction = Callable[[CrawlTask], Awaitable[Published]]
"""基于一个任务建立一个新比价版本的操作：换算或重新归并。"""

# ---- 取任务与装配响应 ----


async def _task(repo: Repositories, task_id: str) -> CrawlTask:
    task = await repo.tasks.get(task_id)
    if task is None:
        raise not_found(ErrorCode.TASK_NOT_FOUND, f"任务 {task_id} 不存在")
    return task


async def _finished(runtime, task_id: str) -> None:
    task = await _task(runtime.repo, task_id)
    if TaskStatus(task.status) in TASK_UNFINISHED_STATUSES:
        raise ApiError(409, ErrorCode.TASK_NOT_FINISHED, "任务还没有结束，等它结束之后再试")


async def _views(runtime, tasks: Sequence[CrawlTask]) -> list[dict]:
    """一组任务的响应。进度与“有没有结果”各用一次汇总查询，不逐个任务去查。"""
    ids = [task.id for task in tasks]
    statuses = await runtime.repo.results.count_by_task(ids)
    versions = await runtime.repo.comparisons.count_by_task(ids)
    cooldown = runtime.executor.cooldown_seconds()
    return [
        task_view(
            task,
            statuses.get(task.id, {}),
            has_result=versions.get(task.id, 0) > 0,
            queue_position=runtime.executor.queue_position(task.id),
            retry_after=cooldown
            if cooldown and TaskStatus(task.status) in TASK_UNFINISHED_STATUSES
            else None,
        )
        for task in tasks
    ]


async def _bundle(
    runtime, task: CrawlTask, version_id: str | None
) -> tuple[ComparisonBundle, dict[str, str]]:
    """任务的比价版本，以及商品标识到库里商品 ID 的对应。"""
    try:
        bundle = await load_latest(runtime.repo, task, version_id)
    except ResultVersionNotFound as exc:
        raise not_found(
            ErrorCode.RESULT_VERSION_NOT_FOUND, f"比价版本 {version_id} 不存在"
        ) from exc
    except ResultNotReady as exc:
        raise not_found(ErrorCode.RESULT_NOT_FOUND, "任务还没有可比的结果") from exc
    products = await runtime.repo.products.list_for_app(task.app_id)
    return bundle, {product.product_key: product.id for product in products}


def _known(bundle: ComparisonBundle, ids: Mapping[str, str]) -> list[Product]:
    return [product for product in bundle.products if product.product_key in ids]


def _select(bundle: ComparisonBundle, ids: Mapping[str, str], product_id: str | None) -> Product:
    """按商品 ID（或商品标识）取一个商品；不给就取第一个有有效价格的，再不行取第一个。"""
    known = _known(bundle, ids)
    if product_id is None:
        if not known:
            raise not_found(ErrorCode.PRODUCT_NOT_FOUND, "结果里没有归并出任何标准商品")
        with_prices = [
            product
            for product in known
            if any(entry.status is PriceStatus.VALID for entry in bundle.compare(product).entries)
        ]
        return (with_prices or known)[0]
    for product in known:
        if ids[product.product_key] == product_id or product.product_key == product_id:
            return product
    raise not_found(ErrorCode.PRODUCT_NOT_FOUND, f"商品 {product_id} 不在这个任务的结果里")


def _filters(
    regions: str | None,
    currencies: str | None,
    price_status: str | None,
    valid_only: bool,
    min_converted: str | None,
    max_converted: str | None,
) -> tuple[ComparisonFilter, frozenset[PriceStatus] | None]:
    """比价的筛选条件。价格状态的筛选由接口层完成，其余交给纯计算。"""
    allowed = inputs.price_statuses(price_status)
    if valid_only:
        allowed = (allowed or frozenset()) | {PriceStatus.VALID}
    return (
        ComparisonFilter(
            regions=inputs.region_codes(regions),
            currencies=inputs.currency_codes(currencies),
            min_converted=inputs.amount(min_converted, "min_converted"),
            max_converted=inputs.amount(max_converted, "max_converted"),
        ),
        allowed,
    )


def _baseline(baseline_region: str | None) -> str | None:
    return next(iter(inputs.region_codes(baseline_region, "baseline_region")), None)


def _sorted(items: Sequence[RegionPrice], sort: str, order: str) -> list[RegionPrice]:
    """折算价之外的排序。有值的排在前面，其余保持纯计算给定的先后（状态、地区代码）。"""
    if sort == "country_code":
        return sorted(items, key=lambda entry: entry.region, reverse=order == "desc")
    value = {
        "above_min_percent": lambda entry: entry.premium_vs_lowest,
        "collected_at": lambda entry: entry.fetched_at,
    }[sort]
    valued = [entry for entry in items if value(entry) is not None]
    rest = [entry for entry in items if value(entry) is None]
    valued.sort(key=value, reverse=order == "desc")
    return valued + rest


# ---- 创建、列表、详情、地区 ----


@router.post("/tasks", response_model=TaskCreated, status_code=ACCEPTED)
async def create_task(body: CreateTaskRequest, request: Request, runtime: RuntimeDep) -> dict:
    """创建采集任务。地区集合在创建时固化；带同一个幂等键的重复提交返回已有的任务。"""
    app_id = inputs.app_id(body.app)
    regions = inputs.requested_regions(body.region_mode, body.regions, runtime.catalog)
    target = await inputs.supported_currency(runtime, body.target_currency)
    key = request.headers.get("Idempotency-Key") or body.idempotency_key
    try:
        task = await runtime.executor.submit(
            app_id,
            regions,
            target_currency=target,
            force_refresh=body.force_refresh,
            idempotency_key=key,
        )
    except CapacityError as exc:
        status = 429 if ErrorCode(exc.code) in _CAPACITY_ERRORS else 422
        raise ApiError(status, exc.code, exc.message, retry_after=exc.retry_after) from exc
    same = (
        task.app_id == app_id
        and task.requested_regions == regions
        and task.target_currency == target
        and task.force_refresh == body.force_refresh
    )
    if not same:  # 同一个幂等键却换了参数：什么都没创建，也不占用容量
        raise ApiError(
            409, ErrorCode.IDEMPOTENCY_KEY_CONFLICT, "这个幂等键已经用于另一个不同的请求"
        )
    return {
        "task_id": task.id,
        "app_id": task.app_id,
        "status": task.status,
        "total_regions": len(task.requested_regions),
        "target_currency": task.target_currency,
    }


@router.get("/tasks", response_model=TaskPage)
async def list_tasks(
    runtime: RuntimeDep,
    app_id: str | None = None,
    status: str | None = None,
    page: Page = 1,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
) -> dict:
    """任务列表，按创建时间从新到旧。"""
    if status is not None and not any(member.value == status for member in TaskStatus):
        raise ApiError(422, ErrorCode.INVALID_ARGUMENT, f"未知的任务状态：{status!r}")
    if app_id is not None:
        app_id = inputs.app_id(app_id)
    tasks = await runtime.repo.tasks.list(
        app_id=app_id, status=status, limit=page_size, offset=(page - 1) * page_size
    )
    return {
        "items": await _views(runtime, tasks),
        "total": await runtime.repo.tasks.count(app_id=app_id, status=status),
        "page": page,
        "page_size": page_size,
    }


@router.get("/tasks/{task_id}", response_model=TaskView)
async def task_detail(runtime: RuntimeDep, task_id: str) -> dict:
    """任务的状态、阶段与进度。"""
    return (await _views(runtime, [await _task(runtime.repo, task_id)]))[0]


@router.get("/tasks/{task_id}/regions", response_model=RegionList)
async def task_regions(runtime: RuntimeDep, task_id: str) -> dict:
    """每个请求地区一条记录：状态、证据、来源与下次重试时间。"""
    task = await _task(runtime.repo, task_id)
    results = await runtime.repo.results.list_for_task(task.id)
    return {"task_id": task.id, "items": [region_view(result) for result in results]}


# ---- 取消、重试、重新检查 ----


@router.post("/tasks/{task_id}/cancel", response_model=TaskView)
async def cancel_task(runtime: RuntimeDep, task_id: str) -> dict:
    """取消一个还没结束的任务。已经结束的任务返回 409。"""
    stored = await _task(runtime.repo, task_id)
    if TaskStatus(stored.status) not in TASK_UNFINISHED_STATUSES:
        raise ApiError(409, ErrorCode.TASK_NOT_CANCELLABLE, "任务已经结束，不能再取消")
    return (await _views(runtime, [await runtime.executor.cancel(task_id)]))[0]


async def _resubmit(
    runtime,
    task_id: str,
    action: TaskAction,
    empty: ErrorCode,
    what: str,
) -> dict:
    await _finished(runtime, task_id)
    task = await action(task_id)
    if task is None:
        raise ApiError(409, empty, f"这个任务没有{what}")
    return (await _views(runtime, [task]))[0]


@router.post("/tasks/{task_id}/retry", response_model=TaskView, status_code=ACCEPTED)
async def retry_task(runtime: RuntimeDep, task_id: str) -> dict:
    """为出错的地区创建一个关联原任务的新任务；原任务不变。"""
    action = runtime.executor.retry
    return await _resubmit(runtime, task_id, action, ErrorCode.NOTHING_TO_RETRY, "需要重试的地区")


@router.post("/tasks/{task_id}/recheck", response_model=TaskView, status_code=ACCEPTED)
async def recheck_task(runtime: RuntimeDep, task_id: str) -> dict:
    """为确认不可用的地区创建一个强制刷新的新任务。"""
    action = runtime.executor.recheck
    return await _resubmit(
        runtime, task_id, action, ErrorCode.NOTHING_TO_RECHECK, "可以重新检查的不可用地区"
    )


# ---- 比价结果 ----


@router.get("/tasks/{task_id}/products", response_model=ProductsView)
async def products(runtime: RuntimeDep, task_id: str, result_version: str | None = None) -> dict:
    """这次任务的比价版本与标准商品：每个商品在各地区的成员与可比地区数。"""
    stored = await _task(runtime.repo, task_id)
    bundle, ids = await _bundle(runtime, stored, result_version)
    return {
        "task_id": stored.id,
        "result_version": bundle.version.id,
        "target_currency": bundle.rates.base_currency,
        "mapping_version": bundle.version.mapping_version,
        "products": [
            product_view(product, ids[product.product_key], bundle.compare(product))
            for product in _known(bundle, ids)
        ],
    }


@router.get("/tasks/{task_id}/comparison", response_model=ComparisonView)
async def comparison(
    runtime: RuntimeDep,
    task_id: str,
    product_id: str | None = None,
    result_version: str | None = None,
    baseline_region: str | None = None,
    sort: SortField = "converted_price",
    order: SortOrder = "asc",
    page: Page = 1,
    page_size: PageSize = DEFAULT_PAGE_SIZE,
    regions: str | None = None,
    currencies: str | None = None,
    price_status: str | None = None,
    valid_only: bool = False,
    min_converted: str | None = None,
    max_converted: str | None = None,
) -> dict:
    """一个商品在全部请求地区的比价。默认包含不可比的地区，由地区记录派生，不制造价格快照。"""
    stored = await _task(runtime.repo, task_id)
    bundle, ids = await _bundle(runtime, stored, result_version)
    product = _select(bundle, ids, product_id)
    filters, allowed = _filters(
        regions, currencies, price_status, valid_only, min_converted, max_converted
    )
    options = {"baseline_region": _baseline(baseline_region), "filters": filters}
    if sort == "converted_price" and allowed is None:
        shown = bundle.compare(
            product,
            **options,
            sort=CoreOrder.CONVERTED_ASC if order == "asc" else CoreOrder.CONVERTED_DESC,
            page=page,
            page_size=page_size,
        )
    else:
        whole = bundle.compare(product, **options, page_size=None)
        items = [entry for entry in whole.items if allowed is None or entry.status in allowed]
        if sort != "converted_price":
            items = _sorted(items, sort, order)
        start = (page - 1) * page_size
        shown = replace(whole, items=tuple(items[start : start + page_size]), total=len(items))
    return _comparison_view(stored, bundle, ids, product, shown, page, page_size)


def _comparison_view(
    task: CrawlTask,
    bundle: ComparisonBundle,
    ids: Mapping[str, str],
    product: Product,
    shown: ProductComparison,
    page: int,
    page_size: int,
) -> dict:
    names = names_of(product)
    statuses = {code: snapshot.status for code, snapshot in bundle.regions.items()}
    return {
        "task_id": task.id,
        "result_version": bundle.version.id,
        "product": product_ref(product, ids[product.product_key]),
        "target_currency": bundle.rates.base_currency,
        "scope": scope_of(shown),
        "exchange": exchange_view(bundle.rates, bundle.version.fx_batch_id),
        "summary": summary_of(shown),
        "items": [item_view(entry, statuses[entry.region], names) for entry in shown.items],
        "pagination": {"page": page, "page_size": page_size, "total": shown.total},
    }


@router.get("/tasks/{task_id}/matrix", response_model=MatrixView)
async def matrix(
    runtime: RuntimeDep,
    task_id: str,
    result_version: str | None = None,
    price: Literal["local", "converted"] = "converted",
    regions: str | None = None,
) -> dict:
    """地区与商品的矩阵：行是请求地区，列是标准商品，每列各自标出最低价。"""
    stored = await _task(runtime.repo, task_id)
    bundle, ids = await _bundle(runtime, stored, result_version)
    wanted = inputs.region_codes(regions)
    compared = [
        (product, bundle.compare(product), names_of(product)) for product in _known(bundle, ids)
    ]
    order = sorted(bundle.regions)
    records = {result.country_code: result for result in bundle.results}
    rows = []
    for index, code in enumerate(order):
        if wanted and code not in wanted:
            continue
        rows.append(
            {
                "country_code": code,
                "region_status": bundle.regions[code].status.value,
                "availability_reason": records[code].availability_reason
                if code in records
                else None,
                "cells": [cells_of(comparison, names)[index] for _, comparison, names in compared],
            }
        )
    return {
        "task_id": stored.id,
        "result_version": bundle.version.id,
        "target_currency": bundle.rates.base_currency,
        "price": price,
        "columns": [product_ref(product, ids[product.product_key]) for product, _, _ in compared],
        "rows": rows,
    }


@router.get("/tasks/{task_id}/unmatched", response_model=UnmatchedView)
async def unmatched(runtime: RuntimeDep, task_id: str, result_version: str | None = None) -> dict:
    """未匹配清单：无法可靠归并的地区商品，带原因与候选标准商品。"""
    stored = await _task(runtime.repo, task_id)
    bundle, ids = await _bundle(runtime, stored, result_version)
    by_key = {product.product_key: product for product in bundle.products}
    items = []
    for entry in sorted(bundle.unmatched, key=lambda entry: (entry.item.region, entry.item.name)):
        item = entry.item
        snapshot_id = bundle.snapshot_for.get(
            (item.region, item.price.raw_text, item.normalized_name)
        )
        if snapshot_id is None:
            continue
        region = bundle.regions[item.region]
        candidates = [
            product_ref(by_key[key], ids[key])
            for key in [candidate.product_key for candidate in entry.candidates]
            if key in by_key and key in ids
        ]
        items.append(
            {
                "snapshot_id": snapshot_id,
                "country_code": item.region,
                "local_name": item.name,
                "raw_price": item.price.raw_text,
                "amount": money(item.price.amount),
                "currency": item.price.currency,
                "collected_at": when(region.fetched_at),
                "reason": entry.reason,
                "candidates": candidates,
                "source_url": region.source_url,
            }
        )
    return {"task_id": stored.id, "result_version": bundle.version.id, "items": items}


# ---- 换算与重新归并 ----


async def _version(runtime, task_id: str, build: VersionAction) -> dict:
    stored = await _task(runtime.repo, task_id)
    try:
        version, _ = await build(stored)
    except ResultNotReady as exc:
        raise ApiError(409, ErrorCode.RESULT_NOT_READY, "任务还没有可比的价格") from exc
    rates = await runtime.repo.fx.load(version.fx_batch_id)
    return {
        "task_id": task_id,
        "result_version": version.id,
        "target_currency": version.target_currency,
        "mapping_version": version.mapping_version,
        "exchange": exchange_view(rates, version.fx_batch_id),
    }


@router.post("/tasks/{task_id}/conversions", response_model=VersionView, status_code=CREATED)
async def conversion(runtime: RuntimeDep, task_id: str, body: ConversionRequest) -> dict:
    """用任务已有的价格按新的目标货币建立比价版本。不访问 Apple。"""
    target = await inputs.supported_currency(runtime, body.target_currency)

    async def build(stored: CrawlTask) -> Published:
        return await convert(
            runtime.repo,
            runtime.exchange,
            task=stored,
            target_currency=target,
            refresh_rates=body.refresh_rates,
        )

    return await _version(runtime, task_id, build)


@router.post("/tasks/{task_id}/recompare", response_model=VersionView, status_code=CREATED)
async def recompare_task(runtime: RuntimeDep, task_id: str) -> dict:
    """用任务已有的价格与当前的人工分组重新归并，建立新的比价版本。不访问 Apple。"""

    async def build(stored: CrawlTask) -> Published:
        return await recompare(runtime.repo, task=stored)

    return await _version(runtime, task_id, build)


# ---- 导出 ----


@router.get("/tasks/{task_id}/export")
async def export(
    runtime: RuntimeDep,
    task_id: str,
    format: ExportFormat = "json",
    product_id: str | None = None,
    result_version: str | None = None,
    baseline_region: str | None = None,
    sort: SortField = "converted_price",
    order: SortOrder = "asc",
    regions: str | None = None,
    currencies: str | None = None,
    price_status: str | None = None,
    valid_only: bool = False,
    min_converted: str | None = None,
    max_converted: str | None = None,
) -> Response:
    """导出 JSON 或 CSV，范围与比价接口的筛选条件一致，默认包含不可用的地区。"""
    stored = await _task(runtime.repo, task_id)
    filters, allowed = _filters(
        regions, currencies, price_status, valid_only, min_converted, max_converted
    )
    version_id: str | None = None
    rows: list[Row] = []
    try:
        bundle, ids = await _bundle(runtime, stored, result_version)
    except ApiError as exc:
        if exc.code is not ErrorCode.RESULT_NOT_FOUND or result_version is not None:
            raise
    else:
        version_id = bundle.version.id
        options = {
            "baseline_region": _baseline(baseline_region),
            "filters": filters,
            "page_size": None,
        }
        chosen = (
            [_select(bundle, ids, product_id)] if product_id is not None else _known(bundle, ids)
        )
        exported = []
        for product in chosen:
            shown = bundle.compare(product, **options)
            items = [entry for entry in shown.items if allowed is None or entry.status in allowed]
            if sort != "converted_price":
                items = _sorted(items, sort, order)
            exported.append((product, ids[product.product_key], replace(shown, items=tuple(items))))
        rows = export_rows(stored, bundle.results, exported)
        if product_id is None and (allowed is None or PriceStatus.UNMATCHED in allowed):
            # 未匹配的商品不属于任何标准商品，各占一行排在后面
            records = {result.country_code: result for result in bundle.results}
            rows.extend(
                unmatched_rows(stored, bundle.unmatched, bundle.regions, records, filters.regions)
            )
    if version_id is None:  # 还没有可比的结果：导出地区执行清单
        results = await runtime.repo.results.list_for_task(task_id)
        rows = region_rows(stored, results)
    scope = {
        "product_id": product_id,
        "regions": sorted(filters.regions) if filters.regions else None,
        "currencies": sorted(filters.currencies) if filters.currencies else None,
        "price_status": sorted(status.value for status in allowed) if allowed is not None else None,
        "min_converted": money(filters.min_converted),
        "max_converted": money(filters.max_converted),
    }
    filename = f"app-{stored.app_id}-{task_id}"
    if format == "csv":
        return Response(
            to_csv(rows),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}.csv"'},
        )
    return JSONResponse(
        to_json(stored, version_id, rows, scope),
        headers={"Content-Disposition": f'attachment; filename="{filename}.json"'},
    )
