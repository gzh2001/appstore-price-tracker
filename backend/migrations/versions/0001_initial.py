"""建立 11 张表，并用触发器保证原始事实不可覆盖

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-25

表结构以需求文档 §8.2 为准，另补上语言策略、解析器版本、商品标识等字段（见变更设计 D2）。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

from appstore_tracker.storage.amount import Amount, UTCDateTime

# revision identifiers, used by Alembic.
revision: str = "0001_initial"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 写入后整行不可修改的表
IMMUTABLE_TABLES = (
    "price_snapshots",
    "exchange_rates",
    "fx_batches",
    "comparison_versions",
    "comparison_items",
)

# 地区的终态。进入终态之后，采集记录的事实字段不可改。
TERMINAL_STATUSES = (
    "SUCCESS",
    "PARTIAL_PARSE",
    "NO_IAP",
    "NOT_LISTED",
    "UNAVAILABLE",
    "AVAILABILITY_UNKNOWN",
    "REGION_MISMATCH",
    "RATE_LIMITED",
    "ACCESS_DENIED",
    "PARSE_ERROR",
    "NETWORK_ERROR",
    "CANCELLED",
)

CRAWL_RESULT_FACTS = (
    "task_id",
    "country_code",
    "status",
    "source_url",
    "final_url",
    "http_status",
    "fetched_at",
    "error_code",
    "availability_reason",
    "evidence_type",
    "cache_source_id",
)


def immutable_trigger(table: str) -> str:
    return (
        f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} "
        f"BEGIN SELECT RAISE(ABORT, '{table} 写入后不可修改'); END"
    )


def crawl_result_facts_trigger() -> str:
    terminals = ", ".join(f"'{status}'" for status in TERMINAL_STATUSES)
    changed = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in CRAWL_RESULT_FACTS)
    return (
        "CREATE TRIGGER crawl_result_facts_immutable BEFORE UPDATE ON crawl_results "
        f"WHEN OLD.status IN ({terminals}) AND ({changed}) "
        "BEGIN SELECT RAISE(ABORT, 'crawl_results 进入终态后事实字段不可修改'); END"
    )


def upgrade() -> None:
    """建表、索引与触发器。"""
    op.create_table(
        "apps",
        sa.Column("app_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("bundle_id", sa.Text(), nullable=True),
        sa.Column("developer", sa.Text(), nullable=True),
        sa.Column("icon_url", sa.Text(), nullable=True),
        sa.Column("updated_at", UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint("app_id", name=op.f("pk_apps")),
    )
    op.create_table(
        "storefronts",
        sa.Column("country_code", sa.Text(), nullable=False),
        sa.Column("name_zh", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("default_currency", sa.Text(), nullable=False),
        sa.Column("locale", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("verified_at", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("country_code", name=op.f("pk_storefronts")),
    )
    op.create_table(
        "crawl_tasks",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("app_id", sa.Text(), nullable=False),
        sa.Column("parent_task_id", sa.Text(), nullable=True),
        sa.Column("requested_regions", sa.JSON(), nullable=False),
        sa.Column("target_currency", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("stage", sa.Text(), nullable=True),
        sa.Column("result_status", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("started_at", UTCDateTime(), nullable=True),
        sa.Column("deadline_at", UTCDateTime(), nullable=True),
        sa.Column("finished_at", UTCDateTime(), nullable=True),
        sa.ForeignKeyConstraint(
            ["app_id"], ["apps.app_id"], name=op.f("fk_crawl_tasks_app_id_apps")
        ),
        sa.ForeignKeyConstraint(
            ["parent_task_id"],
            ["crawl_tasks.id"],
            name=op.f("fk_crawl_tasks_parent_task_id_crawl_tasks"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_tasks")),
    )
    op.create_table(
        "crawl_results",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("country_code", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("final_url", sa.Text(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("fetched_at", UTCDateTime(), nullable=True),
        sa.Column("cache_source_id", sa.Text(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("availability_reason", sa.Text(), nullable=True),
        sa.Column("evidence_type", sa.Text(), nullable=True),
        sa.Column("retryable", sa.Boolean(), nullable=False),
        sa.Column("next_retry_at", UTCDateTime(), nullable=True),
        sa.Column("cache_expires_at", UTCDateTime(), nullable=True),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("parser_version", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["cache_source_id"],
            ["crawl_results.id"],
            name=op.f("fk_crawl_results_cache_source_id_crawl_results"),
        ),
        sa.ForeignKeyConstraint(
            ["country_code"],
            ["storefronts.country_code"],
            name=op.f("fk_crawl_results_country_code_storefronts"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["crawl_tasks.id"], name=op.f("fk_crawl_results_task_id_crawl_tasks")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_crawl_results")),
        sa.UniqueConstraint(
            "task_id", "country_code", name=op.f("uq_crawl_results_task_id_country_code")
        ),
    )
    with op.batch_alter_table("crawl_results", schema=None) as batch_op:
        batch_op.create_index(
            "ix_crawl_results_country_status_fetched", ["country_code", "status", "fetched_at"]
        )
        batch_op.create_index(batch_op.f("ix_crawl_results_task_id"), ["task_id"])

    op.create_table(
        "iap_products",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("app_id", sa.Text(), nullable=False),
        sa.Column("product_key", sa.Text(), nullable=False),
        sa.Column("apple_product_id", sa.Text(), nullable=True),
        sa.Column("canonical_name", sa.Text(), nullable=False),
        sa.Column("product_type", sa.Text(), nullable=True),
        sa.Column("subscription_period", sa.Text(), nullable=True),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["app_id"], ["apps.app_id"], name=op.f("fk_iap_products_app_id_apps")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_iap_products")),
        sa.UniqueConstraint(
            "app_id", "product_key", name=op.f("uq_iap_products_app_id_product_key")
        ),
    )
    with op.batch_alter_table("iap_products", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_iap_products_app_id"), ["app_id"])
        # 有稳定商品 ID 时才唯一：两个都没有 ID 的商品不受限制
        batch_op.create_index(
            "uq_iap_products_apple_product_id",
            ["app_id", "apple_product_id"],
            unique=True,
            sqlite_where=sa.text("apple_product_id IS NOT NULL"),
        )

    op.create_table(
        "product_aliases",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("product_id", sa.Text(), nullable=False),
        sa.Column("app_id", sa.Text(), nullable=False),
        sa.Column("group_key", sa.Text(), nullable=False),
        sa.Column("country_code", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("mapping_version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["app_id"], ["apps.app_id"], name=op.f("fk_product_aliases_app_id_apps")
        ),
        sa.ForeignKeyConstraint(
            ["country_code"],
            ["storefronts.country_code"],
            name=op.f("fk_product_aliases_country_code_storefronts"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["iap_products.id"],
            name=op.f("fk_product_aliases_product_id_iap_products"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_product_aliases")),
        # 一个条目在一个应用里只能属于一个分组
        sa.UniqueConstraint(
            "app_id",
            "country_code",
            "alias",
            name=op.f("uq_product_aliases_app_id_country_code_alias"),
        ),
    )
    with op.batch_alter_table("product_aliases", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_product_aliases_product_id"), ["product_id"])

    op.create_table(
        "price_snapshots",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("crawl_result_id", sa.Text(), nullable=False),
        sa.Column("product_id", sa.Text(), nullable=True),
        sa.Column("apple_product_id", sa.Text(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("local_name", sa.Text(), nullable=False),
        sa.Column("raw_price", sa.Text(), nullable=False),
        sa.Column("amount", Amount(), nullable=True),
        sa.Column("currency", sa.Text(), nullable=True),
        sa.Column("repeat_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("match_status", sa.Text(), nullable=False),
        sa.Column("parse_status", sa.Text(), nullable=False),
        sa.Column("unmatched_reason", sa.Text(), nullable=True),
        sa.Column("parser_version", sa.Text(), nullable=False),
        sa.Column("collected_at", UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["crawl_result_id"],
            ["crawl_results.id"],
            name=op.f("fk_price_snapshots_crawl_result_id_crawl_results"),
        ),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["iap_products.id"],
            name=op.f("fk_price_snapshots_product_id_iap_products"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_price_snapshots")),
    )
    with op.batch_alter_table("price_snapshots", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_price_snapshots_crawl_result_id"), ["crawl_result_id"])

    op.create_table(
        "fx_batches",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("base_currency", sa.Text(), nullable=False),
        sa.Column("fetched_at", UTCDateTime(), nullable=False),
        sa.Column("stale", sa.Boolean(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("missing", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fx_batches")),
    )
    op.create_table(
        "exchange_rates",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("batch_id", sa.Text(), nullable=False),
        sa.Column("quote_currency", sa.Text(), nullable=False),
        sa.Column("rate", Amount(), nullable=False),
        sa.Column("rate_date", sa.Date(), nullable=False),
        sa.Column("stale", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"], ["fx_batches.id"], name=op.f("fk_exchange_rates_batch_id_fx_batches")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_exchange_rates")),
        sa.UniqueConstraint(
            "batch_id", "quote_currency", name=op.f("uq_exchange_rates_batch_id_quote_currency")
        ),
    )
    with op.batch_alter_table("exchange_rates", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_exchange_rates_batch_id"), ["batch_id"])

    op.create_table(
        "comparison_versions",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("task_id", sa.Text(), nullable=False),
        sa.Column("fx_batch_id", sa.Text(), nullable=True),
        sa.Column("mapping_version", sa.Integer(), nullable=False),
        sa.Column("target_currency", sa.Text(), nullable=False),
        sa.Column("created_at", UTCDateTime(), nullable=False),
        sa.Column("provisional", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["fx_batch_id"],
            ["fx_batches.id"],
            name=op.f("fk_comparison_versions_fx_batch_id_fx_batches"),
        ),
        sa.ForeignKeyConstraint(
            ["task_id"], ["crawl_tasks.id"], name=op.f("fk_comparison_versions_task_id_crawl_tasks")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comparison_versions")),
    )
    with op.batch_alter_table("comparison_versions", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_comparison_versions_task_id"), ["task_id"])

    op.create_table(
        "comparison_items",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("version_id", sa.Text(), nullable=False),
        sa.Column("snapshot_id", sa.Text(), nullable=False),
        sa.Column("product_id", sa.Text(), nullable=True),
        sa.Column("converted_price", Amount(), nullable=True),
        sa.Column("match_method", sa.Text(), nullable=True),
        sa.Column("fx_status", sa.Text(), nullable=True),
        sa.Column("price_status", sa.Text(), nullable=False),
        sa.Column("notes", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["product_id"],
            ["iap_products.id"],
            name=op.f("fk_comparison_items_product_id_iap_products"),
        ),
        sa.ForeignKeyConstraint(
            ["snapshot_id"],
            ["price_snapshots.id"],
            name=op.f("fk_comparison_items_snapshot_id_price_snapshots"),
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["comparison_versions.id"],
            name=op.f("fk_comparison_items_version_id_comparison_versions"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_comparison_items")),
        sa.UniqueConstraint(
            "version_id", "snapshot_id", name=op.f("uq_comparison_items_version_id_snapshot_id")
        ),
    )
    with op.batch_alter_table("comparison_items", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_comparison_items_version_id"), ["version_id"])

    for table in IMMUTABLE_TABLES:
        op.execute(immutable_trigger(table))
    op.execute(crawl_result_facts_trigger())


def downgrade() -> None:
    """删掉触发器与全部表。"""
    op.execute("DROP TRIGGER crawl_result_facts_immutable")
    for table in IMMUTABLE_TABLES:
        op.execute(f"DROP TRIGGER {table}_immutable")
    for table in (
        "comparison_items",
        "comparison_versions",
        "exchange_rates",
        "fx_batches",
        "price_snapshots",
        "product_aliases",
        "iap_products",
        "crawl_results",
        "crawl_tasks",
        "storefronts",
        "apps",
    ):
        op.drop_table(table)
