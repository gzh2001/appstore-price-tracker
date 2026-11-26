"""验收用例（需求文档 §12.2）：用模拟的 Apple 传输层从提交任务一直走到比价结果。

覆盖 AC-03、11、12、13、16、17、21、25、27～34、36、37。HTTP 接口与前端在后续变更里实现，
这里钉住的是任务执行器与落库的行为。时间默认用虚拟时钟推进；AC-25 要实测并发与启动间隔，
用真实时钟。

只选了一个可用地区的任务没有东西可比，商品全部落在未匹配清单里（匹配规则如此），所以
要看比价结果的用例都至少选两个可用地区。
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from decimal import Decimal

import httpx
import pytest

from appstore_tracker.app_identity import parse_app_input
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.domain import PriceStatus
from appstore_tracker.matching import CONFLICT_REASON
from appstore_tracker.service.comparison import ProductComparison, RegionPrice
from db_factory import APP, catalog
from executor_factory import Harness, scenario, wait_until
from page_factory import fixture, text_pairs, with_embedded, with_names, with_prices

ENABLED = [storefront.country_code for storefront in catalog().all_enabled()]
LONG_APPS = ("1000000001", "1000000002", "1000000003")  # 三个互不相同的应用，不会合并请求
SHORT_APP = "1000000009"
REMOVE_ADS = "name:remove ads"
SIX_HOURS = 21601
GB_URL = "https://apps.apple.com/gb/app/id6475594930?l=en"
ALL_DONE = {"pending": 0, "fetching": 0, "retry_wait": 0}


def go(tmp_path, body, **options) -> None:
    scenario(tmp_path, body, **options)


def settings(**changes) -> CrawlerSettings:
    return CrawlerSettings(**changes)


def statuses(results: dict) -> dict[str, str]:
    return {code: row.status for code, row in results.items()}


def serve(h: Harness, app: str, regions: list[str]) -> None:
    """让这些地区返回 Juno 的样例页面。国区没有样例，保持 404。"""
    h.apple.serve(app, [region for region in regions if region != "cn"])


def capture_comparisons(h: Harness) -> dict[str, list[ProductComparison]]:
    """记下执行器每次比价的完整结果：全部请求地区的价格条目，包括没有快照的地区。"""
    captured: dict[str, list[ProductComparison]] = {}
    original = h.executor._compare

    async def spy(run, results):
        products = await original(run, results)
        captured[run.task.id] = products
        return products

    h.executor._compare = spy  # type: ignore[method-assign]
    return captured


def product_of(products: list[ProductComparison], product_key: str) -> ProductComparison:
    return next(product for product in products if product.product_key == product_key)


def entry_of(product: ProductComparison, region: str) -> RegionPrice:
    return next(entry for entry in product.entries if entry.region == region)


def starts_of(h: Harness) -> list[float]:
    """全部请求的启动时刻，按先后排列。"""
    return sorted(moment for moments in h.apple.starts.values() for moment in moments)


def served(h: Harness) -> list[tuple[str, str]]:
    """按发出顺序列出（应用, 地区）。"""
    parsed = [parse_app_input(str(request.url)) for request in h.apple.requests]
    return [(ref.app_id, ref.country_code) for ref in parsed]


def spaced(moments: list[float], interval: float, tolerance: float = 0.0) -> bool:
    return all(
        later - earlier >= interval - tolerance
        for earlier, later in zip(moments, moments[1:], strict=False)
    )


async def items_of(h: Harness, task_id: str, **filters) -> list:
    versions = await h.repo.comparisons.list_for_task(task_id)
    rows = await h.repo.comparisons.items(versions[0].id)
    return [
        row for row in rows if all(getattr(row, key) == value for key, value in filters.items())
    ]


async def item_priced(h: Harness, task_id: str, raw_price: str):
    """这次比价里原始价格文本是 ``raw_price`` 的那条条目。"""
    for row in await items_of(h, task_id):
        if (await h.repo.snapshots.get(row.snapshot_id)).raw_price == raw_price:
            return row
    raise AssertionError(f"没有找到价格为 {raw_price} 的比价条目")


@dataclass
class InFlight:
    """闸门自己记下的在途请求数峰值：全局的，以及每个任务的。"""

    overall: int = 0
    per_task: dict[str, int] = field(default_factory=dict)


def track_in_flight(h: Harness) -> InFlight:
    peaks = InFlight()
    original = h.gate.acquire

    async def acquire(task_id: str, **options) -> None:
        await original(task_id, **options)
        peaks.overall = max(peaks.overall, h.gate.in_flight)
        peaks.per_task[task_id] = max(peaks.per_task.get(task_id, 0), h.gate.in_flight_for(task_id))

    h.gate.acquire = acquire  # type: ignore[method-assign]
    return peaks


# ---------------------------------------------------------------- 提交与调度


def test_ac_03_the_region_set_is_frozen_and_the_task_id_is_returned(tmp_path) -> None:
    async def body(h: Harness) -> None:
        task = await h.submit(["US", "tr", "gb", "tr", " "])

        assert re.fullmatch(r"task_[0-9a-f]{16}", task.id)
        assert (task.status, task.requested_regions) == ("QUEUED", ["gb", "tr", "us"])
        assert statuses(await h.results(task.id)) == {
            "gb": "PENDING",
            "tr": "PENDING",
            "us": "PENDING",
        }

        everything = await h.submit(ENABLED)  # 全部启用地区

        assert everything.id != task.id
        assert everything.requested_regions == ENABLED
        await h.executor.run()

        rows = await h.results(everything.id)
        assert set(rows) == set(ENABLED)
        assert (await h.repo.tasks.get(everything.id)).status == "SUCCEEDED"
        assert h.apple.total() == len(ENABLED)  # 其中三个地区命中前一个任务的缓存

    go(tmp_path, body)


def test_ac_21_parallel_tasks_stay_within_the_concurrency_and_rate_limits(tmp_path) -> None:
    async def body(h: Harness) -> None:
        regions = ENABLED[:6]
        for app in LONG_APPS:
            serve(h, app, regions)
        peaks = track_in_flight(h)

        tasks = [await h.submit(regions, app=app) for app in LONG_APPS]
        await h.executor.run()

        assert peaks.overall <= h.settings.global_concurrency
        assert all(peak <= h.settings.per_task_concurrency for peak in peaks.per_task.values())
        assert spaced(starts_of(h), 0.5)  # 默认每秒 2 次：相邻启动至少间隔 500 毫秒
        assert h.executor.metrics()["request_rate"] <= h.settings.requests_per_second
        assert {(await h.repo.tasks.get(task.id)).status for task in tasks} == {"SUCCEEDED"}

    go(tmp_path, body)


def test_ac_25_three_large_scans_respect_the_limits_and_do_not_starve_a_small_one(tmp_path) -> None:
    # 真实时钟下把默认的 500 毫秒缩短到 50 毫秒以控制用时；默认间隔由 AC-21 用虚拟时钟验证。
    # 响应耗时 300 毫秒，是启动间隔的 6 倍，所以全局上限（5）会真正被顶到。
    # 计时容差 5 毫秒：从闸门放行到模拟传输层收到请求，事件循环还有一次调度
    interval, tolerance = 0.05, 0.005

    async def body(h: Harness) -> None:
        regions = ENABLED[:20]
        for app in LONG_APPS:
            serve(h, app, regions)
        h.apple.serve(SHORT_APP, ["us"])
        peaks = track_in_flight(h)

        tasks = [await h.submit(regions, app=app) for app in LONG_APPS]
        small = await h.submit(["us"], app=SHORT_APP)
        await h.executor.run()

        assert len(h.apple.requests) == 3 * 20 + 1
        assert peaks.overall == 5  # 全局上限被顶到了，也没有被突破
        assert set(peaks.per_task) == {task.id for task in tasks} | {small.id}
        assert max(peaks.per_task.values()) == 3  # 任务级上限同样如此
        assert all(peak <= 3 for peak in peaks.per_task.values())
        assert spaced(starts_of(h), interval, tolerance)
        assert served(h).index((SHORT_APP, "us")) < 20  # 没有等大任务扫完才轮到它
        finished = {(await h.repo.tasks.get(task.id)).status for task in tasks}
        assert finished == {"SUCCEEDED"}
        assert (await h.repo.tasks.get(small.id)).status == "SUCCEEDED"
        assert h.gate.in_flight == 0

    go(
        tmp_path,
        body,
        settings=settings(max_active_tasks=4, requests_per_second=1 / interval),
        real=True,
        hold=0.3,  # 比启动间隔的 5 倍还长，全局上限才会被顶到
    )


# ---------------------------------------------------------------- 异常与判定


def test_ac_11_a_timed_out_region_leaves_the_others_comparable(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.respond(APP, "us", httpx.ReadTimeout("slow"))
        comparisons = capture_comparisons(h)

        task = await h.submit(["us", "gb", "jp"])
        await h.executor.run()

        stored = await h.repo.tasks.get(task.id)
        assert (stored.status, stored.result_status) == ("PARTIAL_SUCCESS", None)
        assert (await h.results(task.id))["us"].status == "NETWORK_ERROR"
        assert len(await items_of(h, task.id, price_status="VALID")) == 8  # 另外两个地区照常可比
        remove_ads = product_of(comparisons[task.id], REMOVE_ADS)
        assert {e.region for e in remove_ads.entries if e.status is PriceStatus.VALID} == {
            "gb",
            "jp",
        }
        assert entry_of(remove_ads, "us").converted is None  # 不填零

    go(tmp_path, body, settings=settings(max_retries=0))


def test_ac_12_rate_limit_access_denied_not_found_and_redirect_are_told_apart(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.respond(APP, "us", httpx.Response(429, headers={"Retry-After": "30"}))
        h.apple.respond(APP, "gb", httpx.Response(403))
        h.apple.respond(APP, "jp", httpx.Response(301, headers={"Location": GB_URL}))

        task = await h.submit(["us", "gb", "cn", "jp", "tr"])
        await h.executor.run()

        rows = await h.results(task.id)
        first, second = h.apple.starts[(APP, "us")]
        assert (rows["us"].status, rows["us"].attempts) == ("SUCCESS", 2)  # 限流：等够了再重试
        later = [moment for moment in starts_of(h) if moment > first]
        assert later == [second] and second - first >= 30  # 全局冷却：期间没有别的请求启动
        assert (rows["gb"].status, rows["gb"].attempts) == ("ACCESS_DENIED", 1)  # 不重试
        assert h.apple.count(APP, "gb") == 1
        assert (rows["cn"].status, rows["cn"].evidence_type) == ("UNAVAILABLE", "OTHER_REGION_OK")
        assert h.apple.lookup_calls == []  # 有别的地区可用，不需要再找佐证
        assert (rows["jp"].status, rows["jp"].final_url) == ("REGION_MISMATCH", GB_URL)
        assert rows["tr"].status == "SUCCESS"
        assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"
        assert h.executor.metrics()["retries"] == 1

    go(tmp_path, body)


def test_ac_13_a_changed_page_is_a_parse_error_not_an_empty_catalogue(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.serve(APP, ["us"], "broken_structure")
        comparisons = capture_comparisons(h)

        task = await h.submit(["us", "gb", "jp"])
        await h.executor.run()

        us = (await h.results(task.id))["us"]
        assert us.status == "PARSE_ERROR"  # 不当成“没有内购”
        assert us.cache_expires_at is None  # 解析不了的结果不进缓存
        assert await h.repo.snapshots.for_result(us.id) == []
        stored = await h.repo.tasks.get(task.id)
        assert (stored.status, stored.result_status) == ("PARTIAL_SUCCESS", None)
        remove_ads = product_of(comparisons[task.id], REMOVE_ADS)
        assert entry_of(remove_ads, "us").status is PriceStatus.PARSE_ERROR
        assert entry_of(remove_ads, "gb").status is PriceStatus.VALID
        assert len(await items_of(h, task.id, price_status="VALID")) == 8

    go(tmp_path, body)


def test_ac_16_a_repeated_query_hits_the_cache_and_adds_no_price_points(tmp_path) -> None:
    async def body(h: Harness) -> None:
        first = await h.submit(["us", "gb"])
        await h.executor.run()
        before = await h.results(first.id)
        points = {row.id for row in await h.repo.snapshots.history(APP)}

        second = await h.submit(["gb", "us"])
        await h.executor.run()
        after = await h.results(second.id)

        assert h.apple.total() == 2
        for code in ("gb", "us"):
            assert after[code].fetched_at == before[code].fetched_at  # 原来的采集时间
            assert after[code].cache_source_id == before[code].id
        assert {row.id for row in await h.repo.snapshots.history(APP)} == points
        assert (await h.repo.tasks.get(second.id)).status == "SUCCEEDED"
        assert len(await h.repo.comparisons.list_for_task(second.id)) == 1

    go(tmp_path, body)


def test_ac_27_a_rate_limit_cools_everything_down_without_holding_a_permit(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.respond(APP, "us", httpx.Response(429, headers={"Retry-After": "30"}))
        in_flight_while_waiting: list[int] = []
        original = h.repo.results.update

        async def update(result_id, **changes):
            if changes.get("status") == "RETRY_WAIT":
                in_flight_while_waiting.append(h.gate.in_flight)
            return await original(result_id, **changes)

        h.repo.results.update = update  # type: ignore[method-assign]
        task = await h.submit(["us", "gb", "jp"])
        await h.executor.run()

        rows = await h.results(task.id)
        first, second = h.apple.starts[(APP, "us")]
        assert in_flight_while_waiting == [0]  # 退避期间不占在途许可
        assert second - first >= 30
        assert spaced(starts_of(h), 0.5)  # 重试同样经过闸门、计入速率
        assert (rows["us"].status, rows["us"].attempts) == ("SUCCESS", 2)
        assert h.gate.started == 4
        assert (await h.repo.tasks.get(task.id)).status == "SUCCEEDED"

    go(tmp_path, body)


def test_ac_27_a_rate_limit_beyond_the_task_budget_ends_that_region(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.respond(APP, "us", httpx.Response(429, headers={"Retry-After": "600"}))

        task = await h.submit(["gb", "jp", "us"])
        await h.executor.run()

        rows = await h.results(task.id)
        assert (rows["us"].status, rows["us"].attempts) == ("RATE_LIMITED", 1)
        assert h.apple.count(APP, "us") == 1  # 等不起 600 秒，不再重试
        assert rows["us"].cache_expires_at is None
        assert (rows["gb"].status, rows["jp"].status) == ("SUCCESS", "SUCCESS")
        assert (await h.repo.tasks.get(task.id)).status == "PARTIAL_SUCCESS"

    go(tmp_path, body, settings=settings(task_timeout_seconds=10))


def test_ac_28_failures_cancels_and_timeouts_release_everything(tmp_path) -> None:
    async def body(h: Harness) -> None:
        # 请求异常
        h.apple.respond(APP, "us", httpx.Response(500))

        failed = await h.submit(["us", "gb", "jp"])
        await h.executor.run()

        assert (await h.repo.tasks.get(failed.id)).status == "PARTIAL_SUCCESS"
        assert len(await items_of(h, failed.id, price_status="VALID")) == 8  # 另外两个地区

        # 取消
        held = asyncio.Event()
        h.apple.respond(APP, "tr", held)

        cancelling = await h.submit(["gb", "tr"])
        runner = asyncio.create_task(h.executor.run())
        await wait_until(lambda: h.apple.in_flight == 1)
        await h.executor.cancel(cancelling.id)
        sent = h.apple.total()
        held.set()
        await runner

        rows = await h.results(cancelling.id)
        assert (rows["gb"].status, rows["tr"].status) == ("SUCCESS", "CANCELLED")
        assert h.apple.total() == sent
        assert (await h.repo.tasks.get(cancelling.id)).status == "CANCELLED"

        # 超时
        stuck = asyncio.Event()
        h.apple.respond(APP, "kr", stuck)

        late = await h.submit(["de", "kr"])
        await h.executor.run()
        stuck.set()

        rows = await h.results(late.id)
        assert rows["de"].status == "SUCCESS"
        assert (rows["kr"].status, rows["kr"].error_code) == (
            "NETWORK_ERROR",
            "TASK_DEADLINE_EXCEEDED",
        )
        assert (await h.repo.tasks.get(late.id)).status == "PARTIAL_SUCCESS"

        # 许可、队列与地区容量全部释放，执行器没有死锁
        metrics = h.executor.metrics()
        assert (metrics["running_tasks"], metrics["queued_tasks"]) == (0, 0)
        assert (metrics["apple_in_flight"], h.gate._per_task) == (0, {})

        fresh = await h.submit(["us", "gb", "jp", "kr", "tr", "my", "ph", "in"])  # 用满地区容量
        await h.executor.run()

        assert (await h.repo.tasks.get(fresh.id)).status == "SUCCEEDED"
        assert h.gate.in_flight == 0 and h.gate._per_task == {}

    go(
        tmp_path,
        body,
        settings=settings(
            max_retries=0,
            requests_per_second=1000,
            task_timeout_seconds=1,  # 够正常任务用，卡住的请求等不了这么久
            max_pending_regions=8,
        ),
        real=True,
    )


# ---------------------------------------------------------------- 不可用与缓存


def test_ac_29_a_confirmed_unavailable_region_is_left_out_of_the_ranking(tmp_path) -> None:
    async def body(h: Harness) -> None:
        comparisons = capture_comparisons(h)

        task = await h.submit(["cn", "tr", "us"])
        await h.executor.run()

        rows = await h.results(task.id)
        cn = rows["cn"]
        assert (cn.status, cn.evidence_type) == ("UNAVAILABLE", "OTHER_REGION_OK")
        assert (await h.repo.tasks.get(task.id)).status == "SUCCEEDED"  # 国区不计失败
        assert await h.repo.snapshots.for_result(cn.id) == []
        items = await items_of(h, task.id)
        assert len(items) == 8 and {item.price_status for item in items} == {"VALID"}
        for product in comparisons[task.id]:
            entry = entry_of(product, "cn")
            assert entry.status is PriceStatus.APP_UNAVAILABLE  # 不进入排名，价格为 null
            assert entry.converted is None and entry.local_amount is None
            assert {e.region for e in product.entries if e.is_lowest} <= {"tr", "us"}

    go(tmp_path, body)


def test_ac_30_a_plain_404_without_evidence_is_unknown_and_not_cached(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.lookups.clear()  # Lookup 也查不到这个应用：没有任何佐证

        task = await h.submit(["cn"])
        await h.executor.run()

        cn = (await h.results(task.id))["cn"]
        assert cn.status == "AVAILABILITY_UNKNOWN"
        assert cn.cache_expires_at is None  # 不写“未上架”的负缓存
        assert await h.repo.comparisons.list_for_task(task.id) == []  # 没有借用别的地区的价格
        assert (await h.repo.tasks.get(task.id)).status == "FAILED"

        h.apple.lookups[(APP, "au")] = 1  # 佐证有了，下一次重新验证
        again = await h.submit(["cn"])
        await h.executor.run()

        assert h.apple.count(APP, "cn") == 2
        assert (await h.results(again.id))["cn"].status == "UNAVAILABLE"

    go(tmp_path, body)


def test_ac_30_a_redirect_to_another_region_is_a_mismatch(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.respond(APP, "cn", httpx.Response(301, headers={"Location": GB_URL}))

        task = await h.submit(["cn", "gb"])
        await h.executor.run()

        cn = (await h.results(task.id))["cn"]
        assert (cn.status, cn.final_url) == ("REGION_MISMATCH", GB_URL)
        assert cn.cache_expires_at is None
        assert await h.repo.snapshots.for_result(cn.id) == []
        assert h.apple.count(APP, "gb") == 1  # 跳转目标没有被请求
        assert await h.executor.recheck(task.id) is None  # 不是“确认不可用”，无可重新检查

        await h.submit(["cn", "gb"])
        await h.executor.run()

        assert h.apple.count(APP, "cn") == 2  # 没有缓存，照样重新请求
        assert h.apple.count(APP, "gb") == 1

    go(tmp_path, body)


def test_ac_31_missing_ambiguous_and_partly_parsed_items_are_not_called_unavailable(
    tmp_path,
) -> None:
    async def body(h: Harness) -> None:
        def drop_price(data: dict) -> None:
            pair = next(pair for pair in text_pairs(data) if pair["leadingText"] == "Remove Ads")
            pair["trailingText"] = ""

        # 部分解析、未列出、匹配歧义（两个商品都叫 Remove Ads）
        h.apple.pages[(APP, "jp")] = with_embedded(fixture("juno_jp"), drop_price)
        h.apple.pages[(APP, "kr")] = with_prices(fixture("juno_kr"), {"Remove Ads": None})
        h.apple.pages[(APP, "us")] = with_names(
            fixture("juno_us"), {"Engineer Bundle": "Remove Ads"}
        )
        comparisons = capture_comparisons(h)

        juno = await h.submit(["us", "gb", "jp", "kr", "tr", "de"])
        await h.executor.run()

        rows = await h.results(juno.id)
        assert (rows["jp"].status, rows["kr"].status, rows["us"].status) == (
            "PARTIAL_PARSE",
            "SUCCESS",
            "SUCCESS",
        )
        assert (await h.repo.tasks.get(juno.id)).status == "SUCCEEDED"  # 应用可用，不是不可购买
        remove_ads = product_of(comparisons[juno.id], REMOVE_ADS)
        assert entry_of(remove_ads, "jp").status is PriceStatus.UNKNOWN  # 部分解析：无法确认
        assert entry_of(remove_ads, "kr").status is PriceStatus.PRODUCT_NOT_LISTED
        assert entry_of(remove_ads, "us").status is PriceStatus.UNMATCHED  # 匹配歧义
        assert entry_of(remove_ads, "gb").status is PriceStatus.VALID
        ambiguous = await items_of(h, juno.id, product_id=None)
        assert len(ambiguous) == 2  # 美区两个同名的条目都不合并
        assert {item.notes[0] for item in ambiguous} == {CONFLICT_REASON}

    go(tmp_path, body)


def test_ac_32_regions_that_are_all_unavailable_give_a_successful_empty_task(tmp_path) -> None:
    async def body(h: Harness) -> None:
        app = LONG_APPS[0]  # 没有给它准备任何页面：所有地区都是 404
        h.apple.lookups.update({(app, "cn"): 0, (app, "hk"): 0, (app, "au"): 1})

        task = await h.submit(["cn", "hk"], app=app)
        await h.executor.run()

        rows = await h.results(task.id)
        stored = await h.repo.tasks.get(task.id)
        assert {row.status for row in rows.values()} == {"UNAVAILABLE"}
        assert {row.evidence_type for row in rows.values()} == {"ITUNES_LOOKUP"}
        assert (stored.status, stored.result_status) == ("SUCCEEDED", "NO_COMPARABLE_PRICES")
        assert await h.executor.progress(task.id) == {**ALL_DONE, "completed": 2}
        assert set(rows) == {"cn", "hk"}  # 地区清单保留
        assert await h.repo.comparisons.list_for_task(task.id) == []  # 空排名
        assert h.provider.calls == []  # 没有汇率，也就没有汇总
        lookups = sorted(h.apple.lookup_calls)
        assert lookups == sorted([(app, "cn"), (app, "hk"), (app, "au")])  # 参照地区只查一次

    go(tmp_path, body)


def test_ac_33_the_negative_cache_keeps_its_time_until_it_expires_or_is_forced(tmp_path) -> None:
    async def body(h: Harness) -> None:
        comparisons = capture_comparisons(h)
        first = await h.submit(["cn", "us"])
        await h.executor.run()
        checked = (await h.results(first.id))["cn"]
        assert checked.status == "UNAVAILABLE"

        # 命中：保留检查时间，没有外部请求
        hit = await h.submit(["cn", "us"])
        await h.executor.run()
        again = (await h.results(hit.id))["cn"]
        assert (again.status, again.fetched_at) == ("UNAVAILABLE", checked.fetched_at)
        assert again.cache_expires_at == checked.cache_expires_at
        assert h.apple.count(APP, "cn") == 1

        # 强制刷新：缓存还在有效期内也重新验证
        forced = await h.executor.recheck(hit.id)
        await h.executor.run()

        assert h.apple.count(APP, "cn") == 2
        assert (await h.results(forced.id))["cn"].status == "UNAVAILABLE"

        # 到期：重新验证，恢复上架（页面换成人民币标价）后正常入榜
        await h.time.sleep(SIX_HOURS)
        back = with_prices(
            fixture("juno_us"),
            {
                "Engineer Bundle": "¥8.00",
                "Sandbox Bundle": "¥22.00",
                "Remove Ads": "¥12.00",
                "Career Bundle": "¥33.00",
            },
        )
        h.apple.pages[(APP, "cn")] = back
        expired = await h.submit(["cn", "us"])
        await h.executor.run()

        assert h.apple.count(APP, "cn") == 3
        assert (await h.results(expired.id))["cn"].status == "SUCCESS"
        remove_ads = product_of(comparisons[expired.id], REMOVE_ADS)
        assert entry_of(remove_ads, "cn").status is PriceStatus.VALID
        assert entry_of(remove_ads, "cn").converted == Decimal("12")

    go(tmp_path, body)


@pytest.mark.parametrize(
    "failure, expected",
    [
        (httpx.Response(403), "ACCESS_DENIED"),
        (httpx.Response(429, headers={"Retry-After": "5"}), "RATE_LIMITED"),
        (httpx.ConnectError("boom"), "NETWORK_ERROR"),
    ],
)
def test_ac_37_errors_while_revalidating_do_not_touch_the_negative_cache(
    tmp_path, failure, expected
) -> None:
    async def body(h: Harness) -> None:
        def verdict(row) -> tuple:
            return (row.status, row.fetched_at, row.cache_expires_at, row.availability_reason)

        first = await h.submit(["cn", "us"])
        await h.executor.run()
        original = (await h.results(first.id))["cn"]
        assert original.status == "UNAVAILABLE"

        h.apple.respond(APP, "cn", failure)
        forced = await h.executor.recheck(first.id)
        await h.executor.run()

        checked = (await h.results(forced.id))["cn"]
        assert (checked.status, checked.cache_expires_at) == (expected, None)  # 错误不是未上架
        assert verdict((await h.results(first.id))["cn"]) == verdict(original)  # 判定时间没被刷新

        third = await h.submit(["cn", "us"])
        await h.executor.run()

        assert h.apple.count(APP, "cn") == 2  # 仍然命中原来的负缓存
        assert (await h.results(third.id))["cn"].fetched_at == original.fetched_at

    go(tmp_path, body, settings=settings(max_retries=0))


# ---------------------------------------------------------------- 生命周期


def test_ac_17_reloading_keeps_the_task_and_its_result(tmp_path) -> None:
    async def body(h: Harness) -> None:
        task = await h.submit(["us", "gb"])
        await h.executor.run()

        reloaded = Harness(tmp_path)  # 同一个库、新的执行器实例：页面刷新后服务端重新读取
        try:
            assert await reloaded.executor.recover() == 0  # 已结束的任务不受影响
            found = await reloaded.repo.tasks.get(task.id)
            assert (found.status, found.requested_regions) == ("SUCCEEDED", ["gb", "us"])
            assert await reloaded.executor.progress(task.id) == {**ALL_DONE, "completed": 2}
            assert len(await items_of(reloaded, task.id)) == 8
        finally:
            await reloaded.close()

    go(tmp_path, body)


def test_ac_17_cancelling_stops_new_requests_and_retry_keeps_the_old_task(tmp_path) -> None:
    async def body(h: Harness) -> None:
        held = asyncio.Event()
        h.apple.respond(APP, "tr", held)

        task = await h.submit(["gb", "jp", "tr"])
        runner = asyncio.create_task(h.executor.run())
        await wait_until(lambda: h.apple.in_flight == 1 and h.apple.total() == 3)
        await h.executor.cancel(task.id)
        sent = h.apple.total()
        held.set()
        await runner

        assert h.apple.total() == sent  # 取消之后没有新的请求
        kept = {"gb": "SUCCESS", "jp": "SUCCESS", "tr": "CANCELLED"}
        rows = await h.results(task.id)
        assert statuses(rows) == kept
        assert len(await h.repo.snapshots.for_result(rows["gb"].id)) == 4  # 已完成地区的结果保留

        again = await h.executor.retry(task.id)

        assert (again.parent_task_id, again.requested_regions) == (task.id, ["tr"])
        await h.executor.run()
        assert (await h.repo.tasks.get(again.id)).status == "SUCCEEDED"
        assert (await h.repo.tasks.get(task.id)).status == "CANCELLED"  # 旧任务原样保留
        assert statuses(await h.results(task.id)) == kept

    go(tmp_path, body)


def test_ac_34_two_tasks_share_one_fetch_and_convert_independently(tmp_path) -> None:
    async def body(h: Harness) -> None:
        release = h.apple.block(APP, "us")
        first = await h.submit(["us", "gb"], target_currency="CNY")
        second = await h.submit(["us", "gb"], target_currency="USD")
        runner = asyncio.create_task(h.executor.run())
        await wait_until(lambda: h.apple.in_flight == 1 and h.apple.total() == 2)
        await asyncio.sleep(0.02)  # 让第二个任务也加入这次抓取
        release.set()
        await runner

        assert (h.apple.count(APP, "us"), h.apple.count(APP, "gb")) == (1, 1)  # 共享在途抓取
        for task, currency, converted in (
            (first, "CNY", Decimal("0.199")),
            (second, "USD", Decimal("1.99")),
        ):
            stored = await h.repo.tasks.get(task.id)
            assert stored.status == "SUCCEEDED"
            (version,) = await h.repo.comparisons.list_for_task(task.id)
            batch = await h.repo.fx.load(version.fx_batch_id)
            assert (version.target_currency, batch.base_currency) == (currency, currency)
            item = await item_priced(h, task.id, "$1.99")  # 各自独立换算
            assert item.converted_price == converted

    go(tmp_path, body)


def test_ac_34_cancelling_one_task_leaves_the_other_subscribed(tmp_path) -> None:
    async def body(h: Harness) -> None:
        release = h.apple.block(APP, "us")
        first = await h.submit(["us", "gb"], target_currency="CNY")
        second = await h.submit(["us", "gb"], target_currency="USD")
        runner = asyncio.create_task(h.executor.run())
        await wait_until(lambda: h.apple.in_flight == 1 and h.apple.total() == 2)
        await asyncio.sleep(0.02)  # 让第二个任务也加入这次抓取
        await h.executor.cancel(first.id)
        release.set()
        await runner

        assert h.apple.count(APP, "us") == 1
        assert (await h.repo.tasks.get(first.id)).status == "CANCELLED"
        assert await h.repo.comparisons.list_for_task(first.id) == []
        assert (await h.repo.tasks.get(second.id)).status == "SUCCEEDED"
        (version,) = await h.repo.comparisons.list_for_task(second.id)
        assert (await h.repo.fx.load(version.fx_batch_id)).base_currency == "USD"
        assert (await item_priced(h, second.id, "$1.99")).converted_price == Decimal("1.99")

    go(tmp_path, body)


def test_ac_36_an_unavailable_input_region_does_not_stop_the_task(tmp_path) -> None:
    async def body(h: Harness) -> None:
        comparisons = capture_comparisons(h)

        task = await h.submit(["cn", "us", "gb"])  # 输入的是国区链接，另外选了美区、英区
        await h.executor.run()

        stored = await h.repo.tasks.get(task.id)
        assert stored.status == "SUCCEEDED"
        assert (await h.repo.apps.get(APP)).name == "Juno: New Origins"  # 元数据来自成功的地区
        items = await items_of(h, task.id)
        assert len(items) == 8 and {item.price_status for item in items} == {"VALID"}
        remove_ads = product_of(comparisons[task.id], REMOVE_ADS)
        assert entry_of(remove_ads, "us").converted is not None  # 价格来自成功的地区
        assert entry_of(remove_ads, "cn").converted is None

    go(tmp_path, body)
