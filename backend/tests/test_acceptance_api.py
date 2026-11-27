"""接口侧的验收用例（需求文档 §12.2）：从 HTTP 请求一直走到响应与导出文件。

覆盖 AC-02、03、15、18、19、23、26、35 的接口与 CSV 部分，以及 AC-24 的人工分组部分；
这些条目里属于任务执行器与落库的部分在 ``test_acceptance.py``。全部在进程内直接调用 ASGI
应用，Apple 与汇率提供方都是模拟的，不触网。
"""

from __future__ import annotations

import csv
import io
import re
from datetime import timedelta
from decimal import Decimal
from urllib.parse import quote

import httpx

from api_factory import BASE, ApiHarness, api_scenario
from appstore_tracker.app_identity import parse_app_input
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.service.exports import CSV_COLUMNS, EXTERNAL_TEXT, FORMULA_PREFIXES
from db_factory import APP, TODAY
from page_factory import fixture, text_pairs, with_embedded, with_names, with_prices

REMOVE_ADS = "name:remove ads"
COLUMNS = ["name:career bundle", "name:engineer bundle", REMOVE_ADS, "name:sandbox bundle"]
FACTS = (
    "country_code",
    "region_status",
    "price_status",
    "local_name",
    "raw_price",
    "amount",
    "converted_price",
    "collected_at",
)
"""比价条目与导出行共有的事实字段。"""

BAD_APPS = (
    "https://evil.example.com/app/id6475594930",  # 不是 Apple 的域名
    "https://apps.apple.com.evil.example.com/us/app/id1",  # 把 Apple 的域名放进前缀
    "http://169.254.169.254/latest",  # 云上的元数据地址
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "file:///C:/Windows/win.ini",
    "ftp://apps.apple.com/x",
    "http://apps.apple.com/us/app/id1",  # 不是 https
    "https://user:pass@apps.apple.com/us/app/id1",  # 带用户信息
    "https://apps.apple.com:8443/us/app/id1",  # 带端口
    "https://apps.apple.com/api/v1",  # robots.txt 禁止的路径
    "https://apps.apple.com/WebObjects/MZStore.woa/wa/viewSoftware?id=6475594930",
    "https://apps.apple.com/search?term=juno",
    "https://apps.apple.com/us/app/../api/v1/id1",  # 路径穿越
    "6475594930 OR 1=1",
    "6475594930;DROP TABLE crawl_tasks",
    "-1",
    "1e5",
    "１２３４５６７８９０",  # 全角数字
)
"""既不是 App Store 链接，也不是数字 App ID 的输入。"""

INJECTIONS = (
    '=HYPERLINK("http://evil.example")',
    "@SUM(1+1)",
    "=cmd|' /C calc'!A0",
    "-2+3",
    "+1|@cmd",
)
"""放进商品名称里的公式注入样本：以 =、+、-、@ 开头。"""


def go(tmp_path, body, **options) -> None:
    api_scenario(tmp_path, body, **options)


def crawler(**changes) -> CrawlerSettings:
    return CrawlerSettings(**changes)


def error_of(response: httpx.Response) -> dict:
    return response.json()["error"]


def by_code(items: list[dict]) -> dict[str, dict]:
    return {item["country_code"]: item for item in items}


def csv_rows(response: httpx.Response) -> list[dict[str, str]]:
    rows = list(csv.reader(io.StringIO(response.text)))
    return [dict(zip(CSV_COLUMNS, row, strict=True)) for row in rows[1:]]


def as_csv(row: dict) -> dict[str, str]:
    """JSON 导出的行按 CSV 的口径比较：缺失值是空字段。"""
    return {key: "" if value is None else str(value) for key, value in row.items()}


async def remove_ads(h: ApiHarness, task_id: str) -> str:
    """Remove Ads 在这个任务的结果里对应的商品 ID。"""
    listing = (await h.get(f"{BASE}/tasks/{task_id}/products")).json()
    return next(product["id"] for product in listing["products"] if product["key"] == REMOVE_ADS)


# ---------------------------------------------------------------- 输入与地区范围


def test_ac_02_bad_app_input_is_rejected_without_any_outbound_request(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()  # 调度在跑：只要建了任务就会去访问 Apple

        for app in BAD_APPS:
            created = await h.create(["us"], app=app)

            assert (created.status_code, error_of(created)["code"]) == (422, "INVALID_APP"), app

        for app in ("not-an-id", "1 OR 1=1", "-1", "１２３"):  # 应用信息接口用的是同一个校验
            info = await h.get(f"{BASE}/apps/{quote(app, safe='')}")

            assert (info.status_code, error_of(info)["code"]) == (422, "INVALID_APP"), app

        assert await h.repo.tasks.list() == []  # 没有新任务记录
        assert h.apple.total() == 0  # 也就没有任何对外请求
        assert h.apple.lookup_calls == []

    go(tmp_path, body)


def test_ac_03_the_region_set_is_frozen_and_a_task_id_is_returned(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        link = f"https://apps.apple.com/tr/app/juno/id{APP}"

        response = await h.create(["US", "tr", "jp", "cn", "tr", " "], app=link)

        assert response.status_code == 202
        created = response.json()
        task_id = created["task_id"]
        frozen = ["cn", "jp", "tr", "us"]
        assert re.fullmatch(r"task_[0-9a-f]{16}", task_id)
        assert (created["app_id"], created["status"], created["total_regions"]) == (
            APP,
            "QUEUED",
            4,
        )
        detail = (await h.get(f"{BASE}/tasks/{task_id}")).json()
        assert (detail["requested_regions"], detail["progress"]["total"]) == (frozen, 4)
        rows = (await h.get(f"{BASE}/tasks/{task_id}/regions")).json()["items"]
        assert [row["country_code"] for row in rows] == frozen  # 去重、排序，每个地区一条
        assert {row["status"] for row in rows} == {"PENDING"}

        await h.start()  # 调度启动前建的任务会被当成中断，所以再提交一次让它跑完
        again = (await h.create(["US", "tr", "jp", "cn", "tr", " "], app=link)).json()
        final = await h.wait_until_finished(again["task_id"])

        assert again["task_id"] != task_id
        after = (await h.get(f"{BASE}/tasks/{again['task_id']}/regions")).json()["items"]
        assert [row["country_code"] for row in after] == frozen  # 跑完了，范围也没有变
        assert final["requested_regions"] == frozen
        requested = [parse_app_input(str(r.url)).country_code for r in h.apple.requests]
        assert len(requested) == 4 and sorted(requested) == frozen  # 只请求了这些地区

    go(tmp_path, body)


def test_ac_03_all_enabled_regions_are_recorded_and_scanned(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        enabled = [s.country_code for s in h.runtime.catalog.all_enabled()]

        response = await h.create(mode="all")

        assert response.status_code == 202
        task_id = response.json()["task_id"]
        stored = await h.repo.tasks.get(task_id)
        assert stored.requested_regions == enabled
        assert (response.json()["total_regions"], len(enabled)) == (20, 20)

        await h.wait_until_finished(task_id)
        rows = (await h.get(f"{BASE}/tasks/{task_id}/regions")).json()["items"]
        assert [row["country_code"] for row in rows] == enabled
        assert len(h.apple.requests) == len(enabled)

    go(tmp_path, body)


# ---------------------------------------------------------------- 换算、矩阵、导出、汇率


def test_ac_15_switching_the_target_currency_adds_a_version_without_touching_apple(
    tmp_path,
) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        task_id = await h.scan(["us", "gb", "jp"])
        product_id = await remove_ads(h, task_id)
        url = f"{BASE}/tasks/{task_id}/comparison?product_id={product_id}"
        first = (await h.get(url)).json()
        requests = h.apple.total()

        versions = {}
        for currency in ("USD", "EUR"):
            response = await h.post(
                f"{BASE}/tasks/{task_id}/conversions", json={"target_currency": currency}
            )

            assert (response.status_code, h.apple.total()) == (201, requests), currency
            versions[currency] = response.json()["result_version"]

        stored = await h.repo.comparisons.list_for_task(task_id)
        assert [version.target_currency for version in stored] == ["EUR", "USD", "CNY"]
        assert len({first["result_version"], *versions.values()}) == 3  # 三个互相独立的版本
        for currency, version in versions.items():
            view = (await h.get(f"{url}&result_version={version}")).json()
            assert (view["result_version"], view["target_currency"]) == (version, currency)
            for item in view["items"]:
                amount, converted = Decimal(item["amount"]), Decimal(item["converted_price"])
                if item["currency"] == currency:
                    assert (item["fx_rate"], item["fx_date"]) == (None, None)  # 同币种不换算
                    assert converted == amount
                else:
                    assert converted == amount / Decimal(item["fx_rate"])
        latest = (await h.get(url)).json()  # 不指定版本时读到最新的一个
        assert (latest["result_version"], latest["target_currency"]) == (versions["EUR"], "EUR")
        before = (await h.get(f"{url}&result_version={first['result_version']}")).json()
        assert before == first  # 原来的版本原样保留
        exported = (
            await h.get(
                f"{BASE}/tasks/{task_id}/export?format=json&result_version={versions['USD']}"
            )
        ).json()
        assert (
            exported["result_version"],
            {row["target_currency"] for row in exported["rows"]},
        ) == (
            versions["USD"],
            {"USD"},
        )

    go(tmp_path, body)


def test_ac_18_the_matrix_keeps_missing_states_apart_and_ranks_each_column_on_its_own(
    tmp_path,
) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()

        def japan(data: dict) -> None:  # 日区：Remove Ads 的价格没展示出来，Career Bundle 更便宜
            for pair in text_pairs(data):
                if pair["leadingText"] == "Remove Ads":
                    pair["trailingText"] = ""
                elif pair["leadingText"] == "Career Bundle":
                    pair["trailingText"] = "¥2"

        h.apple.pages[(APP, "jp")] = with_embedded(fixture("juno_jp"), japan)
        h.apple.pages[(APP, "kr")] = with_prices(  # 韩区没有列出 Remove Ads，Sandbox Bundle 更便宜
            fixture("juno_kr"), {"Remove Ads": None, "Sandbox Bundle": "￦2"}
        )
        h.provider.omit = ("GBP",)  # 没有英镑汇率
        h.apple.respond(APP, "tr", httpx.Response(500))
        task_id = await h.scan(["us", "gb", "jp", "kr", "cn", "tr"])

        matrix = (await h.get(f"{BASE}/tasks/{task_id}/matrix")).json()
        columns = [column["key"] for column in matrix["columns"]]
        rows = by_code(matrix["rows"])

        assert columns == COLUMNS and list(rows) == ["cn", "gb", "jp", "kr", "tr", "us"]
        assert {code: row["region_status"] for code, row in rows.items()} == {
            "cn": "UNAVAILABLE",
            "gb": "SUCCESS",
            "jp": "PARTIAL_PARSE",
            "kr": "SUCCESS",
            "tr": "NETWORK_ERROR",
            "us": "SUCCESS",
        }
        index = columns.index(REMOVE_ADS)
        cells = {code: row["cells"][index] for code, row in rows.items()}
        assert {code: cell["price_status"] for code, cell in cells.items()} == {
            "cn": "APP_UNAVAILABLE",  # 应用在这个地区不可用
            "gb": "FX_UNAVAILABLE",  # 有价格，缺汇率
            "jp": "UNKNOWN",  # 页面只解析出一部分
            "kr": "PRODUCT_NOT_LISTED",  # 页面明确没有这一项
            "tr": "FETCH_FAILED",  # 这个地区没抓到页面
            "us": "VALID",
        }
        gb = cells["gb"]
        assert (gb["raw_price"], gb["amount"], gb["currency"]) == ("£1.99", "1.99", "GBP")
        assert gb["converted_price"] is None  # 缺汇率不等于缺价格：本地价格照常展示
        for code in ("cn", "jp", "kr", "tr"):
            assert cells[code]["converted_price"] is None and cells[code]["is_lowest"] is False

        lowest = {}
        for position, key in enumerate(columns):  # 每一列只拿自己有价格的地区排名
            priced = [
                (row["country_code"], Decimal(row["cells"][position]["converted_price"]))
                for row in matrix["rows"]
                if row["cells"][position]["converted_price"] is not None
            ]
            floor = min(price for _, price in priced)
            lowest[key] = [code for code, price in priced if price == floor]
            assert [row["cells"][position]["is_lowest"] for row in matrix["rows"]] == [
                row["country_code"] in lowest[key] for row in matrix["rows"]
            ]
        assert lowest == {
            "name:career bundle": ["jp"],
            "name:engineer bundle": ["us"],
            REMOVE_ADS: ["us"],
            "name:sandbox bundle": ["kr"],
        }

        comparison = f"{BASE}/tasks/{task_id}/comparison?product_id={await remove_ads(h, task_id)}"
        scope = (await h.get(comparison)).json()["scope"]
        counted = sum(count for name, count in scope.items() if name != "requested_regions")
        assert (counted, scope["requested_regions"]) == (6, 6)  # 分类互斥，加起来是全部请求地区
        assert (
            scope["comparable_regions"],
            scope["app_unavailable_regions"],
            scope["product_not_listed_regions"],
            scope["unknown_regions"],
            scope["fx_unavailable_regions"],
            scope["failed_regions"],
        ) == (1, 1, 1, 1, 1, 1)

    go(tmp_path, body, crawler=crawler(max_retries=0))


def test_ac_19_exports_follow_the_chosen_version_and_scope(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        task_id = await h.scan(["us", "gb", "cn"])
        product_id = await remove_ads(h, task_id)
        export = f"{BASE}/tasks/{task_id}/export"
        original = (await h.get(f"{export}?format=json")).json()

        converted = await h.post(
            f"{BASE}/tasks/{task_id}/conversions", json={"target_currency": "USD"}
        )

        assert converted.status_code == 201
        version = converted.json()["result_version"]
        latest = (await h.get(f"{export}?format=json")).json()
        before = (
            await h.get(f"{export}?format=json&result_version={original['result_version']}")
        ).json()

        def money_of(document: dict, code: str) -> tuple[str | None, str | None, str | None]:
            """文档里某个地区 Remove Ads 那一行的（本地金额, 汇率, 折算价）。"""
            (row, *rest) = [
                entry
                for entry in document["rows"]
                if entry["country_code"] == code and entry["product_id"] == product_id
            ]
            assert not rest
            return row["amount"], row["fx_rate"], row["converted_price"]

        assert latest["result_version"] == version  # 默认导出最新的版本
        assert {row["target_currency"] for row in latest["rows"]} == {"USD"}
        assert money_of(latest, "us") == ("1.99", None, "1.99")  # 目标货币与本地货币相同
        assert money_of(latest, "gb") == ("1.99", "10", "0.199")
        assert before == original  # 旧版本照旧能导出，内容不变
        assert {row["target_currency"] for row in before["rows"]} == {"CNY"}
        assert money_of(before, "us") == money_of(before, "gb") == ("1.99", "10", "0.199")

        # 导出范围与比价接口的筛选条件一致
        query = f"product_id={product_id}&regions=us,gb&valid_only=true&result_version={version}"
        document = (await h.get(f"{export}?format=json&{query}")).json()
        table = csv_rows(await h.get(f"{export}?format=csv&{query}"))
        view = (await h.get(f"{BASE}/tasks/{task_id}/comparison?{query}")).json()

        assert document["scope"] == {
            "product_id": product_id,
            "regions": ["gb", "us"],
            "currencies": None,
            "price_status": ["VALID"],
            "min_converted": None,
            "max_converted": None,
        }
        assert (len(document["rows"]), len(table), view["pagination"]["total"]) == (2, 2, 2)
        assert (document["result_version"], view["result_version"]) == (version, version)
        assert [as_csv(row) for row in document["rows"]] == table  # JSON 与 CSV 是同一批行
        exported = [{field: row[field] for field in FACTS} for row in table]
        shown = [{field: item[field] for field in FACTS} for item in view["items"]]
        assert by_code(exported) == by_code(shown)  # 也与比价接口一致

    go(tmp_path, body)


def test_ac_19_csv_neutralises_formula_injection(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        shared = {"Remove Ads": INJECTIONS[0]}  # 两个地区同名，才会归并成一个标准商品
        h.apple.pages[(APP, "us")] = with_names(
            fixture("juno_us"),
            {
                **shared,
                "Sandbox Bundle": INJECTIONS[1],
                "Engineer Bundle": INJECTIONS[2],
                "Career Bundle": INJECTIONS[3],
            },
        )
        h.apple.pages[(APP, "gb")] = with_names(
            fixture("juno_gb"), {**shared, "Career Bundle": INJECTIONS[4]}
        )
        task_id = await h.scan(["us", "gb"])

        response = await h.get(f"{BASE}/tasks/{task_id}/export?format=csv")

        assert response.text.splitlines()[0] == ",".join(CSV_COLUMNS)
        rows = csv_rows(response)
        names = {row[column] for row in rows for column in ("product_name", "local_name")}
        assert {f"'{name}" for name in INJECTIONS} <= names  # 每个样本前面都加了单引号
        assert "Sandbox Bundle" in names  # 普通名称原样保留
        for row in rows:
            for column in EXTERNAL_TEXT:
                assert not row[column].lstrip(" \t\r\n").startswith(FORMULA_PREFIXES)
        priced = {row["country_code"]: row for row in rows if row["product_name"]}
        assert set(priced) == {"gb", "us"}
        for row in priced.values():  # 数值列保持数值语义
            assert (row["amount"], row["converted_price"], row["fx_rate"]) == (
                "1.99",
                "0.199",
                "10",
            )

    go(tmp_path, body)


def test_ac_23_stale_and_mixed_rate_dates_are_spelled_out(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        h.provider.ages = {"GBP": 5, "JPY": 2}  # 英镑的汇率过期了，日元的还算新
        task_id = await h.scan(["us", "gb", "jp"])
        product_id = await remove_ads(h, task_id)
        old, recent = str(TODAY - timedelta(days=5)), str(TODAY - timedelta(days=2))

        view = (await h.get(f"{BASE}/tasks/{task_id}/comparison?product_id={product_id}")).json()
        items = by_code(view["items"])

        assert (view["exchange"]["stale"], view["exchange"]["mixed_rate_dates"]) == (True, True)
        gb = items["gb"]
        assert (gb["price_status"], gb["fx_date"], gb["converted_price"]) == (
            "VALID",
            old,
            "0.199",
        )
        assert f"汇率已过期：汇率日期是 {old}" in gb["notes"]  # 过期仍然可用，但要说明
        assert (items["jp"]["fx_date"], items["jp"]["converted_price"]) == (recent, "30")
        assert not any("汇率已过期" in note for note in items["jp"]["notes"])
        assert (items["us"]["fx_date"], items["us"]["fx_rate"], items["us"]["converted_price"]) == (
            str(TODAY),
            "10",
            "0.199",
        )

        rates = (await h.get(f"{BASE}/exchange-rates?base=CNY&currencies=GBP,JPY,USD")).json()
        by_currency = {rate["currency"]: rate for rate in rates["rates"]}

        assert (rates["stale"], rates["mixed_rate_dates"]) == (True, True)
        assert (by_currency["GBP"]["rate_date"], by_currency["GBP"]["stale"]) == (old, True)
        assert (by_currency["JPY"]["rate_date"], by_currency["JPY"]["stale"]) == (recent, False)
        assert (by_currency["USD"]["rate_date"], by_currency["USD"]["stale"]) == (str(TODAY), False)

        table = by_code(
            csv_rows(
                await h.get(f"{BASE}/tasks/{task_id}/export?format=csv&product_id={product_id}")
            )
        )
        assert {code: row["fx_rate_date"] for code, row in table.items()} == {
            "us": str(TODAY),  # 每一行带着自己实际用的汇率日期
            "gb": old,
            "jp": recent,
        }
        converted = await h.post(
            f"{BASE}/tasks/{task_id}/conversions", json={"target_currency": "USD"}
        )

        assert (converted.status_code, converted.json()["exchange"]["stale"]) == (201, True)

    go(tmp_path, body)


# ---------------------------------------------------------------- 容量


async def running_and_waiting(h: ApiHarness, running: str, waiting: str) -> None:
    """等 ``running`` 跑起来、``waiting`` 排上队。"""

    async def settled() -> bool:
        statuses = [
            (await h.get(f"{BASE}/tasks/{task_id}")).json()["status"]
            for task_id in (running, waiting)
        ]
        return statuses == ["RUNNING", "QUEUED"]

    await h.wait_for(settled)


async def finish_all(h: ApiHarness, release, *task_ids: str) -> None:
    release.set()
    for task_id in task_ids:
        await h.wait_until_finished(task_id)


def test_ac_26_a_full_queue_answers_429_and_records_nothing(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        release = h.apple.block(APP, "us")
        running = (await h.create(["us"])).json()["task_id"]
        waiting = (await h.create(["gb"])).json()["task_id"]
        await running_and_waiting(h, running, waiting)

        refused = await h.create(["jp"])  # 运行 1 个、等待 1 个，都已经到了上限
        await finish_all(h, release, running, waiting)

        assert refused.status_code == 429
        assert error_of(refused)["code"] == "QUEUE_FULL"
        assert error_of(refused)["retryable"] is True
        assert int(refused.headers["Retry-After"]) >= 1
        assert sorted(task.id for task in await h.repo.tasks.list(limit=10)) == sorted(
            [running, waiting]
        )

    go(tmp_path, body, crawler=crawler(max_active_tasks=1, max_queued_tasks=1))


def test_ac_26_when_regions_do_not_fit_the_answer_is_429_and_records_nothing(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        release = h.apple.block(APP, "us")
        running = (await h.create(["us"])).json()["task_id"]
        waiting = (await h.create(["gb", "jp"])).json()["task_id"]
        await running_and_waiting(h, running, waiting)

        refused = await h.create(["de"])  # 待处理地区已有 3 个，正好是上限
        await finish_all(h, release, running, waiting)

        assert refused.status_code == 429
        assert error_of(refused)["code"] == "REGION_CAPACITY_EXCEEDED"
        assert error_of(refused)["retryable"] is True
        assert int(refused.headers["Retry-After"]) >= 1
        assert sorted(task.id for task in await h.repo.tasks.list(limit=10)) == sorted(
            [running, waiting]
        )

    go(tmp_path, body, crawler=crawler(max_active_tasks=1, max_pending_regions=3))


def test_ac_26_too_many_regions_in_one_task_is_refused_with_422(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        response = await h.create(["us", "jp", "gb", "us"])

        assert response.status_code == 422
        assert error_of(response)["code"] == "REGION_LIMIT_EXCEEDED"
        assert await h.repo.tasks.list() == []
        assert h.apple.total() == 0

    go(tmp_path, body, crawler=crawler(max_regions_per_task=2))


# ---------------------------------------------------------------- 基准地区、人工分组


def test_ac_35_an_unavailable_baseline_has_no_difference_and_one_status_everywhere(
    tmp_path,
) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        task_id = await h.scan(["us", "gb", "cn", "tr"])
        product_id = await remove_ads(h, task_id)
        export = f"{BASE}/tasks/{task_id}/export?product_id={product_id}"

        view = (
            await h.get(
                f"{BASE}/tasks/{task_id}/comparison?product_id={product_id}&baseline_region=cn"
            )
        ).json()
        summary = view["summary"]
        item = by_code(view["items"])["cn"]
        priced = [
            Decimal(entry["converted_price"])
            for entry in view["items"]
            if entry["converted_price"] is not None
        ]

        assert (summary["baseline_region"], summary["baseline_price"]) == ("cn", None)
        assert summary["baseline_note"] == "基准地区不可用，无法计算差价"
        assert Decimal(summary["min_price"]) == min(priced) and "cn" not in summary["min_regions"]
        for entry in view["items"]:  # 基准不可用，谁都不算差价
            assert entry["saving_vs_baseline_percent"] is None
            assert entry["baseline_difference"] is None
        for field in ("local_name", "raw_price", "amount", "converted_price"):
            assert item[field] is None

        regions = by_code((await h.get(f"{BASE}/tasks/{task_id}/regions")).json()["items"])
        row = by_code((await h.get(f"{BASE}/tasks/{task_id}/matrix")).json()["rows"])["cn"]
        table = by_code(csv_rows(await h.get(f"{export}&format=csv")))["cn"]
        (exported, *rest) = [
            entry
            for entry in (await h.get(f"{export}&format=json")).json()["rows"]
            if entry["country_code"] == "cn"
        ]
        assert not rest

        assert regions["cn"]["availability_reason"]  # 原因明确说了出来
        assert (regions["cn"]["status"], regions["cn"]["evidence_type"]) == (
            "UNAVAILABLE",
            "OTHER_REGION_OK",
        )
        # 地区明细、比价、矩阵、CSV、JSON 说的是同一回事
        assert regions["cn"]["status"] == row["region_status"] == table["region_status"]
        assert {cell["price_status"] for cell in row["cells"]} == {table["price_status"]}
        assert item["price_status"] == table["price_status"] == "APP_UNAVAILABLE"
        assert (row["availability_reason"], table["availability_reason"]) == (
            regions["cn"]["availability_reason"],
        ) * 2
        assert table["amount"] == table["converted_price"] == ""  # 缺失的价格是空字段，不是 0
        assert exported["amount"] is None and exported["converted_price"] is None
        assert all(cell["amount"] is None for cell in row["cells"])

    go(tmp_path, body)


def test_ac_24_mapping_changes_and_recomparisons_leave_the_history_alone(tmp_path) -> None:
    async def body(h: ApiHarness) -> None:
        await h.start()
        h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
        task_id = await h.scan(["us", "gb", "jp"])
        product_id = await remove_ads(h, task_id)
        products = f"{BASE}/tasks/{task_id}/products"
        comparison = f"{BASE}/tasks/{task_id}/comparison?product_id={product_id}"
        unmatched = f"{BASE}/tasks/{task_id}/unmatched"
        first = (await h.get(products)).json()
        original = (await h.get(comparison)).json()
        (item, *rest) = (await h.get(unmatched)).json()["items"]
        requests = h.apple.total()

        assert not rest and item["local_name"] == "広告削除"
        assert first["mapping_version"] == 0
        version = first["result_version"]
        snapshot = await h.repo.snapshots.get(item["snapshot_id"])
        assert (snapshot.product_id, snapshot.match_status) == (None, "UNMATCHED")

        # 第一次修改：把日区的条目并入 Remove Ads，再按新分组重算
        mappings = f"{BASE}/apps/{APP}/mappings"
        changed = await h.put(
            mappings,
            json={
                "groups": [
                    {"members": [{"region": "jp", "name": "広告削除"}], "target": REMOVE_ADS}
                ]
            },
        )

        assert (changed.status_code, changed.json()["version"]) == (200, 1)
        assert (await h.get(products)).json() == first  # 只改映射，已有的结果不动
        recomputed = await h.post(f"{BASE}/tasks/{task_id}/recompare")

        assert (recomputed.status_code, recomputed.json()["mapping_version"]) == (201, 1)
        second = recomputed.json()["result_version"]
        assert second != version
        latest = (await h.get(products)).json()
        (grouped, *_) = [product for product in latest["products"] if product["key"] == REMOVE_ADS]
        cleared = (await h.get(f"{unmatched}?result_version={second}")).json()
        assert (latest["result_version"], grouped["match_method"]) == (second, "MANUAL_GROUP")
        assert [member["country_code"] for member in grouped["members"]] == ["gb", "jp", "us"]
        assert grouped["comparable_regions"] == 3
        assert cleared["items"] == []

        # 第二次修改：改主意了，让日区的条目单独成一个商品。重算又是一个新的版本
        split = await h.put(
            mappings,
            json={
                "groups": [
                    {"members": [{"region": "jp", "name": "広告削除"}], "label": "日区去广告"}
                ]
            },
        )
        again = await h.post(f"{BASE}/tasks/{task_id}/recompare")
        third = again.json()["result_version"]

        assert (split.status_code, split.json()["version"]) == (200, 2)
        assert (again.status_code, again.json()["mapping_version"]) == (201, 2)
        assert len({version, second, third}) == 3  # 每次重算都是独立的版本
        latest = (await h.get(products)).json()
        assert (latest["result_version"], latest["mapping_version"]) == (third, 2)
        by_key = {product["key"]: product for product in latest["products"]}
        assert (
            by_key[REMOVE_ADS]["match_method"],
            [member["country_code"] for member in by_key[REMOVE_ADS]["members"]],
        ) == ("NORMALIZED_NAME", ["gb", "us"])
        (created, *rest) = [product for key, product in by_key.items() if key.startswith("group:")]
        assert not rest
        assert (created["name"], created["match_method"], created["comparable_regions"]) == (
            "日区去广告",
            "MANUAL_GROUP",
            1,
        )
        assert [member["country_code"] for member in created["members"]] == ["jp"]
        stored = await h.repo.comparisons.list_for_task(task_id)
        assert [(v.id, v.mapping_version) for v in stored] == [
            (third, 2),
            (second, 1),
            (version, 0),
        ]

        # 最初的版本、未匹配清单与价格快照都原样保留，全程没有再访问 Apple
        assert (await h.get(f"{products}?result_version={version}")).json() == first
        assert (await h.get(f"{comparison}&result_version={version}")).json() == original
        kept = (await h.get(f"{unmatched}?result_version={version}")).json()
        assert kept["items"] == [item]
        snapshot = await h.repo.snapshots.get(item["snapshot_id"])
        assert (snapshot.product_id, snapshot.match_status) == (None, "UNMATCHED")
        assert h.apple.total() == requests
        for chosen, (status, owner) in (  # 导出也按版本区分：同一条目先后属于谁
            (version, ("UNMATCHED", "")),
            (second, ("VALID", product_id)),
            (third, ("VALID", created["id"])),
        ):
            table = csv_rows(
                await h.get(f"{BASE}/tasks/{task_id}/export?format=csv&result_version={chosen}")
            )
            (entry, *rest) = [r for r in table if r["local_name"] == "広告削除"]
            assert (not rest, entry["price_status"], entry["product_id"]) == (
                True,
                status,
                owner,
            )

    go(tmp_path, body)
