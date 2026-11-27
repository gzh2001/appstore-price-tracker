"""接口测试的脚手架：在进程内直接调用 ASGI 应用，Apple 与汇率提供方都是模拟的。

时钟默认是虚拟的，任务在后台调度里一瞬间跑完；要观察运行中的状态（进度、取消）就用
``Apple.block`` 扣住某个地区的响应。
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

from appstore_tracker.api.app import create_app
from appstore_tracker.api.runtime import Runtime
from appstore_tracker.config import CrawlerSettings, Settings
from appstore_tracker.crawler.limiter import RealTime, TimeSource, VirtualTime
from db_factory import APP, catalog, make_database, wall_clock
from executor_factory import Apple, Exchange

REPO_ROOT = Path(__file__).resolve().parents[2]
STOREFRONTS = str(REPO_ROOT / "config" / "storefronts.yaml")
BASE = "/api/v1"
UNFINISHED = ("QUEUED", "RUNNING")


class ApiHarness:
    """一个运行时、一个 HTTP 应用和一个指向它的客户端。"""

    def __init__(
        self,
        tmp_path: Path,
        *,
        crawler: CrawlerSettings | None = None,
        real: bool = False,
        target_currency: str = "CNY",
        hold: float = 0.0,
    ) -> None:
        self.time: TimeSource = RealTime() if real else VirtualTime()
        self.settings = Settings(
            storefronts_path=STOREFRONTS,
            crawler=crawler or CrawlerSettings(),
            exchange={"target_currency": target_currency},
        )
        self.apple = Apple(self.time, hold)
        self.provider = Exchange()
        self.runtime = Runtime.build(
            self.settings,
            database=make_database(tmp_path),
            catalog=catalog(),
            time=self.time,
            apple_transport=httpx.MockTransport(self.apple.handler),
            provider=self.provider,
            wall_clock=wall_clock(),
        )
        self.app = create_app(self.runtime)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver"
        )

    @property
    def repo(self):
        return self.runtime.repo

    @property
    def executor(self):
        return self.runtime.executor

    async def prepare(self) -> None:
        """同步地区清单。真实服务里这是启动顺序的一步，这里不启动调度也要有它。"""
        await self.repo.storefronts.sync(self.runtime.catalog)

    async def start(self) -> None:
        """启动后台调度（库已经迁移好了）。已经在跑就什么都不做。"""
        if not self.runtime.ready:
            await self.runtime.start(migrate=False)

    async def close(self) -> None:
        await self.client.aclose()
        await self.runtime.stop()

    async def get(self, url: str, **options) -> httpx.Response:
        return await self.client.get(url, **options)

    async def post(self, url: str, json=None, **options) -> httpx.Response:
        return await self.client.post(url, json=json, **options)

    async def put(self, url: str, json=None, **options) -> httpx.Response:
        return await self.client.put(url, json=json, **options)

    async def create(
        self,
        regions: list[str] | None = None,
        *,
        app: str = APP,
        mode: str = "selected",
        currency: str | None = None,
        **body,
    ) -> httpx.Response:
        """创建任务的便捷方法：返回 ``202`` 的响应。"""
        payload = {
            "app": app,
            "region_mode": mode,
            "regions": regions or [],
            "target_currency": currency or self.settings.exchange.target_currency,
            **body,
        }
        return await self.post(f"{BASE}/tasks", json=payload)

    async def wait_until_finished(self, task_id: str, timeout: float = 5.0) -> dict:
        """等后台调度把任务跑到结束，返回任务的最终详情。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            detail = (await self.get(f"{BASE}/tasks/{task_id}")).json()
            if detail["status"] not in UNFINISHED:
                return detail
            if loop.time() > deadline:
                raise AssertionError(f"任务 {task_id} 没有在限定时间内结束")
            await asyncio.sleep(0.001)

    async def wait_for(
        self, condition: Callable[[], Awaitable[bool]], timeout: float = 5.0
    ) -> None:
        """等一个异步条件成立。"""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while not await condition():
            if loop.time() > deadline:
                raise AssertionError("等待的条件没有在限定时间内成立")
            await asyncio.sleep(0.001)

    async def scan(self, regions: list[str], **options) -> str:
        """创建任务并等它结束，返回任务标识。"""
        response = await self.create(regions, **options)
        assert response.status_code == 202, response.text
        task_id = response.json()["task_id"]
        await self.wait_until_finished(task_id)
        return task_id


def api_scenario(tmp_path: Path, body: Callable[[ApiHarness], Awaitable[None]], **options) -> None:
    """建好脚手架、跑一段异步场景，最后收拾干净。"""

    async def wrapped() -> None:
        harness = ApiHarness(tmp_path, **options)
        try:
            await harness.prepare()
            await body(harness)
        finally:
            await harness.close()

    asyncio.run(wrapped())
