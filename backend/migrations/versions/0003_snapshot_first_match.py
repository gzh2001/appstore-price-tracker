"""价格快照允许回填一次首次匹配结论

Revision ID: 0003_snapshot_first_match
Revises: 0002_lookups
Create Date: 2026-11-25

价格快照在地区抓完时先写入，此时还没有匹配，`match_status` 是 `PENDING`。任务收尾时做一次
匹配，把结论回填上去。这个触发器把“禁止更新”放宽成“只允许这一次回填”：
状态只能从 `PENDING` 变成 `MATCHED` 或 `UNMATCHED`，其余事实字段一个都不能动。
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003_snapshot_first_match"
down_revision: str | Sequence[str] | None = "0002_lookups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FACT_COLUMNS = (
    "crawl_result_id",
    "position",
    "local_name",
    "raw_price",
    "amount",
    "currency",
    "apple_product_id",
    "parser_version",
    "collected_at",
    "repeat_count",
)


def first_match_trigger() -> str:
    unchanged = " AND ".join(f"NEW.{column} IS OLD.{column}" for column in FACT_COLUMNS)
    return (
        "CREATE TRIGGER price_snapshots_first_match_only BEFORE UPDATE ON price_snapshots "
        "WHEN NOT (OLD.match_status = 'PENDING' "
        "AND NEW.match_status IN ('MATCHED', 'UNMATCHED') "
        f"AND {unchanged}) "
        "BEGIN SELECT RAISE(ABORT, 'price_snapshots 只允许回填一次首次匹配结论'); END"
    )


def immutable_trigger() -> str:
    return (
        "CREATE TRIGGER price_snapshots_immutable BEFORE UPDATE ON price_snapshots "
        "BEGIN SELECT RAISE(ABORT, 'price_snapshots 写入后不可修改'); END"
    )


def upgrade() -> None:
    op.execute("DROP TRIGGER price_snapshots_immutable")
    op.execute(first_match_trigger())


def downgrade() -> None:
    op.execute("DROP TRIGGER price_snapshots_first_match_only")
    op.execute(immutable_trigger())
