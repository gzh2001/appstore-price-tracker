"""应用运行时：把配置、数据库、地区清单、汇率服务与任务执行器装配起来，并管好启动与关闭。

进程里只有一个运行时，也就只有一个执行器——在途上限与启动速率靠进程内的闸门保证，
多开一个执行进程就绕开了它们。命令行通过 HTTP 提交任务，不另开运行时。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

import httpx

from appstore_tracker.config import Settings
from appstore_tracker.crawler.fetch import FetchLimits, build_client
from appstore_tracker.crawler.limiter import AppleGate, RealTime, TimeSource
from appstore_tracker.exchange import (
    ExchangeProvider,
    ExchangeService,
    FrankfurterProvider,
    utc_now,
)
from appstore_tracker.service.executor import TaskExecutor
from appstore_tracker.storage.database import Database
from appstore_tracker.storage.migrate import upgrade_database
from appstore_tracker.storage.repositories import Repositories
from appstore_tracker.storefronts import StorefrontCatalog

logger = logging.getLogger(__name__)


@dataclass
class Runtime:
    """一个进程里共用的全部运行对象。"""

    settings: Settings
    database: Database
    repo: Repositories
    catalog: StorefrontCatalog
    exchange: ExchangeService
    gate: AppleGate
    executor: TaskExecutor
    apple: httpx.AsyncClient
    rates_client: httpx.AsyncClient
    time: TimeSource
    retry_delay: float = 1.0
    """后台调度出错后隔多久再试。"""
    recovered: int = field(default=0, init=False)
    _background: asyncio.Task | None = field(default=None, init=False)

    @classmethod
    def build(
        cls,
        settings: Settings,
        *,
        database: Database | None = None,
        catalog: StorefrontCatalog | None = None,
        time: TimeSource | None = None,
        wall_clock=None,
        apple_transport: httpx.AsyncBaseTransport | None = None,
        rates_transport: httpx.AsyncBaseTransport | None = None,
        provider: ExchangeProvider | None = None,
    ) -> Runtime:
        """按配置装配。各个可替换的部分都是关键字参数，测试据此注入模拟的传输层与时钟。"""
        exchange_settings = settings.exchange
        database = database if database is not None else Database.from_settings(settings)
        catalog = (
            catalog
            if catalog is not None
            else StorefrontCatalog.load(Path(settings.storefronts_path))
        )
        clock: TimeSource = time if time is not None else RealTime()
        gate = AppleGate(
            global_concurrency=settings.crawler.global_concurrency,
            per_task_concurrency=settings.crawler.per_task_concurrency,
            requests_per_second=settings.crawler.requests_per_second,
            time=clock,
        )
        limits = FetchLimits.from_settings(settings.crawler)
        apple = build_client(gate, limits, transport=apple_transport)
        rates_client = httpx.AsyncClient(
            timeout=exchange_settings.timeout_seconds, transport=rates_transport
        )
        exchange = ExchangeService(
            provider
            if provider is not None
            else FrankfurterProvider(rates_client, exchange_settings.base_url),
            cache_ttl=timedelta(seconds=exchange_settings.cache_ttl_seconds),
            stale_after=timedelta(days=exchange_settings.stale_after_days),
            max_age=timedelta(days=exchange_settings.max_rate_age_days),
            max_concurrency=exchange_settings.max_concurrency,
            clock=wall_clock or utc_now,  # 与执行器共用墙上时钟：汇率新旧与采集时间是同一个口径
        )
        repo = Repositories(database)
        executor = TaskExecutor(
            repo,
            catalog,
            settings.crawler,
            exchange,
            client=apple,
            gate=gate,
            time=clock,
            limits=limits,
            wall_clock=wall_clock or utc_now,
        )
        return cls(
            settings=settings,
            database=database,
            repo=repo,
            catalog=catalog,
            exchange=exchange,
            gate=gate,
            executor=executor,
            apple=apple,
            rates_client=rates_client,
            time=clock,
        )

    @property
    def ready(self) -> bool:
        """迁移完成、遗留任务处理完、后台调度在跑。"""
        return self._background is not None and not self._background.done()

    async def start(self, *, migrate: bool = True) -> int:
        """启动：迁移、同步地区清单、处理遗留的未完成任务、启动后台调度。返回处理的任务数。"""
        if migrate:
            upgrade_database(self.database.url)
        await self.repo.storefronts.sync(self.catalog)
        self.recovered = await self.executor.recover()
        self._background = asyncio.create_task(self._schedule(), name="task-scheduler")
        logger.info("服务就绪，处理了 %s 个遗留的未完成任务", self.recovered)
        return self.recovered

    async def stop(self) -> None:
        """关闭：先停后台调度与在途的任务，再关连接与数据库。"""
        if self._background is not None:
            self._background.cancel()
            await asyncio.gather(self._background, return_exceptions=True)
            self._background = None
        await self.executor.close()
        await self.apple.aclose()
        await self.rates_client.aclose()
        await self.database.dispose()

    async def _schedule(self) -> None:
        """后台调度：有任务就推进，没有就等新任务入队或某个任务结束。不轮询数据库。"""
        while True:
            try:
                await self.executor.run()
                await self.executor.wait_for_work()
            except asyncio.CancelledError:
                raise
            except Exception:
                # 调度自身出错不能让服务失去调度能力；记下来，隔一会儿再试
                logger.exception("后台调度出错，%s 秒后重试", self.retry_delay)
                await asyncio.sleep(self.retry_delay)
