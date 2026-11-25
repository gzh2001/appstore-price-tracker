"""M0 技术可行性验证脚本（POC）。自包含，不导入包内其他模块。

用法（在仓库根目录执行；读取下载内容的进程一律用隔离模式 -I）：

    uv run --project backend python -I backend/scripts/poc/poc_probe.py fetch \
        --out var/poc/raw <目标...>
    uv run --project backend python -I backend/scripts/poc/poc_probe.py analyze var/poc/raw

目标写作 ``app_id:地区[:查询串]``，例如 ``6475594930:tr`` 或 ``6475594930:tr:l=en``。

约束：
- 相邻两次请求（含重定向的每一跳）的启动间隔不少于 1 秒。
- 不自动跟随跳转，逐跳记录；只允许停留在 apps.apple.com。
- 使用可识别的 User-Agent，不伪装浏览器；``--default-identity`` 改用 HTTPX 的默认请求头做对照。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

ALLOWED_HOST = "apps.apple.com"
TOOL_USER_AGENT = "appstore-price-tracker-poc/0.1 (+feasibility check; low frequency)"
MIN_DELAY_SECONDS = 1.0
MAX_HOPS = 5
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT_SECONDS = 30.0
REDIRECT_STATUSES = {301, 302, 303, 307, 308}
RECORDED_HEADERS = (
    "content-type",
    "content-length",
    "content-language",
    "location",
    "vary",
    "cache-control",
    "set-cookie",
    "server",
    "x-cache",
)
EMBEDDED_JSON = re.compile(
    r'<script type="application/json" id="serialized-server-data">(.*?)</script>', re.S
)
TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
TARGET_PATTERN = re.compile(
    r"^(?P<app>\d+):(?P<country>[a-z]{2})(?::(?P<suffix>[A-Za-z0-9_=&%.\-]+))?$"
)


@dataclass(frozen=True)
class Target:
    app_id: str
    country: str
    suffix: str = ""

    @property
    def url(self) -> str:
        url = f"https://{ALLOWED_HOST}/{self.country}/app/id{self.app_id}"
        return f"{url}?{self.suffix}" if self.suffix else url

    @property
    def key(self) -> str:
        key = f"{self.app_id}_{self.country}"
        if self.suffix:
            key += "_" + re.sub(r"[^A-Za-z0-9]+", "-", self.suffix).strip("-")
        return key


def parse_target(text: str) -> Target:
    match = TARGET_PATTERN.match(text.strip())
    if not match:
        raise ValueError(f"目标格式应为 app_id:地区[:查询串]，收到：{text!r}")
    return Target(match["app"], match["country"], match["suffix"] or "")


def pace(
    last_start: float | None,
    delay: float,
    clock: Any = time.monotonic,
    sleep: Any = time.sleep,
) -> float:
    """让下一次请求的启动时刻与上一次至少相隔 ``delay`` 秒，返回本次启动时刻。"""
    if delay < MIN_DELAY_SECONDS:
        raise ValueError(f"请求间隔不得小于 {MIN_DELAY_SECONDS} 秒")
    if last_start is not None:
        remaining = delay - (clock() - last_start)
        if remaining > 0:
            sleep(remaining)
    return clock()


def fetch_target(
    client: httpx.Client,
    target: Target,
    out_dir: Path,
    delay: float,
    last_start: float | None,
) -> tuple[dict[str, Any], float | None]:
    """抓取一个目标并写出 ``<key>.html`` 与 ``<key>.meta.json``。"""
    label = f"{target.app_id}:{target.country}"
    if target.suffix:
        label += f":{target.suffix}"
    meta: dict[str, Any] = {
        "target": label,
        "key": target.key,
        "request_url": target.url,
        "user_agent": client.headers.get("user-agent"),
        "hops": [],
        "status": None,
        "final_url": None,
        "body_file": None,
        "body_bytes": 0,
        "error": None,
    }
    url = target.url
    body = b""
    started = last_start
    try:
        for _ in range(MAX_HOPS + 1):
            started = pace(started, delay)
            began = datetime.now(UTC)
            ticks = time.monotonic()
            with client.stream("GET", url) as response:
                chunks = []
                read = 0
                for chunk in response.iter_bytes():
                    read += len(chunk)
                    if read > MAX_BYTES:
                        raise RuntimeError(f"响应体超过 {MAX_BYTES} 字节")
                    chunks.append(chunk)
                body = b"".join(chunks)
                headers = {
                    name: response.headers[name]
                    for name in RECORDED_HEADERS
                    if name in response.headers
                }
                status = response.status_code
            hop = {
                "url": url,
                "status": status,
                "headers": headers,
                "started_at": began.isoformat(timespec="milliseconds"),
                "elapsed_seconds": round(time.monotonic() - ticks, 3),
            }
            meta["hops"].append(hop)
            meta["status"] = status
            meta["final_url"] = url
            location = response.headers.get("location")
            if status not in REDIRECT_STATUSES or not location:
                break
            url = urljoin(url, location)
            if urlparse(url).hostname != ALLOWED_HOST:
                meta["error"] = f"跳转目标不在允许的主机上：{url}"
                break
            url = str(url)
    except httpx.HTTPError as exc:
        meta["error"] = f"{type(exc).__name__}: {exc}"
    meta["body_bytes"] = len(body)
    if body:
        body_path = out_dir / f"{target.key}.html"
        body_path.write_bytes(body)
        meta["body_file"] = body_path.name
    meta["finished_at"] = datetime.now(UTC).isoformat(timespec="milliseconds")
    (out_dir / f"{target.key}.meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return meta, started


def load_embedded_json(html: str) -> Any:
    match = EMBEDDED_JSON.search(html)
    return json.loads(match.group(1)) if match else None


def extract_iap(data: Any) -> tuple[str | None, list[tuple[str, str]]]:
    """从内嵌 JSON 中找出内购区块，返回（区块标题, [(名称, 价格文本)]）。

    区块标题随页面语言变化，所以同时按结构识别：Information 区块里含有 textPair 子项的那一条。
    """
    try:
        items = data["data"][0]["data"]["shelfMapping"]["information"]["items"]
    except (KeyError, IndexError, TypeError):
        return None, []
    for item in items:
        pairs = [
            (child.get("leadingText", ""), child.get("trailingText", ""))
            for child in item.get("items", [])
            if child.get("$kind") == "textPair"
        ]
        if pairs:
            return item.get("title"), pairs
    return None, []


def analyze(out_dir: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for meta_path in sorted(out_dir.glob("*.meta.json")):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        row: dict[str, Any] = {
            "key": meta["key"],
            "status": meta["status"],
            "hops": [hop["status"] for hop in meta["hops"]],
            "final_url": meta["final_url"],
            "title": None,
            "canonical": None,
            "section_title": None,
            "iap": [],
            "page_note": None,
            "error": meta["error"],
        }
        body_file = meta.get("body_file")
        if body_file:
            html = (out_dir / body_file).read_text(encoding="utf-8", errors="replace")
            row["page_note"] = describe_page(html)
            try:
                data = load_embedded_json(html)
            except ValueError:
                data = None
            if data is not None:
                try:
                    page = data["data"][0]["data"]
                    row["title"] = page.get("title")
                    row["canonical"] = page.get("canonicalURL")
                except (KeyError, IndexError, TypeError, AttributeError):
                    pass
                row["section_title"], row["iap"] = extract_iap(data)
        rows.append(row)
    return rows


def describe_page(html: str) -> str | None:
    """给非 200 或异常页面留一条可读线索：title 与正文开头。"""
    title = TITLE.search(html)
    if title:
        return "title=" + re.sub(r"\s+", " ", title.group(1)).strip()[:120]
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()
    return text[:160] or None


def format_table(rows: list[dict[str, Any]]) -> str:
    head = ("key", "status", "hops", "title", "section", "iap_count", "iap", "note")
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for row in rows:
        iap = "; ".join(f"{name}={price}" for name, price in row["iap"])
        cells = (
            row["key"],
            str(row["status"]),
            "->".join(str(code) for code in row["hops"]),
            (row["title"] or "")[:40],
            row["section_title"] or "",
            str(len(row["iap"])),
            iap[:150],
            (row["error"] or row["page_note"] or "")[:90],
        )
        lines.append("| " + " | ".join(str(cell).replace("|", "/") for cell in cells) + " |")
    return "\n".join(lines)


def command_fetch(args: argparse.Namespace) -> int:
    if args.delay < MIN_DELAY_SECONDS:
        print(f"请求间隔不得小于 {MIN_DELAY_SECONDS} 秒", file=sys.stderr)
        return 2
    try:
        targets = [parse_target(text) for text in args.targets]
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    headers = {} if args.default_identity else {"user-agent": TOOL_USER_AGENT}
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    last_start: float | None = None
    with httpx.Client(
        headers=headers, timeout=TIMEOUT_SECONDS, follow_redirects=False
    ) as client:
        for target in targets:
            meta, last_start = fetch_target(client, target, out_dir, args.delay, last_start)
            hops = "->".join(str(hop["status"]) for hop in meta["hops"])
            outcome = meta["error"] or ""
            print(f"{meta['key']:<32} {hops:<10} {meta['body_bytes']:>8} bytes  {outcome}")
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    rows = analyze(out_dir)
    print(format_table(rows))
    if args.json:
        Path(args.json).write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows 管道下标准输出默认可能是 GBK，价格文本里的货币符号会写不出去。
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description="App Store 页面可行性验证脚本")
    commands = parser.add_subparsers(dest="command", required=True)

    fetch = commands.add_parser("fetch", help="顺序抓取目标并保存原始响应与元数据")
    fetch.add_argument("targets", nargs="+", help="app_id:地区[:查询串]")
    fetch.add_argument("--out", default="var/poc/raw", help="输出目录")
    fetch.add_argument("--delay", type=float, default=MIN_DELAY_SECONDS, help="请求启动间隔（秒）")
    fetch.add_argument("--default-identity", action="store_true", help="使用 HTTPX 默认请求头")

    analyze_parser = commands.add_parser("analyze", help="汇总已抓取的内购条目与状态")
    analyze_parser.add_argument("out", help="fetch 的输出目录")
    analyze_parser.add_argument("--json", help="同时把结果写成 JSON")

    args = parser.parse_args(argv)
    if args.command == "fetch":
        return command_fetch(args)
    return command_analyze(args)


if __name__ == "__main__":
    sys.exit(main())
