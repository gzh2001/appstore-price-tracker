"""导出前端测试用的固定响应：用接口测试的脚手架跑出各接口的真实响应，写成 JSON。

前端的组件测试与端到端测试不触网，面对的是这里的固定响应。响应由真实的接口生成，
所以字段、状态与错误信封都和线上的一致；接口变了就重新导出一份。

在仓库根目录执行：

    uv run --project backend python backend/scripts/export_frontend_fixtures.py <输出目录>

不访问 Apple：页面用测试里的样例，汇率提供方是假的，数据库建在临时目录里。
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND / "tests"))

from api_factory import BASE, ApiHarness  # noqa: E402
from appstore_tracker.config import CrawlerSettings  # noqa: E402
from db_factory import APP  # noqa: E402
from page_factory import fixture, with_names  # noqa: E402

REMOVE_ADS = "name:remove ads"
REGIONS = ["us", "gb", "jp", "kr", "cn", "tr"]


class Exporter:
    def __init__(self, output: Path) -> None:
        self.output = output

    def json(self, name: str, data: object) -> dict:
        (self.output / f"{name}.json").write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        return data  # type: ignore[return-value]

    def text(self, name: str, text: str) -> None:
        (self.output / f"{name}.txt").write_text(text, encoding="utf-8", newline="\n")


async def wait_for(h: ApiHarness, condition: Callable[[], Awaitable[bool]]) -> None:
    """等一个异步条件成立（真实时间轮询）。"""
    import time

    deadline = time.perf_counter() + 10
    while not await condition():
        if time.perf_counter() > deadline:
            raise AssertionError("等待的条件没有在限定时间内成立")
        await asyncio.sleep(0.001)


async def status_of(h: ApiHarness, task_id: str, code: str) -> str:
    rows = await h.repo.results.list_for_task(task_id)
    return next(row.status for row in rows if row.country_code == code)


async def export_main_task(out: Exporter, folder: Path) -> None:
    """主场景：六个地区，成功、缺汇率、未匹配、失败、不可用各种状态都有。"""
    h = ApiHarness(
        folder / "main", crawler=CrawlerSettings(max_active_tasks=1, max_retries=0)
    )
    try:
        await h.prepare()
        out.json("storefronts", (await h.get(f"{BASE}/storefronts")).json())
        out.json("currencies", (await h.get(f"{BASE}/currencies")).json())

        h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
        h.provider.omit = ("GBP",)  # 没有英镑汇率
        h.apple.respond(APP, "kr", httpx.Response(500))
        await h.start()

        release = h.apple.block(APP, "tr")
        created = await h.create(REGIONS)
        out.json("task-created", created.json())
        task_id = created.json()["task_id"]

        queued = await h.create(["de"])  # 主任务在跑，这一个只能排队
        out.json("task-queued", (await h.get(f"{BASE}/tasks/{queued.json()['task_id']}")).json())

        async def only_tr_in_flight() -> bool:
            return await status_of(h, task_id, "kr") == "NETWORK_ERROR" and h.apple.in_flight == 1

        await wait_for(h, only_tr_in_flight)
        out.json("task-running", (await h.get(f"{BASE}/tasks/{task_id}")).json())
        out.json(
            "regions-running", (await h.get(f"{BASE}/tasks/{task_id}/regions")).json()
        )
        release.set()
        out.json("task-finished", await h.wait_until_finished(task_id))
        await h.wait_until_finished(queued.json()["task_id"])

        products = out.json("products", (await h.get(f"{BASE}/tasks/{task_id}/products")).json())
        product_id = next(p["id"] for p in products["products"] if p["key"] == REMOVE_ADS)
        comparison = f"{BASE}/tasks/{task_id}/comparison?product_id={product_id}&page_size=200"
        out.json("comparison", (await h.get(comparison)).json())
        out.json("comparison-baseline-cn", (await h.get(f"{comparison}&baseline_region=cn")).json())
        # 基准地区可用：美区是最低价，土区接近最高价
        out.json("comparison-baseline-us", (await h.get(f"{comparison}&baseline_region=us")).json())
        out.json("comparison-baseline-tr", (await h.get(f"{comparison}&baseline_region=tr")).json())
        out.json("matrix", (await h.get(f"{BASE}/tasks/{task_id}/matrix")).json())
        out.json("unmatched", (await h.get(f"{BASE}/tasks/{task_id}/unmatched")).json())
        out.json("app", (await h.get(f"{BASE}/apps/{APP}")).json())
        mappings = f"{BASE}/apps/{APP}/mappings"
        out.json("mappings", (await h.get(mappings)).json())
        out.json(
            "exchange-rates",
            (await h.get(f"{BASE}/exchange-rates?base=CNY&currencies=GBP,JPY,USD,KRW,TRY")).json(),
        )
        export = f"{BASE}/tasks/{task_id}/export?product_id={product_id}"
        out.json("export", (await h.get(f"{export}&format=json")).json())
        out.text("export", (await h.get(f"{export}&format=csv")).text)
        out.json("task-list", (await h.get(f"{BASE}/tasks?page_size=20")).json())
        out.json(
            "regions-final", (await h.get(f"{BASE}/tasks/{task_id}/regions")).json()
        )
        out.json("retry", (await h.post(f"{BASE}/tasks/{task_id}/retry")).json())
        out.json("recheck", (await h.post(f"{BASE}/tasks/{task_id}/recheck")).json())

        # 人工分组：把日区的条目并入 Remove Ads，再重新归并
        out.json(
            "mappings-after",
            (
                await h.put(
                    mappings,
                    json={
                        "groups": [
                            {
                                "members": [{"region": "jp", "name": "広告削除"}],
                                "target": REMOVE_ADS,
                            }
                        ]
                    },
                )
            ).json(),
        )
        out.json("recompare", (await h.post(f"{BASE}/tasks/{task_id}/recompare")).json())
        out.json("products-after", (await h.get(f"{BASE}/tasks/{task_id}/products")).json())
        out.json("comparison-after", (await h.get(comparison)).json())
        out.json("unmatched-after", (await h.get(f"{BASE}/tasks/{task_id}/unmatched")).json())
        out.json("matrix-after", (await h.get(f"{BASE}/tasks/{task_id}/matrix")).json())

        # 换算到美元：不重新抓取
        task = f"{BASE}/tasks/{task_id}"
        converted = await h.post(f"{task}/conversions", json={"target_currency": "USD"})
        out.json("conversion", converted.json())
        out.json("products-after-conversion", (await h.get(f"{task}/products")).json())
        out.json("comparison-after-conversion", (await h.get(comparison)).json())
        rates = f"{BASE}/exchange-rates?base=USD&currencies=GBP,JPY,KRW,TRY"
        out.json("exchange-rates-after-conversion", (await h.get(rates)).json())
    finally:
        await h.close()


async def export_unavailable(out: Exporter, folder: Path) -> None:
    """所选地区全部确认不可用：任务成功结束，但没有可比的结果。"""
    h = ApiHarness(folder / "unavailable")
    try:
        await h.prepare()
        h.apple.lookups[(APP, "au")] = 1
        await h.start()
        task_id = await h.scan(["cn"])
        out.json("task-unavailable", (await h.get(f"{BASE}/tasks/{task_id}")).json())
        out.json("regions-unavailable", (await h.get(f"{BASE}/tasks/{task_id}/regions")).json())
        listing = await h.get(f"{BASE}/tasks/{task_id}/export?format=csv")
        out.text("export-unavailable", listing.text)
    finally:
        await h.close()


async def export_errors(out: Exporter, folder: Path) -> None:
    """容量不足（队列已满）与各种被拒绝的请求。"""
    h = ApiHarness(folder / "errors", crawler=CrawlerSettings(max_queued_tasks=0))
    try:
        await h.prepare()
        refused = await h.create(["us"])
        out.json(
            "error-queue-full",
            {
                "status": refused.status_code,
                "retry_after": refused.headers.get("Retry-After"),
                **refused.json(),
            },
        )
        bad_app = await h.create(["us"], app="javascript:alert(1)")
        out.json("error-invalid-app", {"status": bad_app.status_code, **bad_app.json()})
        missing = await h.get(f"{BASE}/tasks/task_missing")
        out.json("error-task-not-found", {"status": missing.status_code, **missing.json()})
        # 目标商品不存在：保存人工分组被拒绝
        nonexistent = {"members": [{"region": "us", "name": "A"}], "target": "name:nope"}
        conflict = await h.post(f"{BASE}/apps/{APP}/mappings", json={"groups": [nonexistent]})
        out.json("error-app-not-found", {"status": conflict.status_code, **conflict.json()})
    finally:
        await h.close()


async def export_mapping_conflict(out: Exporter, folder: Path) -> None:
    """保存人工分组被拒绝：同一条目出现在两个分组里。"""
    h = ApiHarness(folder / "mapping")
    try:
        await h.prepare()
        await h.start()
        await h.scan(["us", "gb"])
        refused = await h.put(
            f"{BASE}/apps/{APP}/mappings",
            json={
                "groups": [
                    {"members": [{"region": "us", "name": "Remove Ads"}], "target": REMOVE_ADS},
                    {"members": [{"region": "us", "name": "Remove Ads"}]},
                ]
            },
        )
        out.json("error-mapping-invalid", {"status": refused.status_code, **refused.json()})
    finally:
        await h.close()


async def main(output: Path) -> None:
    output.mkdir(parents=True, exist_ok=True)
    out = Exporter(output)
    with tempfile.TemporaryDirectory() as folder:
        await export_main_task(out, Path(folder))
        await export_unavailable(out, Path(folder))
        await export_errors(out, Path(folder))
        await export_mapping_conflict(out, Path(folder))
    written = sorted(path.name for path in output.iterdir() if path.is_file())
    print(f"已导出 {len(written)} 个文件到 {output}")
    for name in written:
        print("  ", name)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("用法：export_frontend_fixtures.py <输出目录>")
    asyncio.run(main(Path(sys.argv[1])))
