"""命令行测试：参数校验、退出码、JSON 与 CSV 输出，以及经真实 HTTP 连到服务端的端到端场景。

前两类直接对测试用的应用调用 ``run_scan``；端到端那一类用真实的 uvicorn 在后台线程里起服务，
命令行通过回环地址的 HTTP 访问它。库与 Apple 的传输层仍是测试用的，不触网。
"""

from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import socket
import threading

import httpx
import pytest
from typer.testing import CliRunner

from api_factory import ApiHarness, api_scenario
from appstore_tracker.cli import (
    EXIT_CAPACITY,
    EXIT_FAILED,
    EXIT_OK,
    EXIT_PARTIAL,
    EXIT_USAGE,
    ScanOptions,
    UsageError,
    app,
    build_options,
    configure_logging,
    run_scan,
)
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.service.exports import CSV_COLUMNS
from appstore_tracker.storage.migrate import upgrade_database
from db_factory import APP, database_url

runner = CliRunner()


def options(**changes) -> ScanOptions:
    base: dict = {
        "app": APP,
        "regions": ("us", "gb"),
        "all_regions": False,
        "currency": None,
        "product": None,
        "sort": "price",
        "output": None,
        "format": "json",
        "force_refresh": False,
        "timeout": 30.0,
    }
    return ScanOptions(**{**base, **changes})


def arguments(**changes) -> dict:
    """``build_options`` 的关键字参数。"""
    base: dict = {
        "regions": "us,gb",
        "all_regions": False,
        "currency": None,
        "product": None,
        "sort": "price",
        "output": None,
        "format": "json",
        "force_refresh": False,
        "timeout": 30.0,
    }
    return {**base, **changes}


def crawler(**changes) -> CrawlerSettings:
    return CrawlerSettings(**changes)


async def scan(h: ApiHarness, **changes) -> tuple[int, str, str]:
    """对测试用的应用跑一次 scan，返回（退出码, 标准输出, 标准错误）。"""
    await h.start()
    out, err = io.StringIO(), io.StringIO()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=h.app), base_url="http://testserver"
    ) as client:
        code = await run_scan(client, options(**changes), out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def go(tmp_path, body, **options) -> None:
    api_scenario(tmp_path, body, **options)


def all_text(result) -> str:
    """命令行测试运行器抓到的全部输出（标准输出与标准错误）。"""
    return result.output + getattr(result, "stderr", "")


class TestArguments:
    def test_cli_regions_are_split_deduplicated_and_lowercased(self) -> None:
        built = build_options(APP, **arguments(regions=" US, jp,,gb,us "))

        assert built.regions == ("us", "jp", "gb")
        assert build_options(APP, **arguments(currency=" eur ")).currency == "EUR"

    def test_cli_an_app_and_some_regions_are_required(self) -> None:
        with pytest.raises(UsageError, match="App Store 链接"):
            build_options("  ", **arguments())
        with pytest.raises(UsageError, match="地区"):
            build_options(APP, **arguments(regions=None, all_regions=False))
        with pytest.raises(UsageError, match="同时使用"):
            build_options(APP, **arguments(all_regions=True))

    def test_cli_unknown_sort_and_format_are_rejected(self) -> None:
        with pytest.raises(UsageError, match="--sort"):
            build_options(APP, **arguments(sort="name"))
        with pytest.raises(UsageError, match="--format"):
            build_options(APP, **arguments(format="xlsx"))
        with pytest.raises(UsageError, match="--timeout"):
            build_options(APP, **arguments(timeout=0))

    def test_cli_usage_errors_exit_with_2(self) -> None:
        no_regions = runner.invoke(app, ["scan", APP])
        both = runner.invoke(app, ["scan", APP, "--regions", "us", "--all-regions"])
        bad_sort = runner.invoke(app, ["scan", APP, "--regions", "us", "--sort", "name"])

        for result in (no_regions, both, bad_sort):
            assert result.exit_code == EXIT_USAGE
            assert "参数错误" in all_text(result)

    def test_cli_a_missing_app_exits_with_2(self) -> None:
        result = runner.invoke(app, ["scan", "--regions", "us"])

        assert result.exit_code == EXIT_USAGE


class TestOutput:
    def test_cli_json_on_stdout_and_progress_on_stderr(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            code, out, err = await scan(h)

            document = json.loads(out)  # 标准输出的全部内容是一个 JSON 文档
            assert code == EXIT_OK
            assert document["task"]["status"] == "SUCCEEDED"
            assert [row["country_code"] for row in document["regions"]] == ["gb", "us"]
            assert len(document["comparisons"]) == 4  # 每个标准商品一份比价
            assert document["comparisons"][0]["items"][0]["converted_price"]
            assert "进度 0/2" in err and "进度 2/2（100%）" in err

        go(tmp_path, body)

    def test_cli_csv_goes_to_a_file_and_the_extension_decides(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            target = tmp_path / "prices.csv"

            code, out, _ = await scan(h, output=target, format="json")

            text = target.read_text(encoding="utf-8")
            assert code == EXIT_OK and out == ""
            assert text.startswith("\ufeff")  # 带 BOM，Excel 直接打开不乱码
            rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
            assert rows[0] == list(CSV_COLUMNS)
            assert len(rows) == 1 + 2 * 4  # 每个地区的每个商品一行

        go(tmp_path, body)

    def test_cli_csv_on_stdout(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            code, out, err = await scan(h, format="csv")

            lines = out.splitlines()
            assert code == EXIT_OK
            assert lines[0] == ",".join(CSV_COLUMNS) and len(lines) == 1 + 8
            assert "进度" not in out  # 进度只出现在标准错误

        go(tmp_path, body)

    def test_cli_filter_by_product_name(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            code, out, _ = await scan(h, product="remove")
            _, as_csv, _ = await scan(h, product="remove", format="csv")

            document = json.loads(out)
            assert [view["product"]["name"] for view in document["comparisons"]] == ["Remove Ads"]
            assert [product["name"] for product in document["products"]] == ["Remove Ads"]
            assert code == EXIT_OK
            assert len(as_csv.splitlines()) == 1 + 2

        go(tmp_path, body)

    def test_cli_sort_price_descending(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            code, out, _ = await scan(h, regions=("us", "gb", "jp"), sort="price-desc")

            view = json.loads(out)["comparisons"][0]
            prices = [
                float(item["converted_price"])
                for item in view["items"]
                if item["price_status"] == "VALID"
            ]
            assert code == EXIT_OK
            assert prices == sorted(prices, reverse=True)

        go(tmp_path, body)

    def test_cli_currency_defaults_to_the_server_setting(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            default, out, _ = await scan(h)
            explicit, other, _ = await scan(h, currency="EUR")

            assert json.loads(out)["task"]["target_currency"] == "USD"  # 服务端的默认值
            assert json.loads(other)["task"]["target_currency"] == "EUR"
            assert (default, explicit) == (EXIT_OK, EXIT_OK)

        go(tmp_path, body, target_currency="USD")

    def test_cli_all_enabled_regions(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            code, out, _ = await scan(h, regions=(), all_regions=True)

            document = json.loads(out)
            assert code == EXIT_OK
            assert document["task"]["requested_regions"] == [
                storefront.country_code for storefront in h.runtime.catalog.all_enabled()
            ]

        go(tmp_path, body)


class TestExitCodes:
    def test_cli_partial_success_exits_with_3(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            await h.start()
            h.apple.respond(APP, "us", httpx.Response(500))

            code, out, err = await scan(h)

            document = json.loads(out)
            assert code == EXIT_PARTIAL
            assert document["task"]["status"] == "PARTIAL_SUCCESS"
            assert "进度" in err

        go(tmp_path, body, crawler=crawler(max_retries=0))

    def test_cli_all_unavailable_is_success_with_a_notice(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            await h.start()
            h.apple.lookups[(APP, "au")] = 1

            code, out, err = await scan(h, regions=("cn",))

            document = json.loads(out)
            assert code == EXIT_OK
            assert document["task"]["result_status"] == "NO_COMPARABLE_PRICES"
            assert "没有有效价格" in err
            assert document["comparisons"] == []

        go(tmp_path, body)

    def test_cli_a_failed_task_exits_with_1(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            await h.start()
            h.apple.respond(APP, "us", httpx.Response(500))

            code, out, err = await scan(h, regions=("us",))

            assert code == EXIT_FAILED
            assert "任务以 FAILED 结束" in err
            assert json.loads(out)["task"]["status"] == "FAILED"

        go(tmp_path, body, crawler=crawler(max_retries=0))

    def test_cli_capacity_exhaustion_exits_with_4(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            await h.start()

            code, out, err = await scan(h)

            assert code == EXIT_CAPACITY
            assert "容量不足（QUEUE_FULL）" in err and "5 秒后再试" in err
            assert out == "" and await h.repo.tasks.list() == []

        go(tmp_path, body, crawler=crawler(max_queued_tasks=0))

    def test_cli_a_rejected_request_exits_with_1(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            await h.start()

            code, _, err = await scan(h, regions=("zz",))

            assert code == EXIT_FAILED
            assert "未知或未启用的地区" in err

        go(tmp_path, body)

    def test_cli_an_unreachable_server_exits_with_1(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            out, err = io.StringIO(), io.StringIO()
            async with httpx.AsyncClient(base_url="http://127.0.0.1:9", trust_env=False) as client:
                code = await run_scan(client, options(), out=out, err=err)

            assert code == EXIT_FAILED
            assert "无法连接服务端" in err.getvalue() and "appstore-price serve" in err.getvalue()

        go(tmp_path, body)

    def test_cli_waiting_past_the_timeout_exits_with_1(self, tmp_path) -> None:
        async def body(h: ApiHarness) -> None:
            await h.start()
            release = h.apple.block(APP, "us")

            code, _, err = await scan(h, timeout=0.3)

            release.set()
            assert code == EXIT_FAILED
            assert "等待超过" in err

        go(tmp_path, body)


# ---------------------------------------------------------------- 日志


def test_cli_app_logs_survive_the_migration(tmp_path, capsys) -> None:
    """启动时的迁移会让 Alembic 按 alembic.ini 重设根记录器，应用的日志不能因此丢失。"""
    logger = logging.getLogger("appstore_tracker")
    original = (logger.level, logger.handlers[:], logger.propagate)
    try:
        configure_logging("INFO")
        upgrade_database(database_url(tmp_path))
        logging.getLogger("appstore_tracker.api").info("req=test GET /x 200 1 ms")
        logging.getLogger("appstore_tracker.api").debug("不该出现在 INFO 级别")
        logging.getLogger("sqlalchemy.engine").info("SELECT 1")  # 库的日志不跟着放开
    finally:
        logger.setLevel(original[0])
        logger.handlers[:] = original[1]
        logger.propagate = original[2]

    err = capsys.readouterr().err
    assert "INFO appstore_tracker.api req=test GET /x 200 1 ms" in err
    assert "不该出现" not in err and "SELECT 1" not in err


# ---------------------------------------------------------------- 经真实 HTTP 的端到端场景


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def test_cli_scan_against_a_real_server(tmp_path) -> None:
    import time

    import uvicorn

    port = free_port()
    state: dict = {}

    def run_server() -> None:
        async def serve() -> None:
            harness = ApiHarness(tmp_path)
            server = uvicorn.Server(
                uvicorn.Config(harness.app, host="127.0.0.1", port=port, log_level="WARNING")
            )
            state["server"], state["harness"] = server, harness
            try:
                await server.serve()  # 应用的生命周期会启动运行时，关闭时再停掉它
            finally:
                await harness.close()

        asyncio.run(serve())

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    try:
        deadline = time.perf_counter() + 20
        with httpx.Client(trust_env=False, timeout=2.0) as probe:
            while True:
                try:
                    if probe.get(f"http://127.0.0.1:{port}/readyz").status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                assert time.perf_counter() < deadline, "服务没有在限定时间内就绪"

        async def scenario() -> tuple[int, str]:
            out = io.StringIO()
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}", trust_env=False
            ) as client:
                code = await run_scan(client, options(), out=out, err=io.StringIO())
            return code, out.getvalue()

        code, out = asyncio.run(scenario())
    finally:
        if "server" in state:
            state["server"].should_exit = True
        thread.join(timeout=15)

    document = json.loads(out)
    assert code == EXIT_OK
    assert document["task"]["status"] == "SUCCEEDED"
    assert [row["country_code"] for row in document["regions"]] == ["gb", "us"]
    assert len(document["comparisons"]) == 4
