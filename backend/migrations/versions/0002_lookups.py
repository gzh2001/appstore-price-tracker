"""给任务补上幂等键与强制刷新标记，并建立查询索引

Revision ID: 0002_lookups
Revises: 0001_initial
Create Date: 2026-11-25

需求文档 §7.1 要求任务提交幂等，但 §8.2 的 `crawl_tasks` 没有对应字段，这里补上。
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002_lookups"
down_revision: str | Sequence[str] | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LOOKUP_INDEXES = (
    ("crawl_tasks", "ix_crawl_tasks_status_created", ["status", "created_at"]),
    ("crawl_tasks", "ix_crawl_tasks_app_created", ["app_id", "created_at"]),
    (
        "crawl_results",
        "ix_crawl_results_country_cache_expires",
        ["country_code", "cache_expires_at"],
    ),
    ("price_snapshots", "ix_price_snapshots_product_collected", ["product_id", "collected_at"]),
    ("price_snapshots", "ix_price_snapshots_currency_collected", ["currency", "collected_at"]),
)


def upgrade() -> None:
    op.add_column("crawl_tasks", sa.Column("idempotency_key", sa.Text(), nullable=True))
    op.add_column(
        "crawl_tasks", sa.Column("force_refresh", sa.Boolean(), nullable=False, server_default="0")
    )
    # SQLite 里多个 NULL 不算重复：不带幂等键的任务互不影响
    op.create_index(
        "uq_crawl_tasks_idempotency_key", "crawl_tasks", ["idempotency_key"], unique=True
    )
    for table, name, columns in LOOKUP_INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for table, name, _ in LOOKUP_INDEXES:
        op.drop_index(name, table_name=table)
    op.drop_index("uq_crawl_tasks_idempotency_key", table_name="crawl_tasks")
    with op.batch_alter_table("crawl_tasks", schema=None) as batch_op:
        batch_op.drop_column("force_refresh")
        batch_op.drop_column("idempotency_key")
