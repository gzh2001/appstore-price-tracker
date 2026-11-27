"""应用运行时：启动顺序、后台调度与关闭。Apple 与汇率提供方都是模拟的，时钟是虚拟的。"""

import asyncio
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

from appstore_tracker.api.runtime import Runtime
from appstore_tracker.config import Settings, load_settings
from db_factory import APP, catalog, make_database, wall_clock
from executor_factory import Apple, Exchange, VirtualTime

REPO_ROOT = Path(__file__).resolve().parents[2]
STOREFRONTS = str(REPO_ROOT / "config" / "storefronts.yaml")


def settings(**overrides: object) -> Settings:
    return Settings(storefronts_path=STOREFRONTS, **overrides)  # type: ignore[arg-type]


def runtime_with(tmp_path: Path) -> tuple[Runtime, Apple, Exchange]:
    """用模拟的 Apple 与汇率提供方装配一个运行时。默认用虚拟时钟。"""
    apple = Apple(VirtualTime())
    exchange = Exchange()
    runtime = Runtime.build(
        settings(),
        database=make_database(tmp_path),
        catalog=catalog(),
        time=apple.clock,
        apple_transport=httpx.MockTransport(apple.handler),
        provider=exchange,
        wall_clock=wall_clock(),
    )
    return runtime, apple, exchange


def go(tmp_path: Path, body: Callable[[Runtime], Awaitable[None]]) -> None:
    """建好运行时、跑一段异步场景，最后把它关掉。"""
    runtime, _, _ = runtime_with(tmp_path)

    async def wrapped() -> None:
        try:
            await body(runtime)
        finally:
            await runtime.stop()

    asyncio.run(wrapped())


async def wait_for_task(runtime: Runtime, task_id: str, timeout: float = 5.0) -> None:
    """等后台调度把任务跑到结束。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout

    async def finished() -> bool:
        stored = await runtime.repo.tasks.get(task_id)
        return stored is not None and stored.status not in ("QUEUED", "RUNNING")

    while not await finished():
        if loop.time() > deadline:
            raise AssertionError("后台调度没有在限定时间内跑完任务")
        await asyncio.sleep(0.001)


class TestStart:
    def test_start_migrates_syncs_storefronts_and_becomes_ready(self, tmp_path) -> None:
        async def body(runtime: Runtime) -> None:
            assert await runtime.start() == 0  # 空库：迁移由启动完成

            assert runtime.ready
            assert len(await runtime.repo.storefronts.list()) == len(catalog().storefronts)
            version = await runtime.database.scalar("SELECT version_num FROM alembic_version")
            assert version == "0003_snapshot_first_match"

        go(tmp_path, body)

    def test_leftover_tasks_are_dealt_with_before_the_scheduler_starts(self, tmp_path) -> None:
        async def body(runtime: Runtime) -> None:
            repo = runtime.repo
            await repo.storefronts.sync(catalog())
            await repo.apps.upsert(APP)
            orphan = await repo.tasks.create(APP, requested_regions=["us"], target_currency="CNY")
            await repo.results.add(orphan.id, "us")
            await repo.tasks.update(orphan.id, status="RUNNING")

            assert await runtime.start(migrate=False) == 1

            assert (await repo.tasks.get(orphan.id)).status == "INTERRUPTED"
            rows = await repo.results.list_for_task(orphan.id)
            assert (rows[0].status, rows[0].error_code) == ("CANCELLED", "SERVICE_RESTART")

        go(tmp_path, body)

    def test_everything_is_built_from_settings_when_nothing_is_injected(self, tmp_path) -> None:
        with tempfile.TemporaryDirectory(dir=tmp_path) as home:
            path = Path(home) / "settings.yaml"
            path.write_text(
                f"storefronts_path: {STOREFRONTS}\nstorage:\n  database: data/appstore.db\n",
                encoding="utf-8",
            )

            async def scenario() -> None:
                built = Runtime.build(load_settings({"APP_CONFIG": str(path)}, cwd=Path(home)))
                try:
                    crawler = built.settings.crawler
                    gate = built.gate
                    # 相对路径按启动时的工作目录解析，与配置文件所在位置无关
                    expected = (Path.cwd() / "data" / "appstore.db").resolve().as_posix()
                    assert built.database.url == f"sqlite+aiosqlite:///{expected}"
                    assert built.apple.headers["User-Agent"].startswith("appstore-price-tracker")
                    assert built.apple.follow_redirects is False
                    assert (gate.global_concurrency, gate.per_task_concurrency) == (
                        crawler.global_concurrency,
                        crawler.per_task_concurrency,
                    )
                    assert [s.country_code for s in built.catalog.all_enabled()] == [
                        s.country_code for s in catalog().all_enabled()
                    ]
                finally:
                    await built.apple.aclose()
                    await built.rates_client.aclose()

            asyncio.run(scenario())


class TestScheduling:
    def test_submitted_tasks_are_run_by_the_background_scheduler(self, tmp_path) -> None:
        async def body(runtime: Runtime) -> None:
            await runtime.start(migrate=False)

            task = await runtime.executor.submit(APP, ["us", "gb"], target_currency="CNY")
            await wait_for_task(runtime, task.id)

            assert (await runtime.repo.tasks.get(task.id)).status == "SUCCEEDED"
            assert len(await runtime.repo.comparisons.list_for_task(task.id)) == 1

        go(tmp_path, body)

    def test_a_later_task_wakes_the_idle_scheduler_up(self, tmp_path) -> None:
        async def body(runtime: Runtime) -> None:
            await runtime.start(migrate=False)
            await asyncio.sleep(0.05)  # 调度已经空转，在等新任务

            first = await runtime.executor.submit(APP, ["us"], target_currency="CNY")
            await wait_for_task(runtime, first.id)
            await asyncio.sleep(0.02)
            second = await runtime.executor.submit(APP, ["gb"], target_currency="CNY")
            await wait_for_task(runtime, second.id)

            statuses = {(await runtime.repo.tasks.get(task.id)).status for task in (first, second)}
            assert statuses == {"SUCCEEDED"}

        go(tmp_path, body)

    def test_a_crash_in_the_scheduler_does_not_stop_it(self, tmp_path) -> None:
        async def body(runtime: Runtime) -> None:
            runtime.retry_delay = 0.01
            original = runtime.executor.run
            calls = 0

            async def flaky() -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise RuntimeError("boom")
                await original()

            runtime.executor.run = flaky  # type: ignore[method-assign]
            await runtime.start(migrate=False)

            task = await runtime.executor.submit(APP, ["us"], target_currency="CNY")
            await wait_for_task(runtime, task.id)

            assert (await runtime.repo.tasks.get(task.id)).status == "SUCCEEDED"
            assert runtime.ready

        go(tmp_path, body)


class TestStop:
    def test_stopping_ends_the_scheduler_and_releases_everything(self, tmp_path) -> None:
        async def body(runtime: Runtime) -> None:
            await runtime.start(migrate=False)
            task = await runtime.executor.submit(APP, ["us"], target_currency="CNY")
            await wait_for_task(runtime, task.id)
            assert runtime.ready

            await runtime.stop()

            assert not runtime.ready
            metrics = runtime.executor.metrics()
            assert (metrics["running_tasks"], metrics["apple_in_flight"]) == (0, 0)

        # go() 关闭时会再调一次 stop：重复关闭必须无害
        go(tmp_path, body)
