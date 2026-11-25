"""数据库连接：异步引擎与会话工厂。SQLite 的运行参数在这里统一设置。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from appstore_tracker.config import Settings

DEFAULT_BUSY_TIMEOUT_MS = 5000
SQLITE_ASYNC_PREFIX = "sqlite+aiosqlite://"
SQLITE_SYNC_PREFIX = "sqlite://"


def sync_url(url: str) -> str:
    """把应用里的异步地址换成同步驱动的地址，迁移用同步驱动执行。"""
    if url.startswith(SQLITE_ASYNC_PREFIX):
        return SQLITE_SYNC_PREFIX + url[len(SQLITE_ASYNC_PREFIX) :]
    return url


class Database:
    """一个数据库文件的异步引擎。

    每个连接都开启外键约束、WAL 与忙等待；写事务一开始就取写锁，避免两个写事务
    同时升级锁时互相等待。仓储层的每个方法用一个短事务，不在方法之间共享会话。
    """

    def __init__(self, url: str, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> None:
        self.url = url
        self.busy_timeout_ms = busy_timeout_ms
        self._engine: AsyncEngine = create_async_engine(
            url, connect_args={"timeout": busy_timeout_ms / 1000}
        )
        sync_engine = self._engine.sync_engine

        @event.listens_for(sync_engine, "connect")
        def set_pragmas(dbapi_connection: Any, _record: Any) -> None:
            # 自动提交模式：事务由下面的 BEGIN IMMEDIATE 显式开始
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            cursor.close()

        @event.listens_for(sync_engine, "begin")
        def begin_immediate(connection: Any) -> None:
            connection.exec_driver_sql("BEGIN IMMEDIATE")

        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    @classmethod
    def from_settings(cls, settings: Settings, **options: Any) -> Database:
        return cls(settings.storage.database, **options)

    def session(self) -> AsyncSession:
        return self._sessions()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """一个短写事务：正常结束时提交，出错时回滚。"""
        async with self._sessions() as session:
            async with session.begin():
                yield session

    async def scalar(self, sql: str, params: dict[str, Any] | None = None) -> Any:
        """直接执行一条查询取第一个值，供测试与运维检查用；参数用 ``:name`` 绑定。"""
        async with self._sessions() as session:
            return (await session.execute(text(sql), params)).scalar()

    async def execute(self, sql: str) -> None:
        async with self.transaction() as session:
            await session.execute(text(sql))

    async def dispose(self) -> None:
        await self._engine.dispose()
