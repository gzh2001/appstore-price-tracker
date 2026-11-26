"""闸门测试：在途上限、启动间隔、退避不占许可、限流与全局冷却。"""

import asyncio
import functools
from datetime import UTC, datetime, timedelta

import pytest

from appstore_tracker.crawler.limiter import (
    DEFAULT_RETRY_MAX_DELAY_SECONDS,
    AppleGate,
    RealTime,
    VirtualTime,
    backoff_delay,
    parse_retry_after,
)

INTERVAL = 0.5


async def hold(
    calls: list[tuple[str, float]], gate: AppleGate, task: str, real: float = 0.02
) -> None:
    """占用闸门一小段时间，记下进入时的时钟。"""
    async with gate.request(task):
        calls.append((task, gate._time.now()))
        await asyncio.sleep(real)


def starts(calls: list[tuple[str, float]]) -> list[float]:
    return [moment for _, moment in sorted(calls, key=lambda call: call[1])]


class TestInFlightLimits:
    def run_probes(self, gate: AppleGate, tasks: list[str]) -> tuple[int, dict[str, int]]:
        """并发地占用闸门一小段时间，返回全局峰值与各任务的峰值。"""
        peak = 0
        peaks: dict[str, int] = {}

        async def probe(task: str) -> None:
            nonlocal peak
            async with gate.request(task):
                peak = max(peak, gate.in_flight)
                peaks[task] = max(peaks.get(task, 0), gate.in_flight_for(task))
                await asyncio.sleep(0.01)  # 真实的等待，让请求重叠起来

        async def scenario() -> None:
            await asyncio.gather(*(probe(task) for task in tasks))

        asyncio.run(scenario())
        return peak, peaks

    def test_global_limit_holds_across_tasks(self) -> None:
        peak, peaks = self.run_probes(
            AppleGate(time=VirtualTime()), [f"task{n % 3}" for n in range(60)]
        )

        assert peak == 5
        assert set(peaks) == {"task0", "task1", "task2"}
        assert all(count <= 3 for count in peaks.values())

    def test_per_task_limit_holds(self) -> None:
        gate = AppleGate(global_concurrency=20, time=VirtualTime())  # 全局上限不构成约束

        peak, peaks = self.run_probes(gate, ["task"] * 12)

        assert peak == 3
        assert peaks == {"task": 3}

    def test_limits_are_configurable(self) -> None:
        async def scenario() -> tuple[int, int]:
            time = VirtualTime()
            gate = AppleGate(global_concurrency=2, per_task_concurrency=1, time=time)
            peak = 0

            async def probe(task: str) -> None:
                nonlocal peak
                async with gate.request(task):
                    peak = max(peak, gate.in_flight)
                    await asyncio.sleep(0.01)

            await asyncio.gather(*(probe(f"t{n % 2}") for n in range(10)))
            return peak, gate.in_flight

        assert asyncio.run(scenario()) == (2, 0)


class TestPacing:
    def test_consecutive_starts_are_spaced(self) -> None:
        async def scenario() -> list[float]:
            time = VirtualTime()
            gate = AppleGate(time=time)
            calls: list[tuple[str, float]] = []
            await asyncio.gather(*(hold(calls, gate, f"task{n % 2}") for n in range(12)))
            return starts(calls)

        moments = asyncio.run(scenario())

        assert len(moments) == 12
        assert all(
            later - earlier >= INTERVAL - 1e-9
            for earlier, later in zip(moments, moments[1:], strict=False)
        )

    def test_no_initial_burst(self) -> None:
        async def scenario() -> list[float]:
            time = VirtualTime()
            gate = AppleGate(time=time)
            calls: list[tuple[str, float]] = []
            await asyncio.gather(*(hold(calls, gate, "task") for _ in range(5)))
            return starts(calls)

        assert asyncio.run(scenario()) == pytest.approx([0.0, 0.5, 1.0, 1.5, 2.0])

    def test_rate_is_configurable(self) -> None:
        async def scenario() -> list[float]:
            time = VirtualTime()
            gate = AppleGate(requests_per_second=10, time=time)
            calls: list[tuple[str, float]] = []
            await asyncio.gather(*(hold(calls, gate, "task") for _ in range(4)))
            return starts(calls)

        assert asyncio.run(scenario()) == pytest.approx([0.0, 0.1, 0.2, 0.3])

    def test_retries_count_as_requests(self) -> None:
        async def scenario() -> None:
            time = VirtualTime()
            gate = AppleGate(time=time)
            async with gate.request("task"):
                pass
            async with gate.request("task", retry=True):
                pass
            assert (gate.started, gate.retries) == (2, 1)

        asyncio.run(scenario())


class TestBackoff:
    def test_waiting_for_a_retry_holds_no_permit(self) -> None:
        async def scenario() -> None:
            time = VirtualTime()
            gate = AppleGate(time=time)
            async with gate.request("task"):
                pass
            await time.sleep(backoff_delay(3, jitter=lambda: 0.5))  # 退避等待在闸门之外
            assert gate.in_flight == 0

        asyncio.run(scenario())

    @pytest.mark.parametrize(
        ("attempt", "expected"),
        [
            (1, 2.0),
            (2, 4.0),
            (3, 8.0),
            (4, 16.0),
            (5, 32.0),
            (6, 64.0),
            (7, DEFAULT_RETRY_MAX_DELAY_SECONDS),
            (9, 120.0),
        ],
    )
    def test_delay_grows_exponentially_and_is_capped(self, attempt: int, expected: float) -> None:
        assert backoff_delay(attempt, jitter=lambda: 0.5) == expected

    def test_jitter_stays_within_the_spread(self) -> None:
        delays = [
            backoff_delay(3, jitter=functools.partial(_const, value)) for value in (0.0, 0.25, 1.0)
        ]

        assert delays == pytest.approx([6.4, 7.2, 9.6])


class TestCooldown:
    def test_retry_after_sets_a_global_cooldown(self) -> None:
        async def scenario() -> None:
            time = VirtualTime()
            gate = AppleGate(time=time)
            gate.cool_down(parse_retry_after("30") or 0)

            await time.sleep(10)
            assert gate.cooldown_remaining() == pytest.approx(20)
            async with gate.request("task") as guard:  # 冷却结束前不会走到这里
                assert time.now() >= 30
            assert guard is None

        asyncio.run(scenario())

    def test_in_flight_requests_may_finish_during_the_cooldown(self) -> None:
        async def scenario() -> None:
            time = VirtualTime()
            gate = AppleGate(time=time)
            async with gate.request("task"):
                gate.cool_down(30)
                await time.sleep(5)
                assert gate.in_flight == 1
            assert gate.in_flight == 0

        asyncio.run(scenario())

    @pytest.mark.parametrize(
        ("value", "expected"), [("30", 30.0), ("0", 0.0), (" 120 ", 120.0), ("-5", 0.0)]
    )
    def test_retry_after_in_seconds(self, value: str, expected: float) -> None:
        assert parse_retry_after(value) == expected

    def test_retry_after_as_http_date(self) -> None:
        now = datetime(2026, 11, 24, 12, 0, tzinfo=UTC)
        later = (now + timedelta(seconds=45)).strftime("%a, %d %b %Y %H:%M:%S GMT")

        assert parse_retry_after(later, now=now) == 45.0

    @pytest.mark.parametrize("value", [None, "", "soon", "Tue, 99 Foo 2026 12:00:00 GMT"])
    def test_unusable_retry_after(self, value: str | None) -> None:
        assert parse_retry_after(value) is None

    def test_server_wait_is_not_capped(self) -> None:
        async def scenario() -> None:
            time = VirtualTime()
            gate = AppleGate(time=time)
            gate.cool_down(parse_retry_after("600") or 0)
            assert gate.cooldown_remaining() == 600

        asyncio.run(scenario())


class TestRelease:
    def test_permits_are_released_when_the_request_fails(self) -> None:
        async def scenario() -> None:
            time = VirtualTime()
            gate = AppleGate(time=time)
            with pytest.raises(ConnectionError):
                async with gate.request("task"):
                    raise ConnectionError("boom")
            assert (gate.in_flight, gate.in_flight_for("task")) == (0, 0)
            async with gate.request("task"):
                assert gate.in_flight == 1

        asyncio.run(scenario())

    def test_release_without_a_permit_is_ignored(self) -> None:
        gate = AppleGate(time=VirtualTime())

        gate.release("task")

        assert gate.in_flight == 0

    def test_forgetting_a_finished_task(self) -> None:
        async def scenario() -> None:
            gate = AppleGate(time=VirtualTime())
            async with gate.request("task"):
                gate.forget_task("task")  # 还有在途请求，先不清理
                assert "task" in gate._per_task
            assert "task" not in gate._per_task  # 请求结束后自动清理

        asyncio.run(scenario())

    def test_forgetting_a_task_whose_request_is_still_queued(self) -> None:
        async def scenario() -> None:
            gate = AppleGate(per_task_concurrency=1, time=VirtualTime())
            async with gate.request("task"):
                queued = asyncio.create_task(self.enter(gate))
                await asyncio.sleep(0)  # 它已经排在这个任务的许可上
                gate.forget_task("task")
                assert "task" in gate._per_task
            await queued
            assert (gate.in_flight, gate.in_flight_for("task")) == (0, 0)
            assert "task" not in gate._per_task

        asyncio.run(scenario())

    def test_cancelling_a_queued_request_does_not_free_an_extra_permit(self) -> None:
        async def scenario() -> None:
            gate = AppleGate(per_task_concurrency=1, time=VirtualTime())
            async with gate.request("task"):
                queued = asyncio.create_task(gate.acquire("task"))
                await asyncio.sleep(0)  # 它已经排在这个任务的许可上
                queued.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await queued
            peak = 0

            async def hold() -> None:
                nonlocal peak
                async with gate.request("task"):
                    peak = max(peak, gate.in_flight_for("task"))
                    await asyncio.sleep(0.01)

            await asyncio.gather(hold(), hold())
            assert peak == 1  # 任务级的上限没有被多出来的许可突破

        asyncio.run(scenario())

    @staticmethod
    async def enter(gate: AppleGate) -> None:
        async with gate.request("task"):
            pass

    def test_real_time_source_is_the_default(self) -> None:
        assert isinstance(AppleGate()._time, RealTime)


def _const(value: float) -> float:
    return value


def test_a_cooldown_that_starts_while_waiting_for_a_rate_slot_is_respected() -> None:
    async def scenario() -> list[float]:
        time = VirtualTime()
        gate = AppleGate(time=time)
        moments: list[float] = []

        async def probe(starts_cooldown: bool) -> None:
            async with gate.request("task"):
                moments.append(time.now())
                if starts_cooldown:
                    gate.cool_down(30)  # 第一个请求的响应带来了 429

        await asyncio.gather(probe(True), probe(False), probe(False))
        return sorted(moments)

    assert asyncio.run(scenario()) == pytest.approx([0.0, 30.0, 30.5])
