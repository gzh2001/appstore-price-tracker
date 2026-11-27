"""接口的请求与响应模型。

约定（需求文档 §7.1）：App ID、商品 ID、任务 ID、结果版本 ID、金额与汇率都是字符串；计数与
分页是整数；缺失或不可计算的值是 ``null``，不用 0 代替；时间是 ISO 8601 的 UTC。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RegionMode = Literal["selected", "all"]
SortField = Literal["converted_price", "above_min_percent", "country_code", "collected_at"]
SortOrder = Literal["asc", "desc"]
ExportFormat = Literal["json", "csv"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- 错误


class ErrorBody(BaseModel):
    code: str
    message: str
    request_id: str
    retryable: bool


class ErrorResponse(BaseModel):
    error: ErrorBody


# ---------------------------------------------------------------- 地区、货币、健康


class StorefrontView(BaseModel):
    country_code: str
    name_zh: str
    name_en: str
    default_currency: str
    currency_codes: list[str]
    locale: str
    enabled: bool
    group: str
    verified_at: str | None = None


class StorefrontList(BaseModel):
    items: list[StorefrontView]
    enabled_count: int


class CurrencyList(BaseModel):
    default: str
    currencies: list[str]


class Health(BaseModel):
    status: str = "ok"


class Readiness(BaseModel):
    ready: bool


class Metrics(BaseModel):
    running_tasks: int
    queued_tasks: int
    apple_in_flight: int
    requests_started: int
    request_rate: float
    retries: int
    cooldown_remaining: float
    cache_hits: int
    cache_misses: int
    shared_fetches: int
    cache_hit_rate: float | None = None


# ---------------------------------------------------------------- 任务


class CreateTaskRequest(_Model):
    app: str = Field(min_length=1, description="App Store 链接或数字 App ID")
    region_mode: RegionMode
    regions: list[str] = Field(
        default_factory=list, description="region_mode 为 selected 时的地区代码"
    )
    target_currency: str = Field(description="三位大写字母的 ISO 4217 代码")
    force_refresh: bool = False
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)


class TaskCreated(BaseModel):
    """创建任务的响应。任务已被接受，抓取在后台进行。"""

    task_id: str
    app_id: str
    status: str
    total_regions: int
    target_currency: str


class Progress(BaseModel):
    total: int
    completed: int
    success: int
    failed: int
    no_iap: int
    unavailable: int
    availability_unknown: int
    not_listed: int
    partial_parse: int
    cancelled: int
    pending: int
    fetching: int
    retry_wait: int
    percent: int


class TaskView(BaseModel):
    task_id: str
    app_id: str
    parent_task_id: str | None = None
    status: str
    stage: str | None = None
    result_status: str | None = None
    result_available: bool
    requested_regions: list[str]
    total_regions: int
    target_currency: str
    force_refresh: bool
    queue_position: int | None = None
    retry_after_seconds: int | None = None
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    progress: Progress


class TaskPage(BaseModel):
    items: list[TaskView]
    total: int
    page: int
    page_size: int


class RegionView(BaseModel):
    country_code: str
    status: str
    availability_reason: str | None = None
    evidence_type: str | None = None
    retryable: bool
    http_status: int | None = None
    source_url: str | None = None
    final_url: str | None = None
    checked_at: str | None = None
    cache_hit: bool
    attempts: int
    error_code: str | None = None
    next_retry_at: str | None = None
    cache_expires_at: str | None = None


class RegionList(BaseModel):
    task_id: str
    items: list[RegionView]


# ---------------------------------------------------------------- 比价结果


class ProductRef(BaseModel):
    id: str
    key: str
    name: str
    match_method: str


class ProductMember(BaseModel):
    country_code: str
    local_name: str
    raw_price: str


class ProductView(ProductRef):
    members: list[ProductMember]
    comparable_regions: int


class ProductsView(BaseModel):
    task_id: str
    result_version: str
    target_currency: str
    mapping_version: int
    products: list[ProductView]


class Scope(BaseModel):
    """按当前商品对全部请求地区的互斥分类，之和等于 ``requested_regions``。"""

    requested_regions: int
    comparable_regions: int
    app_unavailable_regions: int
    no_iap_regions: int
    product_unavailable_regions: int
    product_not_listed_regions: int
    unknown_regions: int
    unmatched_regions: int
    parse_error_regions: int
    fx_unavailable_regions: int
    failed_regions: int
    cancelled_regions: int
    pending_regions: int


class ExchangeView(BaseModel):
    provider: str
    batch_id: str | None = None
    target_currency: str
    stale: bool
    mixed_rate_dates: bool
    fetched_at: str
    error: str | None = None


class Summary(BaseModel):
    min_price: str | None = None
    min_regions: list[str]
    max_price: str | None = None
    max_regions: list[str]
    spread: str | None = None
    baseline_region: str | None = None
    baseline_price: str | None = None
    baseline_note: str | None = None


class ComparisonItem(BaseModel):
    """一个请求地区的价格条目。没有价格快照的地区由地区记录派生，金额字段都是 ``null``。"""

    country_code: str
    region_status: str
    price_status: str
    local_name: str | None = None
    raw_price: str | None = None
    amount: str | None = None
    currency: str | None = None
    converted_price: str | None = None
    fx_rate: str | None = None
    fx_rate_direction: str | None = None
    fx_date: str | None = None
    above_min_percent: str | None = None
    saving_vs_baseline_percent: str | None = None
    baseline_difference: str | None = None
    match_method: str | None = None
    is_lowest: bool = False
    source_url: str | None = None
    collected_at: str | None = None
    notes: list[str] = Field(default_factory=list)


class Pagination(BaseModel):
    page: int
    page_size: int
    total: int


class ComparisonView(BaseModel):
    task_id: str
    result_version: str
    product: ProductRef
    target_currency: str
    scope: Scope
    exchange: ExchangeView
    summary: Summary
    items: list[ComparisonItem]
    pagination: Pagination


class MatrixCell(BaseModel):
    price_status: str
    local_name: str | None = None
    raw_price: str | None = None
    amount: str | None = None
    currency: str | None = None
    converted_price: str | None = None
    is_lowest: bool = False


class MatrixRow(BaseModel):
    """一行是一个请求地区；``cells`` 与 ``columns`` 一一对应。"""

    country_code: str
    region_status: str
    availability_reason: str | None = None
    cells: list[MatrixCell]


class MatrixView(BaseModel):
    task_id: str
    result_version: str
    target_currency: str
    price: Literal["local", "converted"]
    columns: list[ProductRef]
    rows: list[MatrixRow]


class UnmatchedItemView(BaseModel):
    snapshot_id: str
    country_code: str
    local_name: str
    raw_price: str
    amount: str | None = None
    currency: str | None = None
    collected_at: str
    reason: str
    candidates: list[ProductRef] = Field(default_factory=list)
    source_url: str | None = None


class UnmatchedView(BaseModel):
    task_id: str
    result_version: str
    items: list[UnmatchedItemView]


class ConversionRequest(_Model):
    target_currency: str
    refresh_rates: bool = False


class VersionView(BaseModel):
    task_id: str
    result_version: str
    target_currency: str
    mapping_version: int
    exchange: ExchangeView


# ---------------------------------------------------------------- 应用与人工分组


class AppView(BaseModel):
    app_id: str
    name: str | None = None
    bundle_id: str | None = None
    icon_url: str | None = None
    last_queried_at: str | None = None
    regions_with_pages: list[str]
    product_count: int


class MappingMember(BaseModel):
    region: str
    name: str


class MappingGroupRequest(_Model):
    """一个人工分组。不给 ``target`` 就是新建一个标准商品，给了就并入那个商品。"""

    members: list[MappingMember] = Field(min_length=1)
    label: str | None = Field(default=None, max_length=200)
    target: str | None = None


class MappingsRequest(_Model):
    groups: list[MappingGroupRequest]


class MappingGroup(BaseModel):
    group_id: str
    label: str | None = None
    target: str | None = None
    product_key: str
    members: list[MappingMember]


class MappingsView(BaseModel):
    app_id: str
    version: int
    groups: list[MappingGroup]


# ---------------------------------------------------------------- 汇率


class RateView(BaseModel):
    currency: str
    rate: str | None = None
    rate_date: str | None = None
    stale: bool = False
    missing_reason: str | None = None


class ExchangeRatesView(BaseModel):
    provider: str
    base: str
    fetched_at: str
    stale: bool
    mixed_rate_dates: bool
    error: str | None = None
    rates: list[RateView]
