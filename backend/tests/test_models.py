"""数据表模型：表的数量、约束与外键是否与需求文档 §8 一致。"""

from sqlalchemy import UniqueConstraint

from appstore_tracker.models import TABLE_NAMES, Base
from appstore_tracker.storage import Amount, UTCDateTime

DOCUMENTED_TABLES = {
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
}


def index(table: str, name: str):
    return next(i for i in Base.metadata.tables[table].indexes if i.name == name)


def test_eleven_tables_as_documented() -> None:
    assert len(TABLE_NAMES) == 11
    assert set(TABLE_NAMES) == DOCUMENTED_TABLES
    assert set(Base.metadata.tables) == DOCUMENTED_TABLES


def test_every_constraint_has_a_name() -> None:
    for table in Base.metadata.tables.values():
        for constraint in table.constraints:
            assert constraint.name, f"{table.name} 上有没命名的约束"


def test_unique_constraints() -> None:
    unique = {
        (table.name, tuple(column.name for column in constraint.columns))
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }

    assert unique == {
        ("crawl_results", ("task_id", "country_code")),
        ("exchange_rates", ("batch_id", "quote_currency")),
        ("iap_products", ("app_id", "product_key")),
        ("product_aliases", ("app_id", "country_code", "alias")),
        ("comparison_items", ("version_id", "snapshot_id")),
    }


def test_apple_product_id_is_unique_only_when_present() -> None:
    unique = index("iap_products", "uq_iap_products_apple_product_id")

    assert unique.unique is True
    assert [column.name for column in unique.columns] == ["app_id", "apple_product_id"]
    where = unique.dialect_options["sqlite"].get("where")
    assert where is not None and "apple_product_id IS NOT NULL" in str(where)


def test_idempotency_key_is_unique() -> None:
    unique = index("crawl_tasks", "uq_crawl_tasks_idempotency_key")

    assert unique.unique is True
    assert [column.name for column in unique.columns] == ["idempotency_key"]


def test_foreign_keys_point_at_real_columns() -> None:
    tables = Base.metadata.tables
    foreign_keys = [
        (table.name, fk.parent.name, fk.column.table.name, fk.column.name)
        for table in tables.values()
        for fk in table.foreign_keys
    ]

    assert len(foreign_keys) == 17
    for table_name, column, target_table, target_column in foreign_keys:
        assert column in tables[table_name].c
        assert target_column in tables[target_table].c


def test_money_and_time_columns_use_the_shared_types() -> None:
    typed = {
        (table.name, column.name): type(column.type).__name__
        for table in Base.metadata.tables.values()
        for column in table.columns
        if isinstance(column.type, Amount | UTCDateTime)
    }

    assert typed == {
        ("price_snapshots", "amount"): "Amount",
        ("exchange_rates", "rate"): "Amount",
        ("comparison_items", "converted_price"): "Amount",
        ("apps", "updated_at"): "UTCDateTime",
        ("iap_products", "created_at"): "UTCDateTime",
        ("crawl_tasks", "created_at"): "UTCDateTime",
        ("crawl_tasks", "started_at"): "UTCDateTime",
        ("crawl_tasks", "deadline_at"): "UTCDateTime",
        ("crawl_tasks", "finished_at"): "UTCDateTime",
        ("crawl_results", "fetched_at"): "UTCDateTime",
        ("crawl_results", "next_retry_at"): "UTCDateTime",
        ("crawl_results", "cache_expires_at"): "UTCDateTime",
        ("price_snapshots", "collected_at"): "UTCDateTime",
        ("fx_batches", "fetched_at"): "UTCDateTime",
        ("comparison_versions", "created_at"): "UTCDateTime",
    }
