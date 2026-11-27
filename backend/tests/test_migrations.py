"""数据库迁移：从空库建起、在已有数据上升级、重复启动。"""

import sqlite3
from pathlib import Path

from alembic import autogenerate
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from appstore_tracker.models import TABLE_NAMES, Base
from appstore_tracker.storage.database import sync_url
from appstore_tracker.storage.migrate import (
    ALEMBIC_INI,
    BACKEND_ROOT,
    downgrade_database,
    upgrade_database,
)
from db_factory import database_url

TRIGGERS = {
    "price_snapshots_first_match_only",
    "exchange_rates_immutable",
    "fx_batches_immutable",
    "comparison_versions_immutable",
    "comparison_items_immutable",
    "crawl_result_facts_immutable",
}


def file_for(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


def schema(tmp_path: Path, kind: str) -> set[str]:
    """库里的表、索引或触发器的名字。"""
    with sqlite3.connect(file_for(tmp_path)) as conn:
        return {
            name
            for (name,) in conn.execute(f"SELECT name FROM sqlite_master WHERE type = '{kind}'")
        }


def tables(tmp_path: Path) -> set[str]:
    return schema(tmp_path, "table")


def test_empty_database_gets_every_table(tmp_path: Path) -> None:
    upgrade_database(database_url(tmp_path))

    assert tables(tmp_path) == set(TABLE_NAMES) | {"alembic_version"}
    assert schema(tmp_path, "trigger") == TRIGGERS
    with sqlite3.connect(file_for(tmp_path)) as conn:
        for table in TABLE_NAMES:
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone() == (0,)


def test_a_missing_data_directory_is_created_on_the_way(tmp_path: Path) -> None:
    upgrade_database(database_url(tmp_path / "data"))  # 全新检出里没有 data/ 目录

    assert (tmp_path / "data" / "test.db").is_file()


def test_upgrade_on_a_database_with_existing_data(tmp_path: Path) -> None:
    url = database_url(tmp_path)
    upgrade_database(url, "0001_initial")  # 库停在旧版本
    with sqlite3.connect(file_for(tmp_path)) as conn:
        conn.execute(
            "INSERT INTO apps (app_id, updated_at) VALUES ('6475594930', '2026-11-24 12:00:00')"
        )
        conn.execute(
            "INSERT INTO crawl_tasks (id, app_id, requested_regions, target_currency, status, "
            "created_at) VALUES ('task_old', '6475594930', '[\"us\"]', 'CNY', 'SUCCEEDED', "
            "'2026-11-24 12:00:00')"
        )
        conn.commit()
    columns_before = {row[1] for row in conn.execute("PRAGMA table_info(crawl_tasks)")}

    upgrade_database(url)

    with sqlite3.connect(file_for(tmp_path)) as conn:
        columns_after = {row[1] for row in conn.execute("PRAGMA table_info(crawl_tasks)")}
        task = conn.execute(
            "SELECT app_id, status, idempotency_key, force_refresh FROM crawl_tasks "
            "WHERE id = 'task_old'"
        ).fetchone()
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()
    assert "idempotency_key" not in columns_before
    assert {"idempotency_key", "force_refresh"} <= columns_after
    assert task == ("6475594930", "SUCCEEDED", None, 0)  # 旧数据原样保留，新字段取默认值
    assert version == ("0003_snapshot_first_match",)


def test_repeated_startup_changes_nothing(tmp_path: Path) -> None:
    url = database_url(tmp_path)
    upgrade_database(url)
    before = {kind: schema(tmp_path, kind) for kind in ("table", "index", "trigger")}

    upgrade_database(url)
    upgrade_database(url)

    assert {kind: schema(tmp_path, kind) for kind in ("table", "index", "trigger")} == before


def test_downgrade_removes_everything_and_upgrade_works_again(tmp_path: Path) -> None:
    url = database_url(tmp_path)
    upgrade_database(url)

    downgrade_database(url, "base")

    assert tables(tmp_path) == {"alembic_version"}
    upgrade_database(url)
    assert tables(tmp_path) == set(TABLE_NAMES) | {"alembic_version"}


def test_models_and_migrations_agree(tmp_path: Path) -> None:
    """迁移建出来的表结构与模型完全一致，以后改表两边不会走散。"""
    upgrade_database(database_url(tmp_path))
    engine = create_engine(sync_url(database_url(tmp_path)))
    with engine.connect() as connection:
        context = MigrationContext.configure(
            connection, opts={"compare_type": True, "render_as_batch": True}
        )
        differences = autogenerate.compare_metadata(context, Base.metadata)

    assert differences == []


def test_config_files_live_where_the_docs_say() -> None:
    assert ALEMBIC_INI.parent == BACKEND_ROOT
    assert ALEMBIC_INI.is_file()
    assert (BACKEND_ROOT / "migrations" / "env.py").is_file()
    # Alembic 按系统区域编码读这个文件，中文 Windows 上是 GBK，所以必须保持纯 ASCII
    assert ALEMBIC_INI.read_bytes().isascii()


def test_command_line_tool_can_run_migrations(tmp_path: Path) -> None:
    import subprocess
    import sys

    url = sync_url(database_url(tmp_path))
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-x", f"database={url}", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert completed.returncode == 0, completed.stderr
    assert "alembic_version" in tables(tmp_path)
    assert set(TABLE_NAMES) <= tables(tmp_path)
