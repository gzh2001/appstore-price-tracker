"""Alembic 迁移环境。

迁移用 Python 自带的同步 sqlite 驱动执行，与应用运行时的异步引擎指向同一个文件；
迁移在引擎启动之前完成，两者不同时运行。
"""

from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url

from appstore_tracker.models import Base

config = context.config
if config.config_file_name is not None:
    # 不要关掉应用已有的 logger：启动时的自动升级也会走到这里
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def database_url() -> str:
    """数据库地址：命令行的 `-x database=…` 优先，其次是 alembic.ini。"""
    override = context.get_x_argument(as_dictionary=True).get("database")
    return override or config.get_main_option("sqlalchemy.url")


def create_parent_directory(url: str) -> None:
    """文件库的上级目录不存在就先建好。全新检出里没有 ``data/``，SQLite 不会替我们建目录。"""
    parsed = make_url(url)
    if parsed.get_backend_name() != "sqlite":
        return
    path = parsed.database
    if path and path != ":memory:":
        Path(path).resolve().parent.mkdir(parents=True, exist_ok=True)


def run_migrations_offline() -> None:
    """只生成 SQL、不连库的模式。"""
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    section = dict(config.get_section(config.config_ini_section, {}))
    section["sqlalchemy.url"] = database_url()
    create_parent_directory(section["sqlalchemy.url"])
    connectable = engine_from_config(section, prefix="sqlalchemy.", poolclass=pool.NullPool)
    with connectable.connect() as connection:
        context.configure(
            connection=connection, target_metadata=target_metadata, render_as_batch=True
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
