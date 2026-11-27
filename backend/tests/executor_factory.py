"""测试用的任务执行器脚手架：临时库、虚拟时钟、模拟的 Apple 传输层。"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import httpx

from appstore_tracker.app_identity import parse_app_input
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.crawler.fetch import FetchLimits, build_client
from appstore_tracker.crawler.limiter import AppleGate, RealTime, TimeSource, VirtualTime
from appstore_tracker.exchange import ExchangeService, Quote
from appstore_tracker.models import CrawlResult, CrawlTask
from appstore_tracker.service.executor import TaskExecutor
from appstore_tracker.storage.repositories import Repositories
from db_factory import APP, NOW, TODAY, catalog, make_database
from page_factory import FIXTURES, fixture


class Exchange:
    """假的汇率提供方：任何货币的汇率都是 ``rate``，即 1 目标货币等于 ``rate`` 本地货币。"""

    name = "fake"
    currencies = ("CNY", "EUR", "GBP", "JPY", "USD")

    def __init__(self, rate: Decimal = Decimal(10)) -> None:
        self.rate = rate
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.error: Exception | None = None
        self.omit: tuple[str, ...] = ()  # 这些货币不返回，相当于没有汇率
        self.ages: dict[str, int] = {}  # 这些货币的汇率日期比今天早多少天
        self.currency_error: Exception | None = None  # 列出货币时抛出
        self.currency_calls = 0

    async def list_currencies(self) -> list[str]:
        self.currency_calls += 1
        if self.currency_error is not None:
            raise self.currency_error
        return list(self.currencies)

    async def fetch_rates(self, base: str, quotes: list[str]) -> list[Quote]:
        self.calls.append((base, tuple(quotes)))
        if self.error is not None:
            raise self.error
        return [
            Quote(code, self.rate, TODAY - timedelta(days=self.ages.get(code, 0)))
            for code in quotes
            if code not in self.omit
        ]


Response = httpx.Response | Exception | asyncio.Event
"""脚本里的一项：一个响应、一个要抛出的异常，或者一个“等到它触发才响应”的事件。"""


class Apple:
    """模拟的 Apple：按（应用, 地区）给出响应，记录每一次请求、启动时刻与在途数量。"""

    def __init__(self, clock: TimeSource, hold: float = 0.0) -> None:
        self.clock = clock
        self.hold = hold
        self.pages: dict[tuple[str, str], str] = {}
        self.scripts: dict[tuple[str, str], list[Response]] = {}
        self.gates: dict[tuple[str, str], asyncio.Event] = {}
        self.lookups: dict[tuple[str, str], int | Exception] = {(APP, "us"): 1, (APP, "cn"): 0}
        self.requests: list[httpx.Request] = []
        self.starts: dict[tuple[str, str], list[float]] = {}
        self.lookup_calls: list[tuple[str, str]] = []
        self.in_flight = 0
        self.peak = 0

    def serve(self, app_id: str, regions: list[str] | str, page: str = "juno_{region}") -> None:
        """让若干地区返回某个样例页面。``page`` 里的 ``{region}`` 会替换成地区代码。"""
        for region in regions:
            self.pages[(app_id, region)] = page.format(region=region)

    def respond(self, app_id: str, region: str, *responses: Response) -> None:
        """让一个地区依次给出脚本里的各项，用完后回到默认行为。

        放一个 ``asyncio.Event`` 进去，表示这一次请求要等到它触发才响应。
        """
        self.scripts.setdefault((app_id, region), []).extend(responses)

    def block(self, app_id: str, region: str) -> asyncio.Event:
        """扣住一个地区的响应，直到返回的事件被触发。"""
        event = asyncio.Event()
        self.gates[(app_id, region)] = event
        return event

    def count(self, app_id: str, region: str) -> int:
        return len(self.starts.get((app_id, region), []))

    def total(self) -> int:
        return len(self.requests)

    def _default(self, key: tuple[str, str]) -> httpx.Response:
        if key in self.pages:
            return httpx.Response(200, text=self._html(self.pages[key]))
        app_id, region = key
        if app_id == APP and (FIXTURES / f"juno_{region}.html").is_file():
            return httpx.Response(200, text=fixture(f"juno_{region}"))
        return httpx.Response(404, text=fixture("juno_404_shell"))

    @staticmethod
    def _html(page: str) -> str:
        return fixture(page) if (FIXTURES / f"{page}.html").is_file() else page

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "itunes.apple.com":
            key = (request.url.params["id"], request.url.params["country"])
            self.lookup_calls.append(key)
            answer = self.lookups.get(key, 0)
            if isinstance(answer, Exception):
                raise answer
            return httpx.Response(200, json={"resultCount": answer, "results": []})
        ref = parse_app_input(str(request.url))
        key = (ref.app_id, ref.country_code)
        self.requests.append(request)
        self.starts.setdefault(key, []).append(self.clock.now())
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            gate = self.gates.get(key)
            if gate is not None:
                await gate.wait()
            if self.hold:  # 模拟 Apple 的响应需要一点真实时间
                await asyncio.sleep(self.hold)
            script = self.scripts.get(key)
            response = script.pop(0) if script else None
            if isinstance(response, asyncio.Event):
                await response.wait()
                response = None
            if response is None:
                response = self._default(key)
            if isinstance(response, Exception):
                raise response
            return response
        finally:
            self.in_flight -= 1


class Harness:
    """一个执行器加上它需要的一切。时间用虚拟时钟，墙上时间随时钟一起走。"""

    def __init__(
        self,
        tmp_path: Path,
        *,
        settings: CrawlerSettings | None = None,
        rate: Decimal = Decimal(10),
        real: bool = False,
        hold: float = 0.0,
    ) -> None:
        # 默认用虚拟时钟，时间 instantly 推进；``real`` 为真时用真实时钟，配合 ``hold`` 观察并发
        self.time: TimeSource = RealTime() if real else VirtualTime()
        self.settings = settings or CrawlerSettings()
        self.db = make_database(tmp_path)
        self.repo = Repositories(self.db)
        self.apple = Apple(self.time, hold)
        self.gate = AppleGate(
            global_concurrency=self.settings.global_concurrency,
            per_task_concurrency=self.settings.per_task_concurrency,
            requests_per_second=self.settings.requests_per_second,
            time=self.time,
        )
        self.limits = FetchLimits.from_settings(self.settings)
        self.client = build_client(
            self.gate, self.limits, transport=httpx.MockTransport(self.apple.handler)
        )
        self.provider = Exchange(rate)
        self.exchange = ExchangeService(self.provider, clock=self.wall)
        self.executor = TaskExecutor(
            self.repo,
            catalog(),
            self.settings,
            self.exchange,
            client=self.client,
            gate=self.gate,
            time=self.time,
            wall_clock=self.wall,
            jitter=lambda: 0.5,  # 抖动取中间值，退避时间可以精确断言
        )
        self.started: list[str] = []
        self.concurrent_tasks = 0
        self.peak_tasks = 0
        original = self.executor._execute

        async def spy(task_id: str) -> None:
            self.started.append(task_id)
            self.concurrent_tasks += 1
            self.peak_tasks = max(self.peak_tasks, self.concurrent_tasks)
            try:
                await original(task_id)
            finally:
                self.concurrent_tasks -= 1

        self.executor._execute = spy  # type: ignore[method-assign]

    def wall(self):
        return NOW + timedelta(seconds=self.time.now())

    async def submit(self, regions: list[str], *, app: str = APP, **options) -> CrawlTask:
        options.setdefault("target_currency", "CNY")
        return await self.executor.submit(app, regions, **options)

    async def results(self, task_id: str) -> dict[str, CrawlResult]:
        rows = await self.repo.results.list_for_task(task_id)
        return {row.country_code: row for row in rows}

    async def close(self) -> None:
        await self.executor.close()
        await self.client.aclose()
        await self.db.dispose()


def scenario(tmp_path: Path, body: Callable[[Harness], Awaitable[None]], **options) -> None:
    """建好脚手架、同步地区清单、跑一段异步场景，最后收拾干净。"""

    async def wrapped() -> None:
        harness = Harness(tmp_path, **options)
        await harness.repo.storefronts.sync(catalog())
        try:
            await body(harness)
        finally:
            await harness.close()

    asyncio.run(wrapped())


async def wait_for(
    condition: Callable[[], Awaitable[bool]] | Callable[[], bool], timeout: float = 2.0
) -> None:
    """用真实时间轮询，直到条件成立。用于等待被扣住的请求真正发出去，或者等数据库里的状态。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout

    async def met() -> bool:
        value = condition()
        return await value if inspect.isawaitable(value) else bool(value)

    while not await met():
        if loop.time() > deadline:
            raise AssertionError("等待的条件没有在限定时间内成立")
        await asyncio.sleep(0.001)


async def wait_until(condition: Callable[[], bool], timeout: float = 2.0) -> None:
    await wait_for(condition, timeout)
