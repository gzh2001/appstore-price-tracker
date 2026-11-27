"""命令行：``appstore-price scan`` 查询与比价，``appstore-price serve`` 启动服务。

命令行只做 API 客户端：提交任务、轮询进度、读取结果、输出。它不另开执行器，也就绕不开
服务端共享的在途上限与启动速率。进度与日志一律写标准错误；JSON 模式下标准输出只有一个
JSON 文档。退出码见 ``EXIT_*``。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

import httpx
import typer

from appstore_tracker.api.app import create_app
from appstore_tracker.api.runtime import Runtime
from appstore_tracker.config import ENV_CONFIG_PATH, load_settings

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_PARTIAL = 3
EXIT_CAPACITY = 4
UNFINISHED = ("QUEUED", "RUNNING")
DEFAULT_SERVER = "http://127.0.0.1:8000"
PAGE_SIZE = 200
SORTS = {"price": "asc", "price-desc": "desc"}
FORMATS = ("json", "csv")

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="App Store 内购价格查询与比价：scan 查询并比较，serve 启动服务。",
)


class UsageError(ValueError):
    """命令行参数不对。调用方以退出码 2 结束，并把原因写到标准错误。"""


@dataclass(frozen=True)
class ScanOptions:
    """一次 ``scan`` 的全部参数，已经校验过。"""

    app: str
    regions: tuple[str, ...]
    all_regions: bool
    currency: str | None
    product: str | None
    sort: str
    output: Path | None
    format: str
    force_refresh: bool
    timeout: float


def build_options(
    app_id: str | None,
    *,
    regions: str | None,
    all_regions: bool,
    currency: str | None,
    product: str | None,
    sort: str,
    output: Path | None,
    format: str,
    force_refresh: bool,
    timeout: float,
) -> ScanOptions:
    """校验命令行参数。"""
    if not app_id or not app_id.strip():
        raise UsageError("请提供 App Store 链接或数字 App ID")
    # 去重并保持先后；地区代码统一成小写
    wanted = tuple(
        dict.fromkeys(code.strip().lower() for code in (regions or "").split(",") if code.strip())
    )
    if all_regions and wanted:
        raise UsageError("--all-regions 不能和 --regions 同时使用")
    if not all_regions and not wanted:
        raise UsageError("请用 --regions 指定地区，或用 --all-regions 扫描全部已启用的地区")
    if sort not in SORTS:
        raise UsageError(f"--sort 只能是 {', '.join(SORTS)}，收到的是 {sort!r}")
    if format not in FORMATS:
        raise UsageError(f"--format 只能是 {', '.join(FORMATS)}，收到的是 {format!r}")
    if timeout <= 0:
        raise UsageError("--timeout 必须是正数")
    return ScanOptions(
        app=app_id.strip(),
        regions=wanted,
        all_regions=all_regions,
        currency=currency.strip().upper() if currency else None,
        product=(product.strip() or None) if product else None,
        sort=sort,
        output=output,
        format=format,
        force_refresh=force_refresh,
        timeout=timeout,
    )


def create_client(server: str) -> httpx.AsyncClient:
    """连到服务端的客户端。"""
    return httpx.AsyncClient(base_url=server.rstrip("/"), timeout=30.0)


async def run_scan(
    client: httpx.AsyncClient, options: ScanOptions, *, out: TextIO, err: TextIO
) -> int:
    """提交任务、等它结束、取回结果并输出。返回退出码。"""
    currency = options.currency
    if currency is None:
        listed = await _get(client, "/api/v1/currencies", err)
        if listed is None:
            return EXIT_FAILED
        currency = listed["default"]
    payload = {
        "app": options.app,
        "region_mode": "all" if options.all_regions else "selected",
        "regions": list(options.regions),
        "target_currency": currency,
        "force_refresh": options.force_refresh,
    }
    response = await _send(client, "POST", "/api/v1/tasks", err, json=payload)
    if response is None:
        return EXIT_FAILED
    if response.status_code == 429:
        code = _code_of(response)
        wait = response.headers.get("Retry-After")
        print(
            f"服务端任务容量不足（{code}）" + (f"，{wait} 秒后再试" if wait else ""),
            file=err,
        )
        return EXIT_CAPACITY
    if response.status_code != 202:
        return _report(response, err)
    task_id = response.json()["task_id"]

    detail = await _wait_for(client, task_id, options.timeout, err)
    if detail is None:
        return EXIT_FAILED
    status = detail["status"]
    code = EXIT_OK if status == "SUCCEEDED" else EXIT_FAILED
    if status == "PARTIAL_SUCCESS":
        code = EXIT_PARTIAL
    elif status != "SUCCEEDED":
        print(f"任务以 {status} 结束", file=err)
    if detail.get("result_status") == "NO_COMPARABLE_PRICES":
        print("所选地区都确认不可用，没有有效价格。", file=err)

    order = SORTS[options.sort]
    if options.format == "csv" or _is_csv(options.output):
        text = await _collect_csv(client, task_id, options, order, err, detail)
        if text is None:
            return EXIT_FAILED
        _write(options.output, text, out, bom=True)
    else:
        document = await _collect_json(client, task_id, options, order, err, detail)
        if document is None:
            return EXIT_FAILED
        _write(options.output, json.dumps(document, ensure_ascii=False, indent=2) + "\n", out)
    return code


# ---- 与服务端往来 ----


async def _send(
    client: httpx.AsyncClient, method: str, url: str, err: TextIO, **options
) -> httpx.Response | None:
    try:
        return await client.request(method, url, **options)
    except httpx.HTTPError as exc:
        print(
            f"无法连接服务端 {client.base_url}（{type(exc).__name__}）。"
            "请确认已经用 appstore-price serve 启动服务，或用 --server 指定地址。",
            file=err,
        )
        return None


async def _get(client: httpx.AsyncClient, url: str, err: TextIO) -> dict | None:
    response = await _send(client, "GET", url, err)
    if response is None:
        return None
    if response.status_code != 200:
        _report(response, err)
        return None
    return response.json()


def _code_of(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["code"])
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code}"


def _report(response: httpx.Response, err: TextIO) -> int:
    """把服务端的错误信封说给用户听。"""
    try:
        message = f"{response.json()['error']['message']}（{_code_of(response)}）"
    except (ValueError, KeyError, TypeError):
        message = f"服务端返回 HTTP {response.status_code}"
    print(f"查询失败：{message}", file=err)
    return EXIT_FAILED


async def _wait_for(
    client: httpx.AsyncClient, task_id: str, timeout: float, err: TextIO
) -> dict | None:
    """轮询进度直到任务结束。进度变化时写一行到标准错误。"""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    shown: str | None = None
    interval = 0.25
    while True:
        detail = await _get(client, f"/api/v1/tasks/{task_id}", err)
        if detail is None:
            return None
        progress = detail["progress"]
        line = f"进度 {progress['completed']}/{progress['total']}（{progress['percent']}%）"
        if line != shown:
            print(line, file=err, flush=True)
            shown = line
        if detail["status"] not in UNFINISHED:
            return detail
        if loop.time() + interval > deadline:
            print(f"等待超过 {timeout:g} 秒，任务 {task_id} 还没有结束。", file=err)
            return None
        await asyncio.sleep(interval)
        interval = min(interval * 1.5, 2.0)


async def _collect_json(
    client: httpx.AsyncClient,
    task_id: str,
    options: ScanOptions,
    order: str,
    err: TextIO,
    detail: dict,
) -> dict | None:
    regions = await _get(client, f"/api/v1/tasks/{task_id}/regions", err)
    if regions is None:
        return None
    listing = {"products": []}
    if detail["result_available"]:
        listing = await _get(client, f"/api/v1/tasks/{task_id}/products", err)
        if listing is None:
            return None
    products = [
        product
        for product in listing["products"]
        if options.product is None or options.product.lower() in product["name"].lower()
    ]
    comparisons = []
    for product in products:
        page = 1
        while True:
            view = await _get(
                client,
                f"/api/v1/tasks/{task_id}/comparison?product_id={product['id']}"
                f"&sort=converted_price&order={order}&page={page}&page_size={PAGE_SIZE}",
                err,
            )
            if view is None:
                return None
            comparisons.append(view)
            if page * PAGE_SIZE >= view["pagination"]["total"]:
                break
            page += 1
    unmatched: list[dict] = []
    if detail["result_available"] and options.product is None:
        listing = await _get(client, f"/api/v1/tasks/{task_id}/unmatched", err)
        if listing is None:
            return None
        unmatched = listing["items"]
    return {
        "task": detail,
        "regions": regions["items"],
        "products": products,
        "comparisons": comparisons,
        "unmatched": unmatched,
    }


async def _collect_csv(
    client: httpx.AsyncClient,
    task_id: str,
    options: ScanOptions,
    order: str,
    err: TextIO,
    detail: dict,
) -> str | None:
    """CSV 由服务端生成（列与公式注入防护都只有一份实现）；按商品筛选时逐个商品取再拼接。"""
    suffix = f"&sort=converted_price&order={order}"
    product_ids: list[str | None] = [None]
    if options.product is not None and detail["result_available"]:
        listing = await _get(client, f"/api/v1/tasks/{task_id}/products", err)
        if listing is None:
            return None
        product_ids = [
            product["id"]
            for product in listing["products"]
            if options.product.lower() in product["name"].lower()
        ]
    header: str | None = None
    body: list[str] = []
    for product_id in product_ids:
        url = f"/api/v1/tasks/{task_id}/export?format=csv{suffix}"
        if product_id is not None:
            url += f"&product_id={product_id}"
        response = await _send(client, "GET", url, err)
        if response is None:
            return None
        if response.status_code != 200:
            _report(response, err)
            return None
        lines = response.text.splitlines()
        header = header or (lines[0] if lines else "")
        body.extend(lines[1:])
    return "\n".join([header or "", *body]) + "\n"


# ---- 输出 ----


def _is_csv(path: Path | None) -> bool:
    return path is not None and path.suffix.lower() == ".csv"


def _write(path: Path | None, text: str, out: TextIO, *, bom: bool = False) -> None:
    if path is None:
        out.write(text)
        out.flush()
        return
    # CSV 带 BOM，Excel 直接双击打开也不会乱码
    path.write_text(text if not bom else "\ufeff" + text, encoding="utf-8", newline="")


# ---- 日志 ----


LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"


def configure_logging(level: str) -> None:
    """应用的日志走自己的记录器，不挂在根记录器上。

    启动时的迁移会让 Alembic 按 ``alembic.ini`` 重设根记录器（级别变成 WARNING，格式也换掉），
    挂在根上的应用日志会因此丢失，带请求标识的访问日志也在其中。
    """
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    logger = logging.getLogger("appstore_tracker")
    logger.setLevel(level)
    logger.handlers.clear()
    logger.propagate = False
    logger.addHandler(handler)


# ---- 命令 ----


def _run(build: Callable[[], ScanOptions], server: str) -> None:
    try:
        options = build()
    except UsageError as exc:
        print(f"参数错误：{exc}", file=sys.stderr)
        raise typer.Exit(EXIT_USAGE) from exc

    async def main() -> int:
        async with create_client(server) as client:
            return await run_scan(client, options, out=sys.stdout, err=sys.stderr)

    raise typer.Exit(asyncio.run(main()))


@app.command()
def scan(
    app_id: str = typer.Argument(None, help="App Store 链接或数字 App ID"),
    regions: str = typer.Option(None, "--regions", help="逗号分隔的地区代码，例如 us,tr,jp"),
    all_regions: bool = typer.Option(
        False, "--all-regions", help="扫描全部已启用的地区，不能和 --regions 同时用"
    ),
    currency: str = typer.Option(None, "--currency", help="目标货币，默认取服务端配置的默认值"),
    product: str = typer.Option(None, "--product", help="只保留名称里包含这段文本的商品"),
    sort: str = typer.Option("price", "--sort", help="price（折算价升序）或 price-desc（降序）"),
    output: Path = typer.Option(None, "--output", help="写入这个文件而不是标准输出"),
    format: str = typer.Option("json", "--format", help="json 或 csv"),
    force_refresh: bool = typer.Option(False, "--force-refresh", help="跳过缓存，重新抓取"),
    server: str = typer.Option(DEFAULT_SERVER, "--server", help="服务端地址"),
    timeout: float = typer.Option(900.0, "--timeout", help="最多等待多少秒"),
) -> None:
    """提交一个查询任务，等它结束，输出地区价格与比价结果。"""
    _run(
        lambda: build_options(
            app_id,
            regions=regions,
            all_regions=all_regions,
            currency=currency,
            product=product,
            sort=sort,
            output=output,
            format=format,
            force_refresh=force_refresh,
            timeout=timeout,
        ),
        server,
    )


@app.command()
def serve(
    host: str = typer.Option(None, "--host", help="监听地址，默认取配置里的 api.host"),
    port: int = typer.Option(None, "--port", help="监听端口，默认取配置里的 api.port"),
    config: Path = typer.Option(None, "--config", help="配置文件路径"),
) -> None:
    """启动 HTTP 服务：迁移数据库、同步地区清单、恢复未完成任务、开始后台调度。"""
    import uvicorn

    environ = dict(os.environ)
    if config is not None:
        environ[ENV_CONFIG_PATH] = str(config)
    settings = load_settings(environ)
    configure_logging(settings.log_level)
    application = create_app(Runtime.build(settings))
    uvicorn.run(
        application,
        host=host or settings.api.host,
        port=port or settings.api.port,
        log_level=settings.log_level.lower(),
        access_log=False,  # 访问日志由请求标识中间件来记，带请求标识
    )


def main() -> None:
    app()


if __name__ == "__main__":  # pragma: no cover
    main()
