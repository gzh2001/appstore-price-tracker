"""数据库迁移的入口：应用启动时把库升级到最新版本。

Alembic 的配置与脚本在 ``backend/alembic.ini`` 与 ``backend/migrations/``，
用 Python 自带的同步 sqlite 驱动执行，要在异步引擎启动之前调用。
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from appstore_tracker.storage.database import sync_url

BACKEND_ROOT = Path(__file__).resolve().parents[3]
ALEMBIC_INI = BACKEND_ROOT / "alembic.ini"


def _config(database: str) -> Config:
    if not ALEMBIC_INI.is_file():
        raise FileNotFoundError(f"找不到 Alembic 配置：{ALEMBIC_INI}")
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", sync_url(database))
    return config


def upgrade_database(database: str, target: str = "head") -> None:
    """把 ``database``（配置里的 ``storage.database``）升级到 ``target``，默认最新版本。

    已是最新版本时什么都不做。
    """
    command.upgrade(_config(database), target)


def downgrade_database(database: str, target: str) -> None:
    """把库降级到 ``target``。只用于开发和测试，会丢掉降级范围内的数据。"""
    command.downgrade(_config(database), target)
