"""闸门：所有对 Apple 的请求在发出前都要经过这里。

闸门管三件事：全局与任务级的在途上限、请求启动速率、上游限流后的全局冷却。
等待队列、退避和解析不经过闸门，所以不占在途许可。时间源可注入，测试不等待真实时间。

这些上限都是系统初始值，不是 Apple 官方配额。
"""

from __future__ import annotations

import asyncio
import heapq
import itertools
import random
import time
from collections import Counter, deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Protocol

DEFAULT_GLOBAL_CONCURRENCY = 5
DEFAULT_PER_TASK_CONCURRENCY = 3
DEFAULT_REQUESTS_PER_SECOND = 2.0
DEFAULT_RETRY_BACKOFF_SECONDS = 2.0
DEFAULT_RETRY_MAX_DELAY_SECONDS = 120.0
JITTER_SPREAD = 0.2
"""指数退避的随机抖动幅度：等待时间在 ±20% 之间随机。"""


class TimeSource(Protocol):
    """闸门用的时钟：单调秒数与可替换的休眠。"""

    def now(self) -> float: ...

    async def sleep(self, delay: float) -> None: ...


class RealTime:
    def now(self) -> float:
        return time.monotonic()

    async def sleep(self, delay: float) -> None:
        await asyncio.sleep(delay)


class VirtualTime:
    """测试用的时间源：离散事件式的虚拟时钟，不真正等待。

    休眠的协程登记一个唤醒时刻；等事件循环里所有不依赖虚拟时间的协程都跑到阻塞处之后，
    时钟才一次拨到最早的唤醒时刻。并发的休眠因此互不干扰，就像真正同时等待一样。
    只适合没有真实 I/O 的测试。
    """

    def __init__(self) -> None:
        self.clock = 0.0
        self.sleeps: list[float] = []
        self._waiters: list[tuple[float, int, asyncio.Future[None]]] = []
        self._serial = itertools.count()
        self._drain_scheduled = False

    def now(self) -> float:
        return self.clock

    async def sleep(self, delay: float) -> None:
        delay = max(delay, 0.0)
        self.sleeps.append(delay)
        if delay == 0:
            await asyncio.sleep(0)
            return
        loop = asyncio.get_running_loop()
        waiter: asyncio.Future[None] = loop.create_future()
        heapq.heappush(self._waiters, (self.clock + delay, next(self._serial), waiter))
        if not self._drain_scheduled:
            self._drain_scheduled = True
            # 连续两轮 call_later(0)：下一轮先跑完所有已经就绪的协程，再推进时钟
            loop.call_later(0, self._drain)
        await waiter

    def _drain(self) -> None:
        if self._waiters:
            asyncio.get_running_loop().call_later(0, self._advance)
        else:
            self._drain_scheduled = False

    def _advance(self) -> None:
        if not self._waiters:
            self._drain_scheduled = False
            return
        target, _, waiter = heapq.heappop(self._waiters)
        self.clock = max(self.clock, target)
        waiter.set_result(None)
        if self._waiters:
            asyncio.get_running_loop().call_later(0, self._advance)
        else:
            self._drain_scheduled = False


def parse_retry_after(value: str | None, *, now: datetime | None = None) -> float | None:
    """把 `Retry-After`（秒数或 HTTP 日期）换算成还要等多少秒；无法识别时返回 ``None``。"""
    if not value:
        return None
    text = value.strip()
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    try:
        target = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if target.tzinfo is None:
        target = target.replace(tzinfo=UTC)
    return max(0.0, (target - (now or datetime.now(UTC))).total_seconds())


def backoff_delay(
    attempt: int,
    *,
    base: float = DEFAULT_RETRY_BACKOFF_SECONDS,
    cap: float = DEFAULT_RETRY_MAX_DELAY_SECONDS,
    jitter: Callable[[], float] = random.random,
) -> float:
    """没有 `Retry-After` 时的等待秒数：指数增长，单次不超过 ``cap``，带随机抖动。"""
    plain = min(cap, base * 2 ** (attempt - 1))
    return plain * (1 - JITTER_SPREAD + 2 * JITTER_SPREAD * jitter())


class AppleGate:
    """对 Apple 请求的闸门。

    取用顺序是在途许可 → 速率许可：先拿到任务级与全局级的许可，再等到上一次请求真正启动
    之后满一个间隔才返回。相邻两次启动因此至少间隔一个间隔，开头也不会集中突发；前一次
    被系统延迟发出时，后一次会跟着顺延，不会挤到一起。
    """

    def __init__(
        self,
        *,
        global_concurrency: int = DEFAULT_GLOBAL_CONCURRENCY,
        per_task_concurrency: int = DEFAULT_PER_TASK_CONCURRENCY,
        requests_per_second: float = DEFAULT_REQUESTS_PER_SECOND,
        time: TimeSource | None = None,
    ) -> None:
        self.global_concurrency = global_concurrency
        self.per_task_concurrency = per_task_concurrency
        self.interval = 1 / requests_per_second
        self._time: TimeSource = time or RealTime()
        self._global = asyncio.Semaphore(global_concurrency)
        self._per_task: dict[str, asyncio.Semaphore] = {}
        self._rate_lock = asyncio.Lock()
        self._last_started = float("-inf")  # 上一次请求真正启动的时刻
        self._cooldown_until = float("-inf")
        self._task_in_flight: Counter[str] = Counter()
        self._holders: Counter[str] = Counter()  # 正在取用或在途的次数
        self._forgotten: set[str] = set()  # 已经结束、等着清理的任务
        self._start_times: deque[float] = deque()
        self.started = 0
        self.retries = 0

    @asynccontextmanager
    async def request(self, task_id: str, *, retry: bool = False) -> AsyncIterator[None]:
        """取得许可后发出一次请求；离开代码块时一定释放，出错也一样。"""
        await self.acquire(task_id, retry=retry)
        try:
            yield
        finally:
            self.release(task_id)

    async def acquire(self, task_id: str, *, retry: bool = False) -> None:
        task_slot = self._task_semaphore(task_id)
        self._holders[task_id] += 1  # 取用期间与在途期间，这个任务的信号量不会被清理
        try:
            while True:
                # 冷却期间不启动新请求；在途请求不经过这里，可以照常结束
                while (remaining := self.cooldown_remaining()) > 0:
                    await self._time.sleep(remaining)
                if await self._admit(task_slot):
                    break
        except BaseException:
            self._release_holder(task_id)
            raise
        self._task_in_flight[task_id] += 1
        self._start_times.append(self._time.now())
        self.started += 1
        if retry:
            self.retries += 1

    async def _admit(self, task_slot: asyncio.Semaphore) -> bool:
        """取到两级许可，等到可以启动的时刻。等待期间上游进入冷却时放开许可，返回 False。"""
        await task_slot.acquire()
        try:
            await self._global.acquire()
            try:
                # 速率许可一次只放行一个：后来的人排着队，等这一次启动了才开始算自己的间隔
                async with self._rate_lock:
                    wait = max(self._last_started + self.interval - self._time.now(), 0.0)
                    if wait > 0:
                        await self._time.sleep(wait)
                    if self.cooldown_remaining() > 0:
                        # 等启动时刻的这段时间里上游开始冷却：放开许可，回到队列重新排队
                        self._global.release()
                        task_slot.release()
                        return False
                    self._last_started = self._time.now()
            except BaseException:
                self._global.release()
                raise
        except BaseException:
            task_slot.release()
            raise
        return True

    def release(self, task_id: str) -> None:
        if self._task_in_flight[task_id] <= 0:
            return
        self._task_in_flight[task_id] -= 1
        self._per_task[task_id].release()
        self._global.release()
        self._release_holder(task_id)

    def _release_holder(self, task_id: str) -> None:
        """一次取用结束。任务已经结束、并且这是它最后一次取用时，清理它的信号量。"""
        self._holders[task_id] -= 1
        if task_id in self._forgotten and self._holders[task_id] == 0:
            self._drop(task_id)

    def cool_down(self, seconds: float) -> None:
        """上游返回 429 后的全局冷却。服务端要求的等待不被单次退避上限截断。"""
        self._cooldown_until = max(self._cooldown_until, self._time.now() + max(seconds, 0.0))

    def request_rate(self, window: float = 60.0) -> float:
        """最近 ``window`` 秒内的请求启动速率（次/秒）。"""
        cutoff = self._time.now() - window
        while self._start_times and self._start_times[0] < cutoff:
            self._start_times.popleft()
        return len(self._start_times) / window

    def cooldown_remaining(self) -> float:
        return max(0.0, self._cooldown_until - self._time.now())

    @property
    def in_flight(self) -> int:
        return sum(self._task_in_flight.values())

    def in_flight_for(self, task_id: str) -> int:
        return self._task_in_flight[task_id]

    def forget_task(self, task_id: str) -> None:
        """任务结束后调用：清理它的信号量。还有请求在途或正在取用时，等它们结束再清理。"""
        self._forgotten.add(task_id)
        if self._holders[task_id] == 0:
            self._drop(task_id)

    def _drop(self, task_id: str) -> None:
        self._forgotten.discard(task_id)
        self._per_task.pop(task_id, None)
        self._task_in_flight.pop(task_id, None)

    def _task_semaphore(self, task_id: str) -> asyncio.Semaphore:
        if task_id not in self._per_task:
            self._per_task[task_id] = asyncio.Semaphore(self.per_task_concurrency)
        return self._per_task[task_id]
