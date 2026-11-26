"""任务执行器：接收查询任务，按预算抓取各地区页面，判定可用性，落库并给出比价结果。

单个进程、一个事件循环。所有对 Apple 的请求都经过 ``crawler.limiter.AppleGate``；
队列、退避、冷却与解析不占在途许可。时钟与休眠可注入，测试不触网也不等待真实时间。
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from appstore_tracker.app_identity import build_storefront_url
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.crawler.availability import RegionOutcome, classify, resolve_not_found
from appstore_tracker.crawler.fetch import FetchLimits, fetch_storefront, lookup_count
from appstore_tracker.crawler.limiter import AppleGate, RealTime, TimeSource, backoff_delay
from appstore_tracker.domain import (
    REGION_IN_PROGRESS_STATUSES,
    REGION_TERMINAL_STATUSES,
    PriceParseStatus,
    PriceStatus,
    RegionStatus,
)
from appstore_tracker.exchange import ExchangeService, RateBatch
from appstore_tracker.matching import LocalItem, MatchResult, match_items, normalize_name
from appstore_tracker.models import CrawlResult, CrawlTask
from appstore_tracker.parser import PARSER_VERSION
from appstore_tracker.pricing import Price, parse_price
from appstore_tracker.service.comparison import ProductComparison, RegionSnapshot, compare_app
from appstore_tracker.storage.repositories import Repositories, SnapshotData, origin_id
from appstore_tracker.storage.repositories.base import new_id, utcnow
from appstore_tracker.storage.repositories.history import ItemData
from appstore_tracker.storefronts import (
    DisabledStorefrontError,
    StorefrontCatalog,
    UnknownStorefrontError,
)

logger = logging.getLogger(__name__)

LANGUAGE_POLICY = "en"
"""请求默认带的语言参数，也是缓存键的一部分。"""

NO_COMPARABLE_PRICES = "NO_COMPARABLE_PRICES"
DEADLINE_CODE = "TASK_DEADLINE_EXCEEDED"
CANCELLED_CODE = "TASK_CANCELLED"
RESTART_CODE = "SERVICE_RESTART"
RATE_LIMIT_CODE = "HTTP_429"

QUEUE_FULL = "QUEUE_FULL"
REGION_LIMIT_EXCEEDED = "REGION_LIMIT_EXCEEDED"
REGION_CAPACITY_EXCEEDED = "REGION_CAPACITY_EXCEEDED"

IN_PROGRESS_VALUES = [status.value for status in REGION_IN_PROGRESS_STATUSES]


class TaskStatus(StrEnum):
    """查询任务的状态（需求文档 §5.8）。"""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


class TaskStage(StrEnum):
    """任务运行中的阶段。"""

    FETCHING = "FETCHING"
    MATCHING = "MATCHING"
    CONVERTING = "CONVERTING"


DETERMINABLE_STATUSES = frozenset(
    {
        RegionStatus.SUCCESS,
        RegionStatus.PARTIAL_PARSE,
        RegionStatus.NO_IAP,
        RegionStatus.NOT_LISTED,
        RegionStatus.UNAVAILABLE,
    }
)
"""可判定的地区结果：业务上有结论，不代表抓取成功。"""

PAGE_STATUSES = frozenset({RegionStatus.SUCCESS, RegionStatus.PARTIAL_PARSE})
CACHED_STATUSES = PAGE_STATUSES | {RegionStatus.NO_IAP, RegionStatus.NOT_LISTED}
NO_PRICE_STATUSES = frozenset({RegionStatus.UNAVAILABLE, RegionStatus.NO_IAP})
RETRYABLE_TASK_REGIONS = (
    REGION_TERMINAL_STATUSES - DETERMINABLE_STATUSES - {RegionStatus.ACCESS_DENIED}
)
"""“重试失败地区”会带上的地区：出错、可用性不明、被取消的都算，已确认不可用与 403 不算。"""

_FlightKey = tuple[str, str, str]
T = TypeVar("T")


class CapacityError(Exception):
    """提交被容量上限拒绝。``code`` 对应需求文档 §7.3 的错误码。"""

    def __init__(self, code: str, message: str, *, retry_after: int | None = None) -> None:
        self.code = code
        self.message = message
        self.retry_after = retry_after
        super().__init__(message)


@dataclass(frozen=True)
class FetchVerdict:
    """一个地区全部尝试之后的结论。"""

    outcome: RegionOutcome
    attempts: int
    fetched_at: datetime


@dataclass(frozen=True)
class _Shared:
    """一次合并的抓取交出来的东西。

    ``verdict`` 为 ``None`` 表示用的是缓存。``source`` 非空时是可以直接引用的采集记录。
    """

    verdict: FetchVerdict | None
    source: CrawlResult | None
    negative: bool = False


@dataclass
class _Member:
    """一个任务对某次合并抓取的等待。它的作业被取消之后就不再参与。"""

    run: _TaskRun
    result: CrawlResult
    active: bool = True


@dataclass
class _Flight:
    """一次进行中的合并抓取，以及还在等它的任务。"""

    key: _FlightKey
    done: asyncio.Future[Any]
    members: list[_Member] = field(default_factory=list)
    worker: asyncio.Task | None = None
    abandoned: bool = False
    rate_limited: bool = False

    @property
    def waiting(self) -> list[_Member]:
        return [member for member in self.members if member.active]

    def leader(self) -> _Member | None:
        """还在等的任务里最早的一个：请求用它的名义发出，结果也存进它的地区记录。"""
        return next((member for member in self.members if member.active), None)

    @property
    def deadline(self) -> float:
        """还在等的任务里最晚的截止时刻：只要有一个任务等得起，重试就继续。"""
        return max((member.run.deadline for member in self.waiting), default=0.0)


class SingleFlight:
    """把相同的并发抓取合并成一次对外请求。

    合并的单位是 ``producer`` 那一段（对外抓取、判定与落库）。它在独立的协程里运行：
    某个订阅者被取消只是不再等它，最后一个订阅者离开时才取消这次抓取。
    """

    def __init__(self) -> None:
        self._flights: dict[_FlightKey, _Flight] = {}

    async def run(
        self, key: _FlightKey, member: _Member, producer: Callable[[_Flight], Awaitable[T]]
    ) -> tuple[T, bool]:
        """让 ``member`` 加入 ``key`` 对应的抓取。返回（结果, 是否加入了别人发起的抓取）。"""
        flight = self._flights.get(key)
        if flight is not None and flight.abandoned:
            flight = None  # 上一次抓取正在收场，不能加入
        owner = flight is None
        if flight is None:
            flight = _Flight(key, asyncio.get_running_loop().create_future())
            self._flights[key] = flight
            flight.worker = asyncio.create_task(self._work(key, flight, producer))
        flight.members.append(member)
        try:
            result = await asyncio.shield(flight.done)
        finally:
            member.active = False
            flight.members.remove(member)
            if not flight.members and not flight.done.done():
                # 最后一个等待的人走了，这次抓取没有意义了
                flight.abandoned = True
                flight.worker.cancel()  # type: ignore[union-attr]
        return result, not owner

    async def _work(
        self, key: _FlightKey, flight: _Flight, producer: Callable[[_Flight], Awaitable[T]]
    ) -> None:
        try:
            result = await producer(flight)
        except asyncio.CancelledError:
            self._forget(key, flight)
            raise
        except BaseException as exc:
            self._forget(key, flight)
            if flight.members and not flight.done.done():
                flight.done.set_exception(exc)
            elif not flight.done.done():
                flight.done.cancel()  # 已经没人等了，别留下没人取的异常
            return
        self._forget(key, flight)
        if not flight.done.done():
            flight.done.set_result(result)

    def _forget(self, key: _FlightKey, flight: _Flight) -> None:
        if self._flights.get(key) is flight:
            del self._flights[key]

    @property
    def active(self) -> int:
        return len(self._flights)


@dataclass
class _TaskRun:
    """一个运行中的任务在内存里的状态。"""

    task: CrawlTask
    deadline: float
    results: dict[str, CrawlResult]
    cancelled: bool = False
    deadline_hit: bool = False
    other_region_ok: bool = False
    not_found: dict[str, tuple[RegionOutcome, datetime]] = field(default_factory=dict)
    rate_limited: set[str] = field(default_factory=set)
    reference_lookup: int | None = None
    reference_checked: bool = False
    jobs: dict[str, asyncio.Task] = field(default_factory=dict)


class TaskExecutor:
    """查询任务的执行器。服务启动时建一个，整个进程共用。"""

    def __init__(
        self,
        repositories: Repositories,
        catalog: StorefrontCatalog,
        settings: CrawlerSettings,
        exchange: ExchangeService,
        *,
        client: Any,
        gate: AppleGate,
        time: TimeSource | None = None,
        limits: FetchLimits | None = None,
        wall_clock: Callable[[], datetime] = utcnow,
        jitter: Callable[[], float] = random.random,
        lookup: Callable[..., Awaitable[int | None]] = lookup_count,
    ) -> None:
        self._repo = repositories
        self._catalog = catalog
        self._settings = settings
        self._exchange = exchange
        self._client = client
        self._gate = gate
        self._time: TimeSource = time or RealTime()
        self._limits = limits or FetchLimits.from_settings(settings)
        self._wall = wall_clock
        self._jitter = jitter
        self._lookup = lookup
        self._queue: deque[str] = deque()
        self._running: dict[str, asyncio.Task] = {}
        self._active: dict[str, _TaskRun] = {}
        self._wakeup = asyncio.Event()
        self._flight = SingleFlight()
        self._responded: set[_FlightKey] = set()
        self.cache_hits = 0
        self.cache_misses = 0
        self.shared_fetches = 0

    # ---- 提交与调度 ----

    async def submit(
        self,
        app_id: str,
        regions: Sequence[str],
        *,
        target_currency: str,
        force_refresh: bool = False,
        idempotency_key: str | None = None,
        parent_task_id: str | None = None,
    ) -> CrawlTask:
        """提交一个查询任务，立即返回。容量不够时抛出 ``CapacityError``，不创建任务。"""
        wanted = sorted({code.strip().lower() for code in regions if code.strip()})
        if not wanted:
            raise ValueError("至少要选择一个地区")
        for code in wanted:
            try:
                self._catalog.get(code)
            except (UnknownStorefrontError, DisabledStorefrontError) as exc:
                raise ValueError(f"未知或未启用的地区：{code}") from exc
        if len(wanted) > self._settings.max_regions_per_task:
            raise CapacityError(
                REGION_LIMIT_EXCEEDED,
                f"单个任务最多 {self._settings.max_regions_per_task} 个地区，"
                f"这次是 {len(wanted)} 个",
            )
        await self._repo.apps.upsert(app_id)
        task = CrawlTask(
            id=new_id("task"),
            app_id=app_id,
            parent_task_id=parent_task_id,
            requested_regions=wanted,
            target_currency=target_currency,
            status=TaskStatus.QUEUED.value,
            idempotency_key=idempotency_key,
            force_refresh=force_refresh,
            created_at=self._wall(),
        )
        try:
            await self._admit(task, wanted)
        except IntegrityError:
            # 同一个幂等键已经建过任务：返回已有的那个，不新建
            if idempotency_key is None:
                raise
            existing = await self._repo.tasks.find_by_idempotency_key(idempotency_key)
            if existing is None:
                raise
            return existing
        self._queue.append(task.id)
        self._wakeup.set()
        return task

    async def _admit(self, task: CrawlTask, regions: Sequence[str]) -> None:
        """容量校验与写入在同一个写事务里完成：SQLite 的写事务一开始就取写锁。"""
        async with self._repo.database.transaction() as session:
            queued = await session.scalar(
                select(func.count())
                .select_from(CrawlTask)
                .where(CrawlTask.status == TaskStatus.QUEUED.value)
            )
            if (queued or 0) >= self._settings.max_queued_tasks:
                raise CapacityError(
                    QUEUE_FULL, f"等待中的任务已有 {queued} 个，队列已满", retry_after=5
                )
            pending = await session.scalar(
                select(func.count())
                .select_from(CrawlResult)
                .where(CrawlResult.status.in_(IN_PROGRESS_VALUES))
            )
            if (pending or 0) + len(regions) > self._settings.max_pending_regions:
                raise CapacityError(
                    REGION_CAPACITY_EXCEEDED,
                    f"待处理地区已有 {pending} 个，再加 {len(regions)} 个会超过上限",
                    retry_after=5,
                )
            session.add(task)
            await session.flush()
            session.add_all(
                CrawlResult(
                    id=new_id("crawl"),
                    task_id=task.id,
                    country_code=code,
                    status=RegionStatus.PENDING.value,
                )
                for code in regions
            )
            await session.flush()

    async def run(self) -> None:
        """推进调度，直到没有排队或运行中的任务为止。服务里由后台循环反复调用。"""
        self._wakeup.clear()
        while self._queue or self._running:
            while self._queue and len(self._running) < self._settings.max_active_tasks:
                task_id = self._queue.popleft()
                self._running[task_id] = asyncio.create_task(self._execute(task_id))
            self._wakeup.clear()
            if self._running:
                await self._wakeup.wait()

    async def wait_for_work(self) -> None:
        """等到有新任务入队或某个任务结束。"""
        await self._wakeup.wait()

    async def cancel(self, task_id: str) -> CrawlTask | None:
        """协作式取消：停止新的请求，结束在途请求与退避等待，保留已经完成地区的结果。"""
        previous = await self._repo.tasks.transition(
            task_id,
            TaskStatus.CANCELLED.value,
            expected=(TaskStatus.QUEUED.value, TaskStatus.RUNNING.value),
            stage=None,
            finished_at=self._wall(),
        )
        if previous is None:
            return await self._repo.tasks.get(task_id)  # 不存在，或者已经结束
        if previous == TaskStatus.QUEUED.value:
            # 还没有协程替它收尾：它的地区记录由这里标成取消
            try:
                self._queue.remove(task_id)
            except ValueError:
                pass
            for result in await self._repo.results.list_for_task(task_id):
                if RegionStatus(result.status) in REGION_IN_PROGRESS_STATUSES:
                    await self._repo.results.update(
                        result.id, status=RegionStatus.CANCELLED.value, error_code=CANCELLED_CODE
                    )
        run = self._active.get(task_id)
        if run is not None:
            run.cancelled = True
            await self._stop_jobs(run, set(run.jobs))
        return await self._repo.tasks.get(task_id)

    async def retry(self, task_id: str) -> CrawlTask | None:
        """为出错的地区创建一个关联原任务的新任务；没有可重试的地区时返回 ``None``。"""
        results = await self._repo.results.list_for_task(task_id)
        failed = [
            r.country_code for r in results if RegionStatus(r.status) in RETRYABLE_TASK_REGIONS
        ]
        return await self._resubmit(task_id, failed, force_refresh=False)

    async def recheck(self, task_id: str) -> CrawlTask | None:
        """为已确认不可用的地区创建一个强制刷新的新任务。"""
        results = await self._repo.results.list_for_task(task_id)
        unavailable = [
            r.country_code for r in results if r.status == RegionStatus.UNAVAILABLE.value
        ]
        return await self._resubmit(task_id, unavailable, force_refresh=True)

    async def _resubmit(
        self, task_id: str, regions: Sequence[str], *, force_refresh: bool
    ) -> CrawlTask | None:
        if not regions:
            return None
        task = await self._repo.tasks.get(task_id)
        if task is None:
            return None
        return await self.submit(
            task.app_id,
            regions,
            target_currency=task.target_currency,
            force_refresh=force_refresh,
            parent_task_id=task.id,
        )

    async def recover(self) -> int:
        """服务启动时调用：把遗留的未完成任务标记为中断。返回处理的任务数。"""
        recovered = 0
        unfinished = (TaskStatus.QUEUED.value, TaskStatus.RUNNING.value)
        for status in unfinished:
            for task in await self._repo.tasks.list(status=status, limit=1_000_000):
                changed = await self._repo.tasks.transition(
                    task.id,
                    TaskStatus.INTERRUPTED.value,
                    expected=unfinished,
                    finished_at=self._wall(),
                )
                if changed is None:
                    continue
                for result in await self._repo.results.list_for_task(task.id):
                    if RegionStatus(result.status) in REGION_IN_PROGRESS_STATUSES:
                        await self._repo.results.update(
                            result.id, status=RegionStatus.CANCELLED.value, error_code=RESTART_CODE
                        )
                recovered += 1
        return recovered

    async def progress(self, task_id: str) -> dict[str, int]:
        """四类互斥的计数，之和等于请求地区数。"""
        counts = {"pending": 0, "fetching": 0, "retry_wait": 0, "completed": 0}
        for result in await self._repo.results.list_for_task(task_id):
            status = RegionStatus(result.status)
            if status is RegionStatus.PENDING:
                counts["pending"] += 1
            elif status is RegionStatus.FETCHING:
                counts["fetching"] += 1
            elif status is RegionStatus.RETRY_WAIT:
                counts["retry_wait"] += 1
            else:
                counts["completed"] += 1
        return counts

    def metrics(self) -> dict[str, float | int]:
        return {
            "running_tasks": len(self._running),
            "queued_tasks": len(self._queue),
            "apple_in_flight": self._gate.in_flight,
            "requests_started": self._gate.started,
            "request_rate": self._gate.request_rate(),
            "retries": self._gate.retries,
            "cooldown_remaining": self._gate.cooldown_remaining(),
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "shared_fetches": self.shared_fetches,
        }

    async def close(self) -> None:
        for job in list(self._running.values()):
            job.cancel()
        await asyncio.gather(*self._running.values(), return_exceptions=True)
        self._running.clear()

    # ---- 一个任务的生命周期 ----

    async def _execute(self, task_id: str) -> None:
        run: _TaskRun | None = None
        try:
            task = await self._repo.tasks.get(task_id)
            if task is None or task.status != TaskStatus.QUEUED.value:
                return
            started = self._wall()
            budget = timedelta(seconds=self._settings.task_timeout_seconds)
            results = await self._repo.results.list_for_task(task_id)
            run = _TaskRun(
                task=task,
                deadline=self._time.now() + self._settings.task_timeout_seconds,
                results={r.country_code: r for r in results},
            )
            # 先登记再改状态：取消要么看到这份登记，要么看到任务还在排队
            self._active[task_id] = run
            running = await self._repo.tasks.transition(
                task_id,
                TaskStatus.RUNNING.value,
                expected=(TaskStatus.QUEUED.value,),
                stage=TaskStage.FETCHING.value,
                started_at=started,
                deadline_at=started + budget,
            )
            if not running:
                return  # 在登记与改状态之间被取消了
            try:
                await self._fetch_regions(run)
                await self._resolve_not_found(run)
                await self._finalize(run)
            except Exception:
                # 执行器自己的错误不能让任务永远停在运行中
                logger.exception("任务 %s 执行出错", task_id)
                await self._repo.tasks.transition(
                    task_id,
                    TaskStatus.FAILED.value,
                    expected=(TaskStatus.RUNNING.value,),
                    stage=None,
                    finished_at=self._wall(),
                )
        finally:
            if run is not None and run.jobs:
                await self._stop_jobs(run, set(run.jobs))
            self._running.pop(task_id, None)
            self._active.pop(task_id, None)
            self._gate.forget_task(task_id)
            self._wakeup.set()

    async def _fetch_regions(self, run: _TaskRun) -> None:
        limit = asyncio.Semaphore(self._settings.per_task_concurrency)

        async def job(region: str) -> None:
            async with limit:
                if run.cancelled:
                    return
                await self._region_job(run, region)

        run.jobs = {region: asyncio.create_task(job(region)) for region in sorted(run.results)}
        pending = set(run.jobs.values())
        while pending:
            remaining = max(run.deadline - self._time.now(), 0.0)
            waiting = len(pending)
            _, pending = await asyncio.wait(pending, timeout=remaining)
            if not pending:
                return
            # 等满了剩余预算却没有作业结束，就是到了截止时刻。虚拟时钟不会自己往前走，
            # 只能靠这一次真实的等待看出来
            expired = len(pending) == waiting or self._time.now() >= run.deadline
            if run.cancelled or expired:
                # 还在等响应的作业停下；只剩落库的作业不打断，等它写完
                run.deadline_hit = run.deadline_hit or expired
                await self._stop_jobs(run, {r for r, job in run.jobs.items() if job in pending})
                await asyncio.gather(*pending, return_exceptions=True)
                return

    async def _stop_jobs(self, run: _TaskRun, regions: set[str]) -> None:
        """取消这些地区里还在等响应的作业，并等它们结束。

        已经拿到响应、只剩落库的作业不打断：它们不会再发出请求，抓到的结果照样保留。
        """
        jobs = [
            job
            for region, job in run.jobs.items()
            if region in regions
            and (run.task.app_id, region, LANGUAGE_POLICY) not in self._responded
        ]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)

    async def _region_job(self, run: _TaskRun, region: str) -> None:
        result = run.results[region]
        try:
            await self._repo.results.update(result.id, status=RegionStatus.FETCHING.value)
            await self._process(run, region, result)
        except asyncio.CancelledError:
            await self._abandon(run, region)
            raise
        except Exception as exc:
            # 单个地区的意外错误不该拖垮整个任务
            logger.exception("任务 %s 的地区 %s 处理出错", run.task.id, region)
            await self._repo.results.update(
                result.id,
                status=RegionStatus.NETWORK_ERROR.value,
                error_code=f"EXECUTOR_{type(exc).__name__}",
            )

    async def _abandon(self, run: _TaskRun, region: str) -> None:
        if run.cancelled:
            status, code = RegionStatus.CANCELLED, CANCELLED_CODE
        elif region in run.rate_limited:
            status, code = RegionStatus.RATE_LIMITED, RATE_LIMIT_CODE
        else:
            status, code = RegionStatus.NETWORK_ERROR, DEADLINE_CODE
        try:
            await self._repo.results.update(
                run.results[region].id, status=status.value, error_code=code, next_retry_at=None
            )
        except IntegrityError:
            pass  # 已经是终态，事实字段不可改

    async def _process(self, run: _TaskRun, region: str, result: CrawlResult) -> None:
        key = (run.task.app_id, region, LANGUAGE_POLICY)
        while True:
            outcome, shared = await self._flight.run(
                key, _Member(run, result), lambda flight: self._produce(flight, region)
            )
            if outcome.verdict is not None or not run.task.force_refresh:
                break
            # 加入的那一次其实命中了缓存，不是进行中的抓取：强制刷新的自己再抓一次

        if outcome.verdict is None:
            # 用的是缓存：引用它，不制造新的历史价格点
            await self._reuse(run, region, result, outcome.source, negative=outcome.negative)
            self.cache_hits += 1
            return
        if shared:
            self.shared_fetches += 1
        else:
            self.cache_misses += 1
        source = outcome.source
        if source is not None and source.id != result.id:
            # 这次抓取已经存进了主导任务的地区记录：引用它
            await self._reuse(run, region, result, source, negative=False)
            return
        await self._settle(run, region, result, outcome.verdict, stored=source is not None)

    async def _produce(self, flight: _Flight, region: str) -> _Shared:
        """一次合并的抓取：查缓存、抓取，再把可以复用的结果存进主导任务的地区记录。

        合并的单位包含落库。后到的人在它结束之前加入，就一定能等到结果；在它结束之后到来，
        这里一开始再查一次缓存就能命中，不会重复抓取。
        """
        app_id = flight.key[0]
        leader = flight.leader()
        if leader is None or not leader.run.task.force_refresh:
            negative = await self._repo.results.find_unavailable(app_id, region, now=self._wall())
            if negative is not None:
                return _Shared(None, negative, negative=True)
            cached = await self._repo.results.find_cached(
                app_id,
                region,
                language=LANGUAGE_POLICY,
                parser_version=PARSER_VERSION,
                not_before=self._wall() - timedelta(seconds=self._settings.cache_ttl_seconds),
            )
            if cached is not None:
                return _Shared(None, cached, negative=False)

        verdict = await self._fetch_with_retries(flight, region)
        if verdict.outcome.status not in CACHED_STATUSES:
            return _Shared(verdict, None, negative=False)
        host = flight.leader()
        if host is None:
            return _Shared(verdict, None, negative=False)  # 等的人都已经离开，结果没人要
        self._responded.add(flight.key)
        try:
            await self._store(
                host.run,
                region,
                verdict.outcome,
                attempts=verdict.attempts,
                fetched_at=verdict.fetched_at,
            )
            return _Shared(verdict, await self._repo.results.get(host.result.id), negative=False)
        finally:
            self._responded.discard(flight.key)

    async def _fetch_with_retries(self, flight: _Flight, region: str) -> FetchVerdict:
        """抓取并判定一个地区；可重试的错误按退避等待后再试，等待期间不占在途许可。"""
        app_id = flight.key[0]
        url = build_storefront_url(app_id, region, LANGUAGE_POLICY)
        attempt = 0
        while True:
            leader = flight.leader()
            if leader is None or self._time.now() >= flight.deadline:
                return self._expired(flight, region, url)
            attempt += 1
            outcome = await fetch_storefront(
                self._client,
                self._gate,
                leader.run.task.id,
                app_id,
                region,
                language=LANGUAGE_POLICY,
                limits=self._limits,
                retry=attempt > 1,
            )
            fetched_at = self._wall()
            judged = classify(outcome, url, now=fetched_at)
            if not judged.retryable or attempt > self._settings.max_retries:
                return FetchVerdict(judged, attempt, fetched_at)
            wait = judged.retry_after
            if judged.status is RegionStatus.RATE_LIMITED:
                # 服务端给了等待时间就尊重它；没给就按指数退避。两种都是全局冷却
                if wait is None:
                    wait = self._backoff(attempt)
                self._gate.cool_down(wait)
                flight.rate_limited = True
                wait = self._gate.cooldown_remaining()
            else:
                wait = self._backoff(attempt)
            await self._note_retry(
                flight, region, attempt=attempt, wait=wait, judged=judged, fetched_at=fetched_at
            )
            if self._time.now() + wait >= flight.deadline:
                # 等不起这么久：超过任务的剩余预算，保留限流或出错的结论
                return FetchVerdict(judged, attempt, fetched_at)
            await self._time.sleep(wait)

    def _backoff(self, attempt: int) -> float:
        return backoff_delay(
            attempt,
            base=self._settings.retry_backoff_seconds,
            cap=self._settings.retry_max_delay_seconds,
            jitter=self._jitter,
        )

    async def _note_retry(
        self,
        flight: _Flight,
        region: str,
        *,
        attempt: int,
        wait: float,
        judged: RegionOutcome,
        fetched_at: datetime,
    ) -> None:
        """把还在等的任务的这个地区记成“等待重试”。"""
        for member in flight.waiting:
            if flight.rate_limited:
                member.run.rate_limited.add(region)
            await self._repo.results.update(
                member.result.id,
                status=RegionStatus.RETRY_WAIT.value,
                attempts=attempt,
                next_retry_at=fetched_at + timedelta(seconds=wait),
                http_status=judged.http_status,
                error_code=judged.error_code,
            )

    def _expired(self, flight: _Flight, region: str, url: str) -> FetchVerdict:
        if flight.rate_limited:
            outcome = RegionOutcome(
                RegionStatus.RATE_LIMITED, source_url=url, error_code=RATE_LIMIT_CODE
            )
        else:
            outcome = RegionOutcome(
                RegionStatus.NETWORK_ERROR, source_url=url, error_code=DEADLINE_CODE
            )
        return FetchVerdict(outcome, 0, self._wall())

    async def _settle(
        self,
        run: _TaskRun,
        region: str,
        result: CrawlResult,
        verdict: FetchVerdict,
        *,
        stored: bool = False,
    ) -> None:
        """把一个地区的最终结论写进它自己的采集记录。"""
        if stored:
            return  # 这次抓取已经存进了本任务的采集记录
        outcome = verdict.outcome
        if outcome.pending:
            # 404 或 410 先挂起，等同任务的其他地区结束再找佐证
            run.not_found[region] = (outcome, verdict.fetched_at)
            await self._repo.results.update(
                result.id,
                http_status=outcome.http_status,
                source_url=outcome.source_url,
                final_url=outcome.final_url,
                fetched_at=verdict.fetched_at,
                language=LANGUAGE_POLICY,
                parser_version=PARSER_VERSION,
                attempts=verdict.attempts,
            )
            return
        await self._store(
            run, region, outcome, attempts=verdict.attempts, fetched_at=verdict.fetched_at
        )

    async def _resolve_not_found(self, run: _TaskRun) -> None:
        """任务的其他地区都结束后，再给 404 或 410 的地区找佐证。"""
        for region, (judged, fetched_at) in run.not_found.items():
            lookup: tuple[int | None, int | None] | None = None
            if not run.cancelled and not self._out_of_time(run) and not run.other_region_ok:
                target = await self._lookup_within(run, region)
                if target == 0:
                    if not run.reference_checked:
                        reference = await self._reference_region(run.task.app_id, region)
                        run.reference_lookup = (
                            await self._lookup_within(run, reference) if reference else None
                        )
                        run.reference_checked = True  # 参照地区每个任务只查一次
                    lookup = (target, run.reference_lookup)
            if run.cancelled or self._out_of_time(run):
                await self._abandon(run, region)  # 取消或超时之后不再发出任何请求
                continue
            resolved = resolve_not_found(judged, other_region_ok=run.other_region_ok, lookup=lookup)
            await self._store(run, region, resolved, attempts=1, fetched_at=fetched_at)

    def _out_of_time(self, run: _TaskRun) -> bool:
        return run.deadline_hit or self._time.now() >= run.deadline

    async def _lookup_within(self, run: _TaskRun, region: str) -> int | None:
        """在任务的剩余预算内做一次 Lookup；预算用完就放弃，返回 ``None``（没有结论）。"""
        remaining = max(run.deadline - self._time.now(), 0.0)
        lookup = asyncio.ensure_future(
            self._lookup(self._client, self._gate, run.task.id, run.task.app_id, region)
        )
        try:
            return await asyncio.wait_for(lookup, timeout=remaining)
        except TimeoutError:
            return None

    async def _reference_region(self, app_id: str, region: str) -> str | None:
        """Lookup 佐证用的参照地区：这个应用曾经拿到过页面的地区里最近的一个。

        走到这里说明任务里没有哪个地区拿到过页面，所以不在任务里找参照。应用在参照地区存在、
        在目标地区为 0 才算证据；参照地区里也查不到，就仍然是“可用性不明”。从来没有拿到过
        这个应用的页面时，退而取清单里第一个别的启用地区。
        """
        statuses = [status.value for status in CACHED_STATUSES]
        seen = [
            code
            for code in await self._repo.results.regions_with_pages(app_id, statuses=statuses)
            if code != region
        ]
        if seen:
            return seen[0]
        return next(
            (
                storefront.country_code
                for storefront in self._catalog.all_enabled()
                if storefront.country_code != region
            ),
            None,
        )

    async def _store(
        self,
        run: _TaskRun,
        region: str,
        outcome: RegionOutcome,
        *,
        attempts: int,
        fetched_at: datetime,
    ) -> None:
        result = run.results[region]
        await self._repo.results.update(
            result.id,
            status=outcome.status.value,
            http_status=outcome.http_status,
            source_url=outcome.source_url,
            final_url=outcome.final_url,
            fetched_at=fetched_at,
            error_code=outcome.error_code,
            availability_reason=outcome.availability_reason,
            evidence_type=outcome.evidence_type,
            retryable=False,
            next_retry_at=None,
            cache_expires_at=self._cache_expires_at(outcome.status, fetched_at),
            language=LANGUAGE_POLICY,
            parser_version=PARSER_VERSION,
            attempts=attempts,
        )
        if outcome.status in CACHED_STATUSES:
            # 拿到过应用页面（包括明确无内购、内购未展示）：别的地区存在的证据
            run.other_region_ok = True
            if outcome.page is not None:
                await self._save_snapshots(region, result, outcome.page, fetched_at)
                if outcome.page.app_name:
                    await self._name_app(run.task.app_id, outcome.page.app_name)

    def _cache_expires_at(self, status: RegionStatus, fetched_at: datetime) -> datetime | None:
        if status is RegionStatus.UNAVAILABLE:
            seconds = self._settings.unavailable_cache_ttl_seconds
        elif status in CACHED_STATUSES:
            seconds = self._settings.cache_ttl_seconds
        else:
            return None  # 可用性不明与各类错误不缓存
        return fetched_at + timedelta(seconds=seconds)

    async def _save_snapshots(
        self, region: str, result: CrawlResult, page: Any, collected_at: datetime
    ) -> None:
        storefront = self._catalog.get(region)
        entries = []
        for position, entry in enumerate(page.entries):
            price = parse_price(
                entry.price_text,
                currencies=storefront.currency_codes,
                default_currency=storefront.default_currency,
            )
            entries.append(
                SnapshotData(
                    position=position,
                    local_name=entry.name,
                    raw_price=entry.price_text,
                    parse_status=price.status.value,
                    parser_version=PARSER_VERSION,
                    collected_at=collected_at,
                    amount=price.amount,
                    currency=price.currency,
                    apple_product_id=entry.product_id,
                )
            )
        await self._repo.snapshots.add(result.id, entries)

    async def _name_app(self, app_id: str, name: str) -> None:
        """从任一成功地区补充应用名称。"""
        app = await self._repo.apps.get(app_id)
        if app is None or not app.name:
            await self._repo.apps.upsert(app_id, name=name)

    async def _reuse(
        self,
        run: _TaskRun,
        region: str,
        result: CrawlResult,
        source: CrawlResult,
        *,
        negative: bool,
    ) -> None:
        if negative:
            expires = source.cache_expires_at  # 保留原来的判定时间与有效期
        else:
            expires = source.fetched_at + timedelta(seconds=self._settings.cache_ttl_seconds)
        await self._repo.results.attach_cache(result.id, source, cache_expires_at=expires)
        if not negative and RegionStatus(source.status) in CACHED_STATUSES:
            run.other_region_ok = True

    async def _finalize(self, run: _TaskRun) -> None:
        results = await self._repo.results.list_for_task(run.task.id)
        statuses: list[RegionStatus] = []
        for result in results:
            status = RegionStatus(result.status)
            if status in REGION_IN_PROGRESS_STATUSES:
                if run.cancelled:
                    status, code = RegionStatus.CANCELLED, CANCELLED_CODE
                elif result.country_code in run.rate_limited:
                    status, code = RegionStatus.RATE_LIMITED, RATE_LIMIT_CODE
                else:
                    status, code = RegionStatus.NETWORK_ERROR, DEADLINE_CODE
                await self._repo.results.update(
                    result.id, status=status.value, error_code=code, next_retry_at=None
                )
            statuses.append(status)

        if run.cancelled:
            final = TaskStatus.CANCELLED
        elif all(status in DETERMINABLE_STATUSES for status in statuses):
            final = TaskStatus.SUCCEEDED
        elif any(status in DETERMINABLE_STATUSES for status in statuses):
            final = TaskStatus.PARTIAL_SUCCESS
        else:
            final = TaskStatus.FAILED
        result_status = (
            NO_COMPARABLE_PRICES
            if statuses and all(status in NO_PRICE_STATUSES for status in statuses)
            else None
        )

        if not run.cancelled and any(status in PAGE_STATUSES for status in statuses):
            await self._repo.tasks.update(run.task.id, stage=TaskStage.MATCHING.value)
            try:
                products = await self._compare(run, results)
            except Exception:
                # 换算或落库出错：已经抓到的地区照常算成功，任务降为部分成功
                logger.exception("任务 %s 的比价落库出错", run.task.id)
                final = TaskStatus.PARTIAL_SUCCESS
            else:
                incomplete = any(
                    entry.status is PriceStatus.FX_UNAVAILABLE
                    for product in products
                    for entry in product.entries
                )
                # 有价格却换算不了：已经抓到的地区照常保留，任务降为部分成功
                if incomplete and final is TaskStatus.SUCCEEDED:
                    final = TaskStatus.PARTIAL_SUCCESS
        await self._repo.tasks.transition(
            run.task.id,
            final.value,
            expected=(TaskStatus.RUNNING.value,),
            result_status=result_status,
            stage=None,
            finished_at=self._wall(),
        )

    async def _gather(
        self, results: Sequence[CrawlResult]
    ) -> tuple[list[LocalItem], dict[tuple[str, str, str], str]]:
        """把任务抓到的快照收集成待归并的条目，并记下每条快照的标识。"""
        region_of = {
            origin_id(result): result.country_code
            for result in results
            if RegionStatus(result.status) in PAGE_STATUSES
        }
        grouped = await self._repo.snapshots.for_results(list(region_of))
        items: list[LocalItem] = []
        snapshot_for: dict[tuple[str, str, str], str] = {}
        for origin, snapshots in grouped.items():
            region = region_of[origin]
            for snapshot in snapshots:
                price = Price(
                    snapshot.raw_price,
                    snapshot.amount,
                    snapshot.currency,
                    PriceParseStatus(snapshot.parse_status),
                    (),
                )
                items.append(
                    LocalItem(region, snapshot.local_name, price, snapshot.apple_product_id)
                )
                snapshot_for.setdefault(
                    (region, snapshot.raw_price, normalize_name(snapshot.local_name)), snapshot.id
                )
        return items, snapshot_for

    def _calculate(
        self, match: MatchResult, results: Sequence[CrawlResult], rates: RateBatch
    ) -> list[ProductComparison]:
        snapshots_by_region = {
            result.country_code: RegionSnapshot(
                result.country_code,
                RegionStatus(result.status),
                result.source_url,
                result.fetched_at,
            )
            for result in results
        }
        return compare_app(match.products, match.unmatched, snapshots_by_region, rates)

    async def _compare(
        self, run: _TaskRun, results: Sequence[CrawlResult]
    ) -> list[ProductComparison]:
        """用任务抓到的快照做匹配与比价，并把结果落库。"""
        app_id, target = run.task.app_id, run.task.target_currency
        items, snapshot_for = await self._gather(results)
        if not items:
            return []
        groups = await self._repo.products.load_group_set(app_id)
        match = match_items(items, groups)
        currencies = {item.price.currency for item in items if item.price.currency}
        rates = await self._exchange.get_rates(target, currencies)
        products = self._calculate(match, results, rates)

        conclusions: dict[str, tuple[str | None, str | None]] = {}
        product_ids: dict[str, str] = {}
        item_snapshot: dict[tuple[str, str], str] = {}
        for product in match.products:
            key = product.product_key
            apple_id = key[len("apple:") :] if key.startswith("apple:") else None
            row = await self._repo.products.upsert(
                app_id, key, canonical_name=product.display_name, apple_product_id=apple_id
            )
            product_ids[key] = row.id
            for item in product.items:
                snapshot_id = snapshot_for.get(
                    (item.region, item.price.raw_text, item.normalized_name)
                )
                if snapshot_id:
                    conclusions[snapshot_id] = (row.id, None)
                    item_snapshot.setdefault((key, item.region), snapshot_id)
        for entry in match.unmatched:
            leftover = entry.item
            snapshot_id = snapshot_for.get(
                (leftover.region, leftover.price.raw_text, leftover.normalized_name)
            )
            if snapshot_id:
                conclusions[snapshot_id] = (None, entry.reason)
        await self._repo.snapshots.record_first_match(conclusions)

        await self._repo.tasks.update(run.task.id, stage=TaskStage.CONVERTING.value)
        fx_id = await self._repo.fx.save(rates)
        data: list[ItemData] = []
        for product in products:
            # 没有快照的地区（不可用、未展示、还在等待）由采集记录派生，不在这里落库
            for entry in product.entries:
                snapshot_id = item_snapshot.get((product.product_key, entry.region))
                if snapshot_id is not None:
                    item = ItemData.from_entry(snapshot_id, entry)
                    data.append(replace(item, product_id=product_ids[product.product_key]))
        for entry in match.unmatched:
            leftover = entry.item
            snapshot_id = snapshot_for.get(
                (leftover.region, leftover.price.raw_text, leftover.normalized_name)
            )
            if snapshot_id:
                hints = tuple(candidate.display_name for candidate in entry.candidates)
                data.append(
                    ItemData(snapshot_id, PriceStatus.UNMATCHED.value, notes=(entry.reason, *hints))
                )
        await self._repo.comparisons.save(
            run.task.id,
            data,
            fx_batch_id=fx_id,
            mapping_version=groups.version,
            target_currency=target,
            provisional=False,
        )
        return products
