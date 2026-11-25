"""数据表（需求文档 §8）：11 张表的 ORM 模型。

金额与时间用 ``storage.amount`` 里的两个类型。所有主键都是应用生成的文本。
原始事实的不可覆盖由迁移里的触发器保证，见各表的说明。
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from appstore_tracker.storage.amount import Amount, UTCDateTime

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}
"""约束的统一命名，迁移与 SQLite 里按这个名字引用。"""


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


TABLE_NAMES = (
    "apps",
    "storefronts",
    "crawl_tasks",
    "crawl_results",
    "iap_products",
    "product_aliases",
    "price_snapshots",
    "fx_batches",
    "exchange_rates",
    "comparison_versions",
    "comparison_items",
)


class App(Base):
    """应用元数据。"""

    __tablename__ = "apps"

    app_id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    bundle_id: Mapped[str | None] = mapped_column(Text)
    developer: Mapped[str | None] = mapped_column(Text)
    icon_url: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Storefront(Base):
    """地区清单在启动时的快照。事实来源是 ``config/storefronts.yaml``。"""

    __tablename__ = "storefronts"

    country_code: Mapped[str] = mapped_column(Text, primary_key=True)
    name_zh: Mapped[str] = mapped_column(Text)
    name_en: Mapped[str] = mapped_column(Text)
    default_currency: Mapped[str] = mapped_column(Text)
    locale: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool]
    verified_at: Mapped[date]


class CrawlTask(Base):
    """一次比价查询任务。同一个幂等键只对应一个任务。"""

    __tablename__ = "crawl_tasks"
    __table_args__ = (
        Index("uq_crawl_tasks_idempotency_key", "idempotency_key", unique=True),
        Index("ix_crawl_tasks_status_created", "status", "created_at"),
        Index("ix_crawl_tasks_app_created", "app_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    app_id: Mapped[str] = mapped_column(ForeignKey("apps.app_id"))
    parent_task_id: Mapped[str | None] = mapped_column(ForeignKey("crawl_tasks.id"))
    requested_regions: Mapped[list[str]] = mapped_column(JSON, default=list)
    target_currency: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    stage: Mapped[str | None] = mapped_column(Text)
    result_status: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(Text)
    force_refresh: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    deadline_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class CrawlResult(Base):
    """一个任务在一个地区的执行记录。

    同一任务同一地区只有一条。进入终态之后事实字段不可改，由触发器保证；
    缓存命中时 ``cache_source_id`` 指向旧的采集记录，不复制价格快照。
    """

    __tablename__ = "crawl_results"
    __table_args__ = (
        UniqueConstraint("task_id", "country_code"),
        Index("ix_crawl_results_country_status_fetched", "country_code", "status", "fetched_at"),
        Index("ix_crawl_results_country_cache_expires", "country_code", "cache_expires_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("crawl_tasks.id"), index=True)
    country_code: Mapped[str] = mapped_column(ForeignKey("storefronts.country_code"))
    status: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str | None] = mapped_column(Text)
    final_url: Mapped[str | None] = mapped_column(Text)
    error_code: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    fetched_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cache_source_id: Mapped[str | None] = mapped_column(ForeignKey("crawl_results.id"))
    http_status: Mapped[int | None]
    availability_reason: Mapped[str | None] = mapped_column(Text)
    evidence_type: Mapped[str | None] = mapped_column(Text)
    retryable: Mapped[bool] = mapped_column(Boolean, default=False)
    next_retry_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    cache_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    language: Mapped[str | None] = mapped_column(Text)
    parser_version: Mapped[str | None] = mapped_column(Text)


class IapProduct(Base):
    """标准商品。``product_key`` 是归并时生成的确定性标识，在同一应用内唯一。"""

    __tablename__ = "iap_products"
    __table_args__ = (
        UniqueConstraint("app_id", "product_key"),
        Index(
            "uq_iap_products_apple_product_id",
            "app_id",
            "apple_product_id",
            unique=True,
            sqlite_where=text("apple_product_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    app_id: Mapped[str] = mapped_column(ForeignKey("apps.app_id"), index=True)
    product_key: Mapped[str] = mapped_column(Text)
    apple_product_id: Mapped[str | None] = mapped_column(Text)
    canonical_name: Mapped[str] = mapped_column(Text)
    product_type: Mapped[str | None] = mapped_column(Text)
    subscription_period: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class ProductAlias(Base):
    """人工分组的一个成员：地区加标准化名称。这张表是人工分组的唯一事实来源。

    ``group_key`` 是成员所在的分组；同一应用里一个条目只能属于一个分组，由唯一约束保证。
    """

    __tablename__ = "product_aliases"
    __table_args__ = (UniqueConstraint("app_id", "country_code", "alias"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    product_id: Mapped[str] = mapped_column(ForeignKey("iap_products.id"), index=True)
    app_id: Mapped[str] = mapped_column(ForeignKey("apps.app_id"))
    group_key: Mapped[str] = mapped_column(Text)
    country_code: Mapped[str] = mapped_column(ForeignKey("storefronts.country_code"))
    language: Mapped[str | None] = mapped_column(Text)
    alias: Mapped[str] = mapped_column(Text)
    mapping_version: Mapped[int]


class PriceSnapshot(Base):
    """原始价格快照。写入后不可修改，由触发器保证。

    ``match_status`` 与 ``product_id`` 是采集当时的匹配结果，不是全局当前事实；
    重新归并的结论写在比价条目里。
    """

    __tablename__ = "price_snapshots"
    __table_args__ = (
        Index("ix_price_snapshots_product_collected", "product_id", "collected_at"),
        Index("ix_price_snapshots_currency_collected", "currency", "collected_at"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    crawl_result_id: Mapped[str] = mapped_column(ForeignKey("crawl_results.id"), index=True)
    product_id: Mapped[str | None] = mapped_column(ForeignKey("iap_products.id"))
    apple_product_id: Mapped[str | None] = mapped_column(Text)
    position: Mapped[int]
    local_name: Mapped[str] = mapped_column(Text)
    raw_price: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal | None] = mapped_column(Amount)
    currency: Mapped[str | None] = mapped_column(Text)
    repeat_count: Mapped[int] = mapped_column(Integer, default=1)
    match_status: Mapped[str] = mapped_column(Text)
    parse_status: Mapped[str] = mapped_column(Text)
    unmatched_reason: Mapped[str | None] = mapped_column(Text)
    parser_version: Mapped[str] = mapped_column(Text)
    collected_at: Mapped[datetime] = mapped_column(UTCDateTime)


class FxBatch(Base):
    """一次比价绑定的汇率批次。"""

    __tablename__ = "fx_batches"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    provider: Mapped[str] = mapped_column(Text)
    base_currency: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    missing: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)


class ExchangeRate(Base):
    """批次里一种货币的汇率：1 基准货币等于 ``rate`` 单位的该货币。写入后不可修改。"""

    __tablename__ = "exchange_rates"
    __table_args__ = (UniqueConstraint("batch_id", "quote_currency"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    batch_id: Mapped[str] = mapped_column(ForeignKey("fx_batches.id"), index=True)
    quote_currency: Mapped[str] = mapped_column(Text)
    rate: Mapped[Decimal] = mapped_column(Amount)
    rate_date: Mapped[date] = mapped_column(Date)
    stale: Mapped[bool] = mapped_column(Boolean, default=False)


class ComparisonVersion(Base):
    """一个任务的一个固定比价版本。写入后不可修改。"""

    __tablename__ = "comparison_versions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey("crawl_tasks.id"), index=True)
    fx_batch_id: Mapped[str | None] = mapped_column(ForeignKey("fx_batches.id"))
    mapping_version: Mapped[int]
    target_currency: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    provisional: Mapped[bool] = mapped_column(Boolean, default=False)


class ComparisonItem(Base):
    """比价版本里一条价格快照的衍生结果：归到哪个商品、折算多少、什么状态。

    ``product_id`` 为空的条目是这次比价的未匹配清单。写入后不可修改。
    """

    __tablename__ = "comparison_items"
    __table_args__ = (UniqueConstraint("version_id", "snapshot_id"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    version_id: Mapped[str] = mapped_column(ForeignKey("comparison_versions.id"), index=True)
    snapshot_id: Mapped[str] = mapped_column(ForeignKey("price_snapshots.id"))
    product_id: Mapped[str | None] = mapped_column(ForeignKey("iap_products.id"))
    converted_price: Mapped[Decimal | None] = mapped_column(Amount)
    match_method: Mapped[str | None] = mapped_column(Text)
    fx_status: Mapped[str | None] = mapped_column(Text)
    price_status: Mapped[str] = mapped_column(Text)
    notes: Mapped[list[str]] = mapped_column(JSON, default=list)
