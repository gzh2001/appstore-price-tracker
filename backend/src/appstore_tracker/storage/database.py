"""数据库连接：异步引擎与会话工厂。SQLite 的运行参数在这里统一设置。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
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

WRITING: ContextVar[bool] = ContextVar("appstore_writing", default=False)
"""当前协程是否处在 ``Database.transaction`` 里，决定事务怎么开始。"""


def sync_url(url: str) -> str:
    """把应用里的异步地址换成同步驱动的地址，迁移用同步驱动执行。"""
    if url.startswith(SQLITE_ASYNC_PREFIX):
        return SQLITE_SYNC_PREFIX + url[len(SQLITE_ASYNC_PREFIX) :]
    return url


def resolve_url(configured: str, *, cwd: Path | None = None) -> str:
    """把配置里的数据库地址变成异步引擎能用的地址。

    配置可以写文件路径，也可以写 ``sqlite:///`` 或 ``sqlite+aiosqlite:///`` 形式的地址。
    相对路径按 ``cwd`` 解析（默认是当前工作目录），返回的总是带驱动名、绝对路径的地址，
    之后工作目录变了也不受影响。
    """
    value = configured.strip()
    is_url = False
    for prefix in (SQLITE_ASYNC_PREFIX, SQLITE_SYNC_PREFIX):
        if value.startswith(prefix):
            value, is_url = value[len(prefix) :], True
            break
    if not is_url and "://" in value:
        raise ValueError(f"只支持 SQLite 的地址：{configured!r}")
    if is_url:
        if value.startswith("//"):
            # POSIX 的绝对路径（容器里常用），原样保留
            return SQLITE_ASYNC_PREFIX + value
        # 其余的总以一个斜杠开头，去掉它就是文件路径：sqlite:///data/x.db 是相对路径，
        # sqlite:///D:/x.db 是 Windows 的绝对路径
        value = value[1:]
    path = Path(value)
    if not path.is_absolute():
        path = (Path.cwd() if cwd is None else cwd) / path
    return f"{SQLITE_ASYNC_PREFIX}/{path.resolve().as_posix()}"


class Database:
    """一个数据库文件的异步引擎。

    每个连接都开启外键约束、WAL 与忙等待。只读的查询不取写锁；写事务一开始就取写锁，
    读取与写入之间不会被别的写事务插队，也不会出现两个写事务同时升级锁时互相等待。
    仓储层的每个方法用一个短事务，不在方法之间共享会话。
    """

    def __init__(self, url: str, *, busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS) -> None:
        self.url = url
        self.busy_timeout_ms = busy_timeout_ms
        self._write_lock = asyncio.Lock()
        self._engine: AsyncEngine = create_async_engine(
            url, connect_args={"timeout": busy_timeout_ms / 1000}
        )
        sync_engine = self._engine.sync_engine

        @event.listens_for(sync_engine, "connect")
        def set_pragmas(dbapi_connection: Any, _record: Any) -> None:
            # 自动提交模式：事务由下面的 BEGIN 显式开始
            dbapi_connection.isolation_level = None
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            cursor.close()

        @event.listens_for(sync_engine, "begin")
        def begin(connection: Any) -> None:
            if WRITING.get():
                connection.exec_driver_sql("BEGIN IMMEDIATE")
            else:
                connection.exec_driver_sql("BEGIN")

        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)

    @classmethod
    def from_settings(cls, settings: Settings, **options: Any) -> Database:
        return cls(resolve_url(settings.storage.database), **options)

    def session(self) -> AsyncSession:
        return self._sessions()

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[AsyncSession]:
        """一个短写事务：正常结束时提交，出错时回滚。

        进程内的写事务先排成先进先出的队列，再去取 SQLite 的写锁。SQLite 的忙等待是间隔
        越来越长的反复试探（最长 100 毫秒），事务一多，后来的人可能一直排不上。
        """
        async with self._write_lock:
            token = WRITING.set(True)
            try:
                async with self._sessions() as session:
                    async with session.begin():
                        yield session
            finally:
                WRITING.reset(token)

    async def scalar(self, sql: str, params: dict[str, Any] | None = None) -> Any:
        """直接执行一条查询取第一个值，供测试与运维检查用；参数用 ``:name`` 绑定。"""
        async with self._sessions() as session:
            return (await session.execute(text(sql), params)).scalar()

    async def execute(self, sql: str) -> None:
        async with self.transaction() as session:
            await session.execute(text(sql))

    async def dispose(self) -> None:
        await self._engine.dispose()
