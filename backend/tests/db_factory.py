"""测试用的数据库工厂：在临时目录里建一个迁移好的 SQLite 库，并准备基础数据。"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from time import perf_counter

from appstore_tracker.models import CrawlResult, CrawlTask
from appstore_tracker.storage.database import Database
from appstore_tracker.storage.migrate import upgrade_database
from appstore_tracker.storage.repositories import Repositories
from appstore_tracker.storefronts import StorefrontCatalog

APP = "6475594930"
NOW = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
TODAY = date(2026, 11, 24)
PARSER_VERSION = "1"
URL = "https://apps.apple.com/{}/app/id" + APP
REPO_ROOT = Path(__file__).resolve().parents[2]


def catalog() -> StorefrontCatalog:
    return StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")


def wall_clock() -> Callable[[], datetime]:
    """锚定在 ``NOW`` 的墙上时钟：从 ``NOW`` 起随真实时间流动。

    汇率新旧按“获取日期减汇率日期”算，假提供方的汇率日期又都相对 ``TODAY``，所以获取时间不能取
    真实的今天；时间戳还要互不相同（任务列表按创建时间倒序），所以也不能停住不动。
    """
    started = perf_counter()
    return lambda: NOW + timedelta(seconds=perf_counter() - started)


def database_url(tmp_path: Path, name: str = "test.db") -> str:
    return f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"


def make_database(tmp_path: Path, *, target: str | None = "head", **options: object) -> Database:
    """建库并迁移到 ``target``；``target`` 为 ``None`` 时保持空库。"""
    url = database_url(tmp_path)
    if target is not None:
        upgrade_database(url, target)
    return Database(url, **options)  # type: ignore[arg-type]


def go(tmp_path: Path, scenario: Callable[[Database], Awaitable[None]], **options: object) -> None:
    """建库、跑一段异步场景、最后关闭引擎。``scenario`` 接收 ``Database``。"""
    db = make_database(tmp_path, **options)

    async def wrapped() -> None:
        try:
            await scenario(db)
        finally:
            await db.dispose()

    asyncio.run(wrapped())


async def seed(repo: Repositories) -> tuple[CrawlTask, CrawlResult]:
    """同步地区清单、登记应用、建一个任务和一条美区的成功采集记录。"""
    await repo.storefronts.sync(catalog())
    await repo.apps.upsert(APP, name="Juno: New Origins")
    task = await repo.tasks.create(APP, requested_regions=["us", "jp"], target_currency="CNY")
    result = await repo.results.add(
        task.id,
        "us",
        status="SUCCESS",
        source_url=URL.format("us"),
        fetched_at=NOW,
        parser_version=PARSER_VERSION,
    )
    return task, result
