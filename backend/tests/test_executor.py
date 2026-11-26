"""任务执行器测试：提交与调度、地区处理、任务生命周期、结果落库与指标。

Apple 传输层是模拟的，时间用虚拟时钟推进，不触网也不等待真实时间。
"""

import asyncio
from datetime import timedelta

import httpx
import pytest

from appstore_tracker.app_identity import parse_app_input
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.domain import REGION_TERMINAL_STATUSES
from appstore_tracker.exchange import ProviderError
from appstore_tracker.matching import (
    CONFLICT_REASON,
    EMPTY_GROUPS,
    SINGLETON_REASON,
    attach_to_product,
    member,
)
from appstore_tracker.service.executor import (
    NO_COMPARABLE_PRICES,
    QUEUE_FULL,
    REGION_CAPACITY_EXCEEDED,
    REGION_LIMIT_EXCEEDED,
    CapacityError,
)
from db_factory import APP
from executor_factory import Harness, scenario, wait_for, wait_until
from page_factory import fixture, with_names

TERMINAL = {status.value for status in REGION_TERMINAL_STATUSES}
OTHER_APP = "1094591345"
SIX_HOURS = 21601
ONE_HOUR = 3601


def go(tmp_path, body, **options) -> None:
    scenario(tmp_path, body, **options)


def settings(**changes) -> CrawlerSettings:
    return CrawlerSettings(**changes)


def statuses(results: dict) -> dict[str, str]:
    return {code: row.status for code, row in results.items()}


def served(h: Harness) -> list[tuple[str, str]]:
    """按发出顺序列出（应用, 地区）。"""
    parsed = [parse_app_input(str(request.url)) for request in h.apple.requests]
    return [(ref.app_id, ref.country_code) for ref in parsed]


async def items_of(h: Harness, task_id: str, **filters) -> list:
    versions = await h.repo.comparisons.list_for_task(task_id)
    rows = await h.repo.comparisons.items(versions[0].id)
    return [
        row for row in rows if all(getattr(row, key) == value for key, value in filters.items())
    ]


class TestSubmission:
    def test_submit_freezes_the_region_set_and_returns_at_once(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["tr", "US", "tr", "jp", " "])

            assert task.status == "QUEUED"
            assert task.requested_regions == ["jp", "tr", "us"]
            progress = await h.executor.progress(task.id)
            assert progress == {"pending": 3, "fetching": 0, "retry_wait": 0, "completed": 0}
            assert statuses(await h.results(task.id)) == {
                "jp": "PENDING",
                "tr": "PENDING",
                "us": "PENDING",
            }
            assert h.apple.total() == 0

        go(tmp_path, body)

    def test_submit_rejects_unknown_regions(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            with pytest.raises(ValueError, match="未知或未启用的地区"):
                await h.submit(["zz"])
            with pytest.raises(ValueError):
                await h.submit([" "])
            assert await h.repo.tasks.list() == []

        go(tmp_path, body)

    def test_queue_full_is_rejected_without_creating_a_task(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            await h.submit(["us"], idempotency_key="a")
            await h.submit(["us"], idempotency_key="b")

            with pytest.raises(CapacityError) as excinfo:
                await h.submit(["us"], idempotency_key="c")

            assert (excinfo.value.code, excinfo.value.retry_after) == (QUEUE_FULL, 5)
            assert len(await h.repo.tasks.list()) == 2

        go(tmp_path, body, settings=settings(max_queued_tasks=2))

    def test_submit_rejects_too_many_regions(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            with pytest.raises(CapacityError) as excinfo:
                await h.submit(["us", "jp", "gb"])

            assert excinfo.value.code == REGION_LIMIT_EXCEEDED
            assert await h.repo.tasks.list() == []

        go(tmp_path, body, settings=settings(max_regions_per_task=2))

    def test_submit_checks_pending_region_capacity_atomically(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["us", "jp"])
            with pytest.raises(CapacityError) as excinfo:
                await h.submit(["gb", "de"])

            assert excinfo.value.code == REGION_CAPACITY_EXCEEDED
            await h.submit(["gb"])  # 一个地区放得下
            await h.executor.run()

            await h.submit(["tr", "br", "in"])  # 任务结束后容量释放

            assert (await h.repo.tasks.get(first.id)).status == "SUCCEEDED"

        go(tmp_path, body, settings=settings(max_pending_regions=3))

    def test_submit_with_the_same_idempotency_key_returns_the_existing_task(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["us"], idempotency_key="same")
            second = await h.submit(["jp"], idempotency_key="same")

            assert second.id == first.id
            assert len(await h.repo.tasks.list()) == 1

        go(tmp_path, body)


class TestScheduling:
    def test_queue_runs_at_most_two_tasks_at_a_time_in_order(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            tasks = [await h.submit(["us"], idempotency_key=f"k{index}") for index in range(5)]

            await h.executor.run()

            assert h.peak_tasks == 2
            assert h.started == [task.id for task in tasks]  # 先进先出
            assert {(await h.repo.tasks.get(task.id)).status for task in tasks} == {"SUCCEEDED"}

        go(tmp_path, body, settings=settings(max_active_tasks=2))

    def test_queue_fairness_keeps_a_small_task_from_waiting_for_a_big_one(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.serve(OTHER_APP, ["us"])
            await h.submit("au br de gb hk id in jp kr my ph pk".split())
            await h.submit(["us"], app=OTHER_APP)

            await h.executor.run()

            order = served(h)
            first_small = order.index((OTHER_APP, "us"))
            last_big = max(index for index, key in enumerate(order) if key[0] == APP)
            assert first_small < last_big  # 小任务的请求没有等到大任务全部结束

        # 真实时钟加上有耗时的响应，才能看出任务之间是轮流发出请求的
        go(tmp_path, body, settings=settings(requests_per_second=2000), real=True, hold=0.01)


class TestCaches:
    def test_cache_hit_keeps_the_original_time_and_adds_no_price_points(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["us", "gb"])
            await h.executor.run()
            before = await h.results(first.id)
            snapshots = await h.repo.snapshots.count()

            second = await h.submit(["gb", "us"])
            await h.executor.run()
            after = await h.results(second.id)

            assert h.apple.total() == 2  # 第二次没有新的请求
            for code in ("us", "gb"):
                assert after[code].cache_source_id == before[code].id
                assert after[code].fetched_at == before[code].fetched_at
            assert await h.repo.snapshots.count() == snapshots
            assert (await h.repo.tasks.get(second.id)).status == "SUCCEEDED"
            assert len(await h.repo.comparisons.list_for_task(second.id)) == 1
            assert h.executor.metrics()["cache_hits"] == 2

        go(tmp_path, body)

    def test_expired_positive_cache_is_fetched_again(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            await h.submit(["us"])
            await h.executor.run()
            await h.time.sleep(ONE_HOUR)

            await h.submit(["us"])
            await h.executor.run()

            assert h.apple.count(APP, "us") == 2

        go(tmp_path, body)

    def test_force_refresh_skips_the_cache(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            await h.submit(["us"])
            await h.executor.run()

            await h.submit(["us"], force_refresh=True)
            await h.executor.run()

            assert h.apple.count(APP, "us") == 2

        go(tmp_path, body)

    def test_negative_cache_hit_makes_no_request_and_keeps_the_check_time(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["cn", "us"])
            await h.executor.run()
            before = await h.results(first.id)
            assert before["cn"].status == "UNAVAILABLE"

            second = await h.submit(["cn", "us"])
            await h.executor.run()
            after = await h.results(second.id)

            assert h.apple.count(APP, "cn") == 1
            assert after["cn"].status == "UNAVAILABLE"
            assert after["cn"].cache_source_id == before["cn"].id
            assert after["cn"].fetched_at == before["cn"].fetched_at
            assert after["cn"].cache_expires_at == before["cn"].cache_expires_at
            assert after["cn"].evidence_type == before["cn"].evidence_type

        go(tmp_path, body)

    def test_negative_cache_expiry_revalidates(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            await h.submit(["cn", "us"])
            await h.executor.run()
            await h.time.sleep(SIX_HOURS)
            h.apple.serve(APP, ["cn"], "juno_us")  # 应用重新上架

            again = await h.submit(["cn", "us"])
            await h.executor.run()

            rows = await h.results(again.id)
            assert h.apple.count(APP, "cn") == 2
            assert rows["cn"].status == "SUCCESS"
            assert await h.repo.snapshots.for_result(rows["cn"].id)  # 重新进入比价

        go(tmp_path, body)

    def test_recheck_revalidates_unavailable_regions_within_the_ttl(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["cn", "us"])
            await h.executor.run()

            again = await h.executor.recheck(first.id)
            assert again.parent_task_id == first.id
            assert again.requested_regions == ["cn"]
            assert again.force_refresh is True
            await h.executor.run()

            assert h.apple.count(APP, "cn") == 2

        go(tmp_path, body)

    def test_errors_during_revalidation_do_not_touch_the_negative_cache(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["cn", "us"])
            await h.executor.run()
            original = (await h.results(first.id))["cn"]
            frozen = (original.status, original.fetched_at, original.cache_expires_at)

            h.apple.respond(APP, "cn", httpx.Response(403))

            again = await h.executor.recheck(first.id)
            await h.executor.run()
            checked = (await h.results(again.id))["cn"]
            assert checked.status == "ACCESS_DENIED"
            assert (await h.results(first.id))["cn"].fetched_at == frozen[1]
            assert h.apple.count(APP, "cn") == 2

            third = await h.submit(["cn", "us"])
            await h.executor.run()
            assert h.apple.count(APP, "cn") == 2  # 原有的负缓存仍然有效
            assert (await h.results(third.id))["cn"].status == "UNAVAILABLE"

        go(tmp_path, body)

    def test_cache_redirect_to_another_region_is_a_mismatch_and_is_not_cached(
        self, tmp_path
    ) -> None:
        async def body(h: Harness) -> None:
            location = "https://apps.apple.com/gb/app/id6475594930"
            h.apple.respond(APP, "cn", httpx.Response(301, headers={"Location": location}))

            task = await h.submit(["cn", "us"])
            await h.executor.run()

            cn = (await h.results(task.id))["cn"]
            assert cn.status == "REGION_MISMATCH"
            assert cn.final_url == location
            assert cn.cache_expires_at is None  # 不写负缓存
            assert h.apple.count(APP, "gb") == 0  # 没有请求跳转目标
            assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"

        go(tmp_path, body)


class TestUnavailable:
    def test_unavailable_not_found_without_evidence_stays_unknown(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["cn"])
            await h.executor.run()

            cn = (await h.results(task.id))["cn"]
            assert cn.status == "AVAILABILITY_UNKNOWN"
            assert cn.cache_expires_at is None  # 不确定的结果不进负缓存
            assert h.apple.lookup_calls == [(APP, "cn"), (APP, "au")]
            assert (await h.repo.tasks.get(task.id)).status == "FAILED"

        go(tmp_path, body)

    def test_lookup_corroborates_a_not_found_region(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.lookups[(APP, "au")] = 1

            task = await h.submit(["cn"])
            await h.executor.run()

            cn = (await h.results(task.id))["cn"]
            assert cn.status == "UNAVAILABLE"
            assert cn.evidence_type == "ITUNES_LOOKUP"
            assert cn.cache_expires_at == cn.fetched_at + timedelta(seconds=21600)

        go(tmp_path, body)

    def test_another_available_region_corroborates_unavailable_without_lookup(
        self, tmp_path
    ) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["cn", "us", "tr"])
            await h.executor.run()

            rows = await h.results(task.id)
            cn = rows["cn"]
            assert cn.status == "UNAVAILABLE"
            assert cn.evidence_type == "OTHER_REGION_OK"
            assert cn.availability_reason is not None
            assert (cn.http_status, cn.attempts) == (404, 1)
            assert cn.source_url == "https://apps.apple.com/cn/app/id6475594930?l=en"
            assert cn.cache_expires_at == cn.fetched_at + timedelta(seconds=21600)
            assert await h.repo.snapshots.for_result(cn.id) == []  # 不创建价格快照
            assert h.apple.lookup_calls == []  # 有其他地区可用时不再做 Lookup
            stored = await h.repo.tasks.get(task.id)
            assert (stored.status, stored.result_status) == ("SUCCEEDED", None)
            assert (await h.repo.apps.get(APP)).name == "Juno: New Origins"  # 从成功的地区补充
            items = await items_of(h, task.id)
            assert len(items) == 8 and {item.price_status for item in items} == {"VALID"}
            ranked_regions = {
                snapshot.crawl_result_id
                for item in items
                for snapshot in [await h.repo.snapshots.get(item.snapshot_id)]
            }
            assert rows["cn"].id not in ranked_regions  # 国区不进入排名

        go(tmp_path, body)

    def test_unavailable_reference_region_prefers_where_the_app_was_seen(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.lookups[(APP, "jp")] = 1  # 拿到过页面的地区里随便哪个都能作证
            await h.submit(["us", "jp"])
            await h.executor.run()

            task = await h.submit(["cn"])
            await h.executor.run()

            # 参照地区是这个应用拿到过页面的地区，不是清单里排在最前的那个
            assert h.apple.lookup_calls[0] == (APP, "cn")
            assert h.apple.lookup_calls[1][1] in {"jp", "us"}
            cn = (await h.results(task.id))["cn"]
            assert (cn.status, cn.evidence_type) == ("UNAVAILABLE", "ITUNES_LOOKUP")

        go(tmp_path, body)

    def test_unavailable_reference_lookup_is_made_once_per_task(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            # 这个应用哪里都查不到：两个地区都只能判为可用性不明
            task = await h.submit(["cn", "hk"], app=OTHER_APP)
            await h.executor.run()

            rows = await h.results(task.id)
            assert statuses(rows) == {"cn": "AVAILABILITY_UNKNOWN", "hk": "AVAILABILITY_UNKNOWN"}
            assert sorted(h.apple.lookup_calls) == sorted(
                [(OTHER_APP, "cn"), (OTHER_APP, "hk"), (OTHER_APP, "au")]
            )

        go(tmp_path, body)


class TestSharing:
    async def blocked_pair(self, h: Harness, **second_options) -> tuple:
        release = h.apple.block(APP, "us")
        first = await h.submit(["us"])
        second = await h.submit(["us"], **second_options)
        runner = asyncio.create_task(h.executor.run())
        await wait_until(lambda: h.apple.in_flight == 1)
        await asyncio.sleep(0.02)  # 让第二个任务也加入这次抓取
        return release, first, second, runner

    async def finish(self, release, runner) -> None:
        release.set()
        await runner

    def test_flight_concurrent_tasks_share_one_fetch(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release, first, second, runner = await self.blocked_pair(h, target_currency="USD")
            await self.finish(release, runner)

            assert h.apple.count(APP, "us") == 1
            assert h.executor.metrics()["shared_fetches"] == 1
            currencies = {
                version.target_currency
                for task in (first, second)
                for version in await h.repo.comparisons.list_for_task(task.id)
            }
            assert currencies == {"CNY", "USD"}

        go(tmp_path, body)

    def test_flight_cancelling_one_subscriber_keeps_the_fetch_for_the_other(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release, first, second, runner = await self.blocked_pair(h)
            await h.executor.cancel(first.id)
            await self.finish(release, runner)

            assert h.apple.count(APP, "us") == 1
            assert (await h.repo.tasks.get(first.id)).status == "CANCELLED"
            assert (await h.results(first.id))["us"].status == "CANCELLED"  # 不会翻回成功
            stored = (await h.results(second.id))["us"]
            assert (stored.status, stored.cache_source_id) == ("SUCCESS", None)
            assert await h.repo.snapshots.for_result(stored.id)  # 结果存进了还在等的那个任务
            assert (await h.repo.tasks.get(second.id)).status == "SUCCEEDED"

        go(tmp_path, body)

    def test_flight_survives_its_initiator_and_leaves_no_permits_behind(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            # 第一次得到 500，重试的那一次被扣住
            held = asyncio.Event()
            h.apple.respond(APP, "us", httpx.Response(500), held)
            first = await h.submit(["us"])
            second = await h.submit(["us"])
            runner = asyncio.create_task(h.executor.run())
            await wait_until(lambda: h.apple.in_flight == 1 and h.apple.count(APP, "us") == 2)
            await asyncio.sleep(0.02)  # 让两个任务都加入这次抓取

            await h.executor.cancel(first.id)  # 发起抓取的任务取消了
            assert (await h.results(first.id))["us"].status == "CANCELLED"
            held.set()
            await runner

            assert h.apple.count(APP, "us") == 2  # 重试只有一次，没有因为取消而重来
            assert (await h.results(second.id))["us"].status == "SUCCESS"
            assert (await h.repo.tasks.get(second.id)).status == "SUCCEEDED"
            assert h.gate.in_flight == 0
            assert h.gate._per_task == {} and h.gate._task_in_flight == {}  # 许可都收干净了

        go(tmp_path, body)

    def test_flight_force_refresh_joins_the_in_flight_fetch(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release, _, second, runner = await self.blocked_pair(h, force_refresh=True)
            await self.finish(release, runner)

            assert h.apple.count(APP, "us") == 1
            assert (await h.repo.tasks.get(second.id)).status == "SUCCEEDED"

        go(tmp_path, body)


class TestRetries:
    def test_retry_transient_error_then_success(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.ReadTimeout("slow"))

            task = await h.submit(["us", "gb"])
            await h.executor.run()

            us = (await h.results(task.id))["us"]
            assert (us.status, us.attempts) == ("SUCCESS", 2)
            assert h.gate.retries == 1
            assert (await h.repo.tasks.get(task.id)).status == "SUCCEEDED"

        go(tmp_path, body)

    def test_retry_403_is_not_retried(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.Response(403))

            task = await h.submit(["us", "gb"])
            await h.executor.run()

            us = (await h.results(task.id))["us"]
            assert (us.status, us.attempts) == ("ACCESS_DENIED", 1)
            assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"

        go(tmp_path, body)

    def test_retry_attempts_are_bounded(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(
                APP,
                "us",
                *([httpx.Response(500)] * 3 + [httpx.Response(200, text=fixture("juno_us"))]),
            )

            task = await h.submit(["us"])
            await h.executor.run()

            us = (await h.results(task.id))["us"]
            assert (us.status, us.attempts, us.error_code) == ("NETWORK_ERROR", 3, "HTTP_500")
            assert h.apple.count(APP, "us") == 3

        go(tmp_path, body, settings=settings(max_retries=2))

    def test_retry_after_sets_a_global_cooldown(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.Response(429, headers={"Retry-After": "30"}))

            task = await h.submit(["us", "jp", "tr"])
            await h.executor.run()

            first, second = h.apple.starts[(APP, "us")]
            assert second - first >= 30
            others = [moment for key, moments in h.apple.starts.items() for moment in moments]
            assert min(moment for moment in others if moment > 1.0) >= 30
            assert (await h.results(task.id))["us"].status == "SUCCESS"
            assert h.gate.in_flight == 0

        go(tmp_path, body)

    def test_retry_backoff_without_retry_after(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.Response(429))

            task = await h.submit(["us"])
            await h.executor.run()

            first, second = h.apple.starts[(APP, "us")]
            assert second - first == pytest.approx(2.0)
            assert (await h.results(task.id))["us"].status == "SUCCESS"

        go(tmp_path, body)

    def test_retry_rate_limit_beyond_the_task_budget(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.Response(429, headers={"Retry-After": "600"}))

            task = await h.submit(["us", "jp"])
            await h.executor.run()

            rows = await h.results(task.id)
            assert rows["us"].status == "RATE_LIMITED"
            assert rows["jp"].status == "SUCCESS"
            assert h.apple.count(APP, "us") == 1
            assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"

        go(tmp_path, body, settings=settings(task_timeout_seconds=10))


class TestLifecycle:
    def test_lifecycle_progress_reconciles_with_the_total(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            releases = [h.apple.block(APP, code) for code in ("us", "gb", "jp")]
            task = await h.submit(["us", "gb", "jp"])
            runner = asyncio.create_task(h.executor.run())

            await wait_until(lambda: h.apple.in_flight == 3)
            middle = await h.executor.progress(task.id)
            assert middle == {"pending": 0, "fetching": 3, "retry_wait": 0, "completed": 0}

            for release in releases:
                release.set()
            await runner
            done = await h.executor.progress(task.id)
            assert done == {"pending": 0, "fetching": 0, "retry_wait": 0, "completed": 3}
            assert sum(done.values()) == len(task.requested_regions)

        go(tmp_path, body)

    def test_lifecycle_verdict_all_regions_decidable_is_success(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us", "gb", "cn"])
            await h.executor.run()

            stored = await h.repo.tasks.get(task.id)
            assert (stored.status, stored.result_status, stored.stage) == ("SUCCEEDED", None, None)
            assert stored.started_at is not None and stored.finished_at is not None
            assert stored.deadline_at == stored.started_at + timedelta(seconds=900)

        go(tmp_path, body)

    def test_lifecycle_verdict_one_timeout_makes_partial_success(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.ReadTimeout("slow"))

            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()

            assert (await h.results(task.id))["us"].status == "NETWORK_ERROR"
            assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"
            valid = await items_of(h, task.id, price_status="VALID")
            assert len(valid) == 8  # 另外两个地区照常可比

        go(tmp_path, body, settings=settings(max_retries=0))

    def test_lifecycle_verdict_all_unavailable_is_success_without_comparable_prices(
        self, tmp_path
    ) -> None:
        async def body(h: Harness) -> None:
            h.apple.lookups[(APP, "au")] = 1

            task = await h.submit(["cn"])
            await h.executor.run()

            stored = await h.repo.tasks.get(task.id)
            assert (stored.status, stored.result_status) == ("SUCCEEDED", NO_COMPARABLE_PRICES)
            assert await h.executor.progress(task.id) == {
                "pending": 0,
                "fetching": 0,
                "retry_wait": 0,
                "completed": 1,
            }
            assert await h.repo.comparisons.list_for_task(task.id) == []  # 空排名
            assert (await h.repo.apps.get(APP)).name is None  # 不虚构应用名称

        go(tmp_path, body)

    def test_lifecycle_verdict_all_failed_is_failed(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "us", httpx.Response(500), httpx.Response(500))

            task = await h.submit(["us"])
            await h.executor.run()

            stored = await h.repo.tasks.get(task.id)
            assert (stored.status, stored.result_status) == ("FAILED", None)
            assert stored.finished_at is not None

        go(tmp_path, body, settings=settings(max_retries=1))

    def test_lifecycle_cancel_queued_task(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us", "gb"])

            await h.executor.cancel(task.id)
            await h.executor.run()

            assert (await h.repo.tasks.get(task.id)).status == "CANCELLED"
            rows = await h.results(task.id)
            assert set(statuses(rows).values()) == {"CANCELLED"}
            assert {row.error_code for row in rows.values()} == {"TASK_CANCELLED"}
            assert h.apple.total() == 0 and h.started == []

        go(tmp_path, body)

    def test_lifecycle_cancel_running_task_keeps_finished_regions(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release = h.apple.block(APP, "tr")
            task = await h.submit(["us", "jp", "tr"])
            runner = asyncio.create_task(h.executor.run())
            await wait_until(lambda: h.apple.in_flight == 1 and h.apple.total() == 3)

            await h.executor.cancel(task.id)
            release.set()
            await runner

            rows = await h.results(task.id)
            assert (rows["us"].status, rows["jp"].status) == ("SUCCESS", "SUCCESS")
            assert (rows["tr"].status, rows["tr"].error_code) == ("CANCELLED", "TASK_CANCELLED")
            assert (await h.repo.tasks.get(task.id)).status == "CANCELLED"
            assert h.apple.total() == 3  # 取消之后没有新的请求
            assert h.gate.in_flight == 0
            assert h.executor.metrics()["running_tasks"] == 0

            later = await h.submit(["gb"])  # 许可与容量都释放了
            await h.executor.run()
            assert (await h.repo.tasks.get(later.id)).status == "SUCCEEDED"

        go(tmp_path, body)

    def test_lifecycle_task_deadline_marks_unfinished_regions(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release = h.apple.block(APP, "jp")
            task = await h.submit(["us", "jp"])
            runner = asyncio.create_task(h.executor.run())

            async def us_done() -> bool:
                return (await h.results(task.id))[
                    "us"
                ].status == "SUCCESS" and h.apple.in_flight == 1

            while not (await us_done()):
                await asyncio.sleep(0.001)
            await runner
            release.set()

            rows = await h.results(task.id)
            assert rows["us"].status == "SUCCESS"
            assert (rows["jp"].status, rows["jp"].error_code) == (
                "NETWORK_ERROR",
                "TASK_DEADLINE_EXCEEDED",
            )
            assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"
            assert h.gate.in_flight == 0

        go(tmp_path, body, settings=settings(requests_per_second=1000, task_timeout_seconds=0.2))

    def test_lifecycle_retry_failed_regions_creates_a_linked_task(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.respond(APP, "jp", httpx.Response(500))
            task = await h.submit(["us", "jp"])
            await h.executor.run()

            again = await h.executor.retry(task.id)

            assert again.parent_task_id == task.id
            assert again.requested_regions == ["jp"]
            assert again.force_refresh is False
            assert (await h.results(task.id))["jp"].status == "NETWORK_ERROR"  # 旧任务原样保留
            await h.executor.run()
            assert (await h.repo.tasks.get(again.id)).status == "SUCCEEDED"
            assert await h.executor.retry(again.id) is None

        go(tmp_path, body, settings=settings(max_retries=0))

    def test_lifecycle_retry_excludes_unavailable_and_policy_blocks(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            unavailable = await h.submit(["cn", "us"])
            await h.executor.run()
            assert await h.executor.retry(unavailable.id) is None

            h.apple.respond(APP, "gb", httpx.Response(403))
            blocked = await h.submit(["gb"])
            await h.executor.run()
            assert (await h.results(blocked.id))["gb"].status == "ACCESS_DENIED"
            assert await h.executor.retry(blocked.id) is None

        go(tmp_path, body)

    def test_lifecycle_recover_marks_interrupted_tasks(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            await h.repo.apps.upsert(APP)
            running = await h.repo.tasks.create(
                APP, requested_regions=["us"], target_currency="CNY"
            )
            await h.repo.results.add(running.id, "us")
            await h.repo.tasks.update(running.id, status="RUNNING")
            queued = await h.repo.tasks.create(APP, requested_regions=["gb"], target_currency="CNY")
            await h.repo.results.add(queued.id, "gb")
            finished = await h.submit(["jp"])
            await h.executor.run()

            assert await h.executor.recover() == 2

            for task, region in ((running, "us"), (queued, "gb")):
                assert (await h.repo.tasks.get(task.id)).status == "INTERRUPTED"
                row = (await h.results(task.id))[region]
                assert (row.status, row.error_code) == ("CANCELLED", "SERVICE_RESTART")
            assert (await h.repo.tasks.get(finished.id)).status == "SUCCEEDED"

        go(tmp_path, body)

    def test_lifecycle_cancel_after_the_response_keeps_the_fetched_region(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            storing = asyncio.Event()
            let_it_write = asyncio.Event()
            original = h.repo.snapshots.add

            async def slow_add(result_id, entries):
                storing.set()  # 响应已经回来，快照还没写进去
                await let_it_write.wait()
                return await original(result_id, entries)

            h.repo.snapshots.add = slow_add  # type: ignore[method-assign]
            task = await h.submit(["us"])
            runner = asyncio.create_task(h.executor.run())
            await wait_until(storing.is_set)

            await h.executor.cancel(task.id)
            let_it_write.set()
            await runner

            row = (await h.results(task.id))["us"]
            assert row.status == "SUCCESS"  # 已经拿到的页面照常保存
            assert await h.repo.snapshots.for_result(row.id)
            assert (await h.repo.tasks.get(task.id)).status == "CANCELLED"
            assert await h.repo.comparisons.list_for_task(task.id) == []  # 取消的任务不做比价
            later = await h.submit(["us"])
            await h.executor.run()
            assert h.apple.total() == 1  # 后来的任务用上了这份结果
            assert (await h.results(later.id))["us"].cache_source_id == row.id

        go(tmp_path, body)

    def test_lifecycle_cancel_while_the_task_is_starting(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            entered = asyncio.Event()
            let_it_start = asyncio.Event()
            original = h.repo.tasks.transition

            async def slow_transition(task_id, status, **changes):
                if status == "RUNNING":
                    entered.set()  # 任务已经登记，还没改成运行中
                    await let_it_start.wait()
                return await original(task_id, status, **changes)

            h.repo.tasks.transition = slow_transition  # type: ignore[method-assign]
            task = await h.submit(["us"])
            runner = asyncio.create_task(h.executor.run())
            await wait_until(entered.is_set)

            cancelled = await h.executor.cancel(task.id)
            let_it_start.set()
            await runner

            assert cancelled is not None and cancelled.status == "CANCELLED"
            assert statuses(await h.results(task.id)) == {"us": "CANCELLED"}
            assert h.apple.total() == 0 and h.gate.in_flight == 0

        go(tmp_path, body)

    def test_lifecycle_cancelling_a_finished_task_changes_nothing(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us"])
            await h.executor.run()

            finished = await h.executor.cancel(task.id)

            assert finished is not None and finished.status == "SUCCEEDED"
            assert await h.executor.cancel("task_missing") is None

        go(tmp_path, body)

    def test_lifecycle_cancel_stops_pending_evidence_requests(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release = h.apple.block(APP, "tr")
            task = await h.submit(["cn", "tr"])
            runner = asyncio.create_task(h.executor.run())

            async def not_found_is_back() -> bool:
                return (await h.results(task.id))["cn"].http_status == 404

            await wait_for(not_found_is_back)
            await h.executor.cancel(task.id)
            release.set()
            await runner

            assert statuses(await h.results(task.id)) == {"cn": "CANCELLED", "tr": "CANCELLED"}
            assert h.apple.lookup_calls == []  # 取消之后不再为 404 找佐证

        go(tmp_path, body)

    def test_lifecycle_deadline_stops_pending_evidence_requests(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            release = h.apple.block(APP, "jp")
            task = await h.submit(["cn", "jp"])
            runner = asyncio.create_task(h.executor.run())

            async def not_found_is_back() -> bool:
                return (await h.results(task.id))["cn"].http_status == 404

            await wait_for(not_found_is_back)
            await runner
            release.set()

            rows = await h.results(task.id)
            expected = ("NETWORK_ERROR", "TASK_DEADLINE_EXCEEDED")
            assert (rows["cn"].status, rows["cn"].error_code) == expected
            assert (rows["jp"].status, rows["jp"].error_code) == expected
            assert h.apple.lookup_calls == []  # 超时之后不再为 404 找佐证
            assert (await h.repo.tasks.get(task.id)).status == "FAILED"

        go(
            tmp_path,
            body,
            settings=settings(requests_per_second=1000, task_timeout_seconds=0.2),
            real=True,
        )


class TestPersistence:
    def test_persist_comparison_with_the_first_match(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()

            versions = await h.repo.comparisons.list_for_task(task.id)
            assert len(versions) == 1
            version = versions[0]
            assert (version.target_currency, version.mapping_version) == ("CNY", 0)
            assert version.fx_batch_id is not None and version.provisional is False
            batch = await h.repo.fx.load(version.fx_batch_id)
            assert batch.base_currency == "CNY"
            assert set(batch.rates) == {"USD", "GBP", "JPY"}
            items = await h.repo.comparisons.items(version.id)
            assert len(items) == 12
            assert {item.price_status for item in items} == {"VALID"}
            assert {item.match_method for item in items} == {"NORMALIZED_NAME"}
            assert {item.fx_status for item in items} == {"AVAILABLE"}
            assert all(item.converted_price is not None for item in items)
            snapshots = await h.repo.snapshots.history(APP)
            assert {snapshot.match_status for snapshot in snapshots} == {"MATCHED"}
            assert all(snapshot.product_id for snapshot in snapshots)
            products = await h.repo.products.list_for_app(APP)
            assert [product.product_key for product in products] == [
                "name:career bundle",
                "name:engineer bundle",
                "name:remove ads",
                "name:sandbox bundle",
            ]
            assert all(product.apple_product_id is None for product in products)

        go(tmp_path, body)

    def test_persist_unmatched_items(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.serve(APP, ["us"], "pokemon_us")
            h.apple.serve(APP, ["jp"], "pokemon_jp")

            task = await h.submit(["us", "jp"])
            await h.executor.run()

            unmatched = await items_of(h, task.id, product_id=None)
            assert len(unmatched) == 16  # 每个地区 10 条，只有 2 个商品在两边同名
            assert {item.price_status for item in unmatched} == {"UNMATCHED"}
            assert {item.notes[0] for item in unmatched} == {CONFLICT_REASON, SINGLETON_REASON}
            snapshots = await h.repo.snapshots.history(APP)
            left = [snapshot for snapshot in snapshots if snapshot.match_status == "UNMATCHED"]
            assert len(left) == 16 and all(snapshot.unmatched_reason for snapshot in left)
            products = await h.repo.products.list_for_app(APP)
            assert [product.product_key for product in products] == [
                "name:event bonus",
                "name:ticket",
            ]

        go(tmp_path, body)

    def test_persist_regrouping_creates_a_new_version(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
            first = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            requests = h.apple.total()
            first_items = await h.repo.comparisons.items(
                (await h.repo.comparisons.list_for_task(first.id))[0].id
            )
            leftover = next(
                item for item in first_items if item.notes and item.notes[0] == SINGLETON_REASON
            )
            assert leftover.product_id is None

            groups, _ = attach_to_product(
                EMPTY_GROUPS, [member("jp", "広告削除")], "name:remove ads"
            )
            await h.repo.products.save_group_set(APP, groups)

            second = await h.submit(["us", "gb", "jp"])
            await h.executor.run()

            assert h.apple.total() == requests  # 命中缓存，没有重新抓取
            old_version = (await h.repo.comparisons.list_for_task(first.id))[0]
            new_version = (await h.repo.comparisons.list_for_task(second.id))[0]
            assert new_version.mapping_version == 1
            again = next(
                item
                for item in await h.repo.comparisons.items(new_version.id)
                if item.snapshot_id == leftover.snapshot_id
            )
            assert again.price_status == "VALID"
            product = await h.repo.products.get_by_key(APP, "name:remove ads")
            assert again.product_id == product.id
            unchanged = next(
                item
                for item in await h.repo.comparisons.items(old_version.id)
                if item.snapshot_id == leftover.snapshot_id
            )
            assert unchanged.product_id is None
            snapshot = await h.repo.snapshots.get(leftover.snapshot_id)
            assert snapshot.match_status == "UNMATCHED"  # 首次匹配的结论不被改写

        go(tmp_path, body)

    def test_persist_missing_rates_degrade_to_partial_success(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.provider.error = ProviderError("boom")

            task = await h.submit(["us", "gb"])
            await h.executor.run()

            assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"
            items = await items_of(h, task.id)
            assert {item.price_status for item in items} == {"FX_UNAVAILABLE"}
            assert all(item.converted_price is None for item in items)
            snapshots = await h.repo.snapshots.history(APP)
            assert all(snapshot.amount is not None for snapshot in snapshots)

        go(tmp_path, body)

    def test_metrics_are_exposed(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            await h.submit(["us"])
            await h.executor.run()
            await h.submit(["us"])
            await h.executor.run()

            metrics = h.executor.metrics()
            assert set(metrics) == {
                "running_tasks",
                "queued_tasks",
                "apple_in_flight",
                "requests_started",
                "request_rate",
                "retries",
                "cooldown_remaining",
                "cache_hits",
                "cache_misses",
                "shared_fetches",
            }
            assert (
                metrics["requests_started"],
                metrics["cache_hits"],
                metrics["cache_misses"],
            ) == (1, 1, 1)
            assert metrics["apple_in_flight"] == 0

        go(tmp_path, body)
